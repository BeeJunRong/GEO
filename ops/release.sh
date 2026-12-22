#!/usr/bin/env bash
# 安装或更新到当前目录里的代码：备份 → 构建 → 试跑 → 切换 → 检查。不正常就自动退回上一版。
# 数据库坏了、没法先备份时：SKIP_BACKUP=1 ops/release.sh
source "$(dirname "$0")/lib.sh"
source "$(dirname "$0")/switch.sh"

exec 9>"$STATE_DIR/lock"
flock -n 9 || die "另一个发版正在进行"

prev="$(cfg GEO_VERSION)"
new="$(cat "$ROOT/ops/VERSION" 2>/dev/null || git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo local)-$(date +%m%d%H%M%S)"

if [[ -n "$prev" && -z "${SKIP_BACKUP:-}" ]]; then
  say "先备份"
  "$ROOT/ops/backup.sh" before || die "备份没做成，没有更新。现在的服务不受影响"
fi

say "构建 $new"
GEO_VERSION="$new" dc build || { drop_images "$new"; die "构建失败，没有更新。现在的服务不受影响"; }

say "试跑新镜像"
{ GEO_VERSION="$new" dc run --rm --no-deps -T backend python -c "import backend.app" \
    && GEO_VERSION="$new" dc run --rm --no-deps -T web nginx -t; } \
  || { drop_images "$new"; die "新版跑不起来，没有更新。现在的服务不受影响"; }

say "切换到 $new"
cp "$ROOT/docker-compose.yml" "$STATE_DIR/$new.yml"
if switch_to "$new"; then
  # 只留最近用过的 3 版
  tac "$STATE_DIR/history" | awk '!seen[$0]++' | tail -n +4 | while read -r old; do drop_images "$old"; done
  say "更新完成：$new"
  exit 0
fi

dc logs --tail 300 backend web > "$STATE_DIR/failed-$new.log" 2>&1 || true
say "新版不正常，日志在 $STATE_DIR/failed-$new.log"
[[ -n "$prev" ]] || die "第一次安装没有成功，没有上一版可以退回"
if switch_to "$prev"; then
  drop_images "$new"
  alert service_down "GEO 发版失败，已退回上一版" "没有成功的版本：$new" || true
  die "已自动退回 $prev"
fi
alert service_down "GEO 发版失败，退回也没有成功" "现在服务不可用，请马上处理" || true
die "退回 $prev 也没有成功，服务不可用"
