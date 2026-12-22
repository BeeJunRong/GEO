#!/usr/bin/env bash
# 退回上一版程序：ops/rollback.sh [版本]。不写版本就退到上一个能用的版本；再运行一次会回到刚才那版。
# 只换程序，不动数据。数据也要退回时，用 ops/restore.sh 恢复 backups/before/ 里的备份。
source "$(dirname "$0")/lib.sh"
source "$(dirname "$0")/switch.sh"

exec 9>"$STATE_DIR/lock"
flock -n 9 || die "另一个发版正在进行"

now="$(cfg GEO_VERSION)"
target="${1:-$(grep -vxF -- "$now" "$STATE_DIR/history" 2>/dev/null | tail -n 1 || true)}"
[[ -n "$target" ]] || die "没有上一版可以退回"
[[ -f "$STATE_DIR/$target.yml" ]] || die "没有保留这一版：$target。可用的：$(tail -n 3 "$STATE_DIR/history" | tr '\n' ' ')"

say "从 $now 退回 $target"
switch_to "$target" || die "$target 也没有正常运行，用 docker compose logs 看原因"
say "已退回 $target"
