# 各脚本共用。被 source，不单独运行。
set -Eeuo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
ENV_FILE="$ROOT/.env"

say() { printf '%s  %s\n' "$(date '+%F %T')" "$*"; }
die() { say "失败：$*" >&2; exit 1; }

# 从 .env 取一项：cfg 名字 [默认值]。不用 source，免得把文件里的内容当命令执行
cfg() {
  local v
  v="$(sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1 | tr -d '\r')"
  v="${v#[\"\']}"; v="${v%[\"\']}"
  printf '%s' "${v:-${2-}}"
}

set_cfg() { # 名字 值（值里只能有字母、数字和 . - _ / :）
  if grep -q "^$1=" "$ENV_FILE"; then
    sed -i "s|^$1=.*|$1=$2|" "$ENV_FILE"
  else
    # 最后一行可能没有换行，直接追加会和它连在一起
    [[ -z "$(tail -c 1 "$ENV_FILE")" ]] || echo >> "$ENV_FILE"
    echo "$1=$2" >> "$ENV_FILE"
  fi
}

abs() { case "$1" in /*) printf '%s' "$1" ;; *) printf '%s' "$ROOT/${1#./}" ;; esac; }

[[ -f "$ENV_FILE" || "${0##*/}" == setup.sh ]] || die "没有 $ENV_FILE，先运行 ops/setup.sh"
if [[ -f "$ENV_FILE" ]]; then
  DATA_DIR="$(abs "$(cfg GEO_DATA_DIR ./runtime)")"
  BACKUP_DIR="$(abs "$(cfg GEO_BACKUP_DIR ./backups)")"
  PASS_FILE="$(abs "$(cfg GEO_BACKUP_PASS_FILE ./backup.pass)")"
  STATE_DIR="$DATA_DIR/release"
  DB="$(cfg MONGO_DB geo)"
  # 硬盘没挂上时这一步会失败，不能就此退出，否则连告警都发不出去
  # 定时任务的日志固定写在 runtime，数据目录换到别的硬盘也一样
  mkdir -p "$ROOT/runtime" "$DATA_DIR"/{artifacts/screenshots,artifacts/reports,models,release} || true
fi

# 默认用正在运行那一版的 compose 文件：发版失败退回后，目录里的那份还是新版的
dc() {
  local yml; yml="$STATE_DIR/$(cfg GEO_VERSION).yml"
  [[ -f "$yml" ]] || yml="$ROOT/docker-compose.yml"
  docker compose --project-directory "$ROOT" --env-file "$ENV_FILE" -f "${COMPOSE_YML:-$yml}" "$@"
}

alert() { # 类别 标题 [详情]
  ALERT_WEBHOOK_URL="$(cfg ALERT_WEBHOOK_URL)" GEO_ALERT_STATE_DIR="$DATA_DIR/artifacts/alerts" \
    PYTHONPATH="$ROOT/src" python3 -m geo.alerts "$@"
}

# ---- 定时任务。只给出要加的内容，由人运行 crontab -e 去加 ----

declare -A CRON=([backup]="10 3 * * *" [watch]="*/5 * * * *")
cron_line() { echo "${CRON[$1]} cd $ROOT && ops/$1.sh >> runtime/$1.log 2>&1"; }

has_cron() { # backup|watch：当前用户有没有加这个目录的这一条，注释掉的不算
  local line
  while read -r line; do
    line="${line//\~\//$HOME/}"; line="${line//\$HOME/$HOME}"
    [[ "$line" != \#* && "$line" == *"$ROOT"[!A-Za-z0-9_.-]*"ops/$1.sh"* ]] && return
  done < <(crontab -l 2>/dev/null)
  return 1
}

remind_cron() { # 缺了只提醒，不拦
  local job missing=""
  for job in backup watch; do has_cron "$job" || missing+="$(cron_line "$job")"$'\n'; done
  [[ -z "$missing" ]] || printf '\n提醒：定时任务没有加全，缺了就没有每天的备份或服务检查。运行 crontab -e，加上：\n%s' "$missing"
}

# ---- 数据库。密码在容器里取，不出现在任何进程的参数里 ----

mongo_tool() { # mongodump|mongorestore 参数…
  dc exec -T mongo bash -c '
    f=$(mktemp); trap "unlink $f" EXIT
    printf "password: \"%s\"\n" "$MONGO_INITDB_ROOT_PASSWORD" > "$f"
    tool=$1; shift
    "$tool" --config="$f" --username="$MONGO_INITDB_ROOT_USERNAME" --authenticationDatabase=admin "$@"' _ "$@"
}

mongo_eval() { # 库名 脚本（脚本里用 t 表示这个库）
  dc exec -T -e "TARGET_DB=$1" mongo mongosh --quiet --eval "
    db.getSiblingDB('admin').auth(process.env.MONGO_INITDB_ROOT_USERNAME, process.env.MONGO_INITDB_ROOT_PASSWORD);
    const t = db.getSiblingDB(process.env.TARGET_DB); $2"
}

# ---- 加密。密码只从文件读 ----

check_pass_file() {
  [[ -s "$PASS_FILE" ]] || die "没有备份密码文件 $PASS_FILE"
  case "$(stat -c %a "$PASS_FILE")" in 600|400) ;; *) die "备份密码文件别人也能读，先运行：chmod 600 $PASS_FILE" ;; esac
}
encrypt() { openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -salt -pass "file:$PASS_FILE"; }
decrypt() { openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass "file:$PASS_FILE"; }

# ---- 服务是否正常 ----

health() { # 正常时输出版本号
  local bind; bind="$(cfg GEO_BIND 127.0.0.1)"; [[ "$bind" == 0.0.0.0 ]] && bind=127.0.0.1
  curl -fsS --noproxy '*' -m 15 "http://$bind:$(cfg GEO_WEB_PORT 8080)/api/health" 2>/dev/null \
    | sed -n 's/.*"mongo": *true.*"version": *"\([^"]*\)".*/\1/p' | grep .
}
