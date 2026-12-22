#!/usr/bin/env bash
# 第一次安装时运行：生成 .env 和备份密码。密码随机生成，只写进文件，不显示。已有的文件不动。
source "$(dirname "$0")/lib.sh"

for c in docker openssl curl python3 flock; do command -v "$c" >/dev/null || die "机器上没有 $c，请先安装"; done
docker compose version >/dev/null || die "docker 没有 compose 插件"

if [[ ! -f "$ENV_FILE" ]]; then
  tr -d '\r' < "$ROOT/.env.example" > "$ENV_FILE.new"
  ENV_FILE="$ENV_FILE.new"
  set_cfg MONGO_PASSWORD "$(openssl rand -hex 24)"
  set_cfg ADMIN_PASSWORD "$(openssl rand -hex 12)"
  set_cfg GEO_UID "$(id -u)"
  set_cfg GEO_GID "$(id -g)"
  mv "$ROOT/.env.new" "$ROOT/.env"
  say "已生成 $ROOT/.env"
fi
if [[ ! -f "$ROOT/backup.pass" ]]; then
  openssl rand -hex 32 > "$ROOT/backup.pass"
  say "已生成 $ROOT/backup.pass"
fi

cat <<TIP

接下来：
  1. 打开 $ROOT/.env，按里面的说明改端口、模型地址和告警群地址。
     管理员第一次登录的密码是其中的 ADMIN_PASSWORD，登录后在右上角菜单里改掉。
  2. 把 $ROOT/backup.pass 另存一份到密码管理器。丢了它，备份就打不开。
  3. 运行 ops/release.sh 启动。
  4. 运行 crontab -e，加上下面两行：每天备份，每 5 分钟检查一次服务。

$(cron_line backup)
$(cron_line watch)
TIP
