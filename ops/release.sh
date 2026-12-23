#!/usr/bin/env bash
# 安装或更新到当前目录里的代码：备份 → 构建 → 试跑 → 考试 → 切换 → 检查。不正常就自动退回上一版。
# 连封存份一起考：EXAM_PRODUCT=产品编号 ops/release.sh
# 考试没通过仍要上线：EXAM_OVERRIDE="理由" ops/release.sh
# 数据库坏了、没法先备份时：SKIP_BACKUP=1 ops/release.sh
source "$(dirname "$0")/lib.sh"
source "$(dirname "$0")/switch.sh"

[[ -n "${EXAM_PRODUCT:-}" ]] || say "提醒：这次不会考封存份。要考就按 Ctrl+C 停下，运行 EXAM_PRODUCT=产品编号 ops/release.sh"
trap remind_cron EXIT  # 放到最后才显示，免得被构建的日志冲掉

exec 9>"$STATE_DIR/lock"
flock -n 9 || die "另一个发版正在进行"

# 同名的项目会互相换掉容器、共用一个数据卷
project="$(cfg COMPOSE_PROJECT_NAME geo)"
owner="$(docker ps -a --filter "label=com.docker.compose.project=$project" \
  --format '{{.Label "com.docker.compose.project.working_dir"}}' \
  | xargs -r -d '\n' readlink -m -- | grep -vxF -- "$ROOT" | head -n 1 || true)"
[[ -z "$owner" ]] || die "$owner 已经在用 $project 这个名字，在 .env 里换一个 COMPOSE_PROJECT_NAME"

# 取最后一个检查通过的版本。.env 里的可能是上次装到一半、没有检查过的
prev="$(tail -n 1 "$STATE_DIR/history" 2>/dev/null || true)"
new="$(cat "$ROOT/ops/VERSION" 2>/dev/null || git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo local)-$(date +%m%d%H%M%S)"

if [[ -n "$prev" && -z "${SKIP_BACKUP:-}" ]]; then
  say "先备份"
  "$ROOT/ops/backup.sh" before || die "备份没做成，没有更新。现在的服务不受影响"
fi

say "构建 $new"
export COMPOSE_YML="$ROOT/docker-compose.yml"
GEO_VERSION="$new" dc build || { drop_images "$new"; die "构建失败，没有更新。现在的服务不受影响"; }

say "试跑新镜像"
{ GEO_VERSION="$new" dc run --rm --no-deps -T backend python -c "import backend.app" \
    && GEO_VERSION="$new" dc run --rm --no-deps -T web nginx -t; } \
  || { drop_images "$new"; die "新版跑不起来，没有更新。现在的服务不受影响"; }

# 考的是刚构建的镜像。--no-deps：不然会按新版的 compose 文件重建正在用的数据库
exam() { # 名字 参数…
  local name="$1"; shift
  say "用新版考$name"
  GEO_VERSION="$new" dc run --rm --no-deps -T backend python tools/run_exam.py "$@" \
    ${EXAM_OVERRIDE:+--override "$EXAM_OVERRIDE"} && return
  drop_images "$new"
  die "$name没有通过，原因在上面，没有更新。现在的服务不受影响。确实要上线，运行 EXAM_OVERRIDE=\"理由\" ops/release.sh"
}
exam 难题 --set hard --llm off --baseline tests/data/gold_hard_baseline.json
if [[ -n "${EXAM_PRODUCT:-}" ]]; then
  exam 封存份 --set sealed --product "$EXAM_PRODUCT" --save
else
  say "没有考封存份，不知道真实回答有没有判得更差。要考就运行 EXAM_PRODUCT=产品编号 ops/release.sh（docs/26 第 2 节）"
fi
[[ -z "${EXAM_OVERRIDE:-}" ]] || say "$new 带着放行理由上线：$EXAM_OVERRIDE" | tee -a "$STATE_DIR/exam-override.log"

say "切换到 $new"
cp "$ROOT/docker-compose.yml" "$STATE_DIR/$new.yml"
if switch_to "$new"; then
  # 只留最近用过的 3 版
  tac "$STATE_DIR/history" | awk '!seen[$0]++' | tail -n +4 | while read -r old; do drop_images "$old"; done
  say "更新完成：$new"
  exit 0
fi

COMPOSE_YML="$STATE_DIR/$new.yml" dc logs --tail 300 > "$STATE_DIR/failed-$new.log" 2>&1 || true
say "新版不正常，日志在 $STATE_DIR/failed-$new.log"
[[ -n "$prev" ]] || die "第一次安装没有成功。按日志改好后，再运行一次 ops/release.sh"
if switch_to "$prev"; then
  drop_images "$new"
  alert service_down "GEO 发版失败，已退回上一版" "没有成功的版本：$new" || true
  die "已自动退回 $prev"
fi
alert service_down "GEO 发版失败，退回也没有成功" "现在服务不可用，请马上处理" || true
die "退回 $prev 也没有成功，服务不可用"
