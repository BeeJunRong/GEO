#!/usr/bin/env bash
# 检查服务，有问题就发告警。放进定时任务，每 5 分钟一次。
#   ops/watch.sh          检查服务；每天上午 9 点那一次顺便看昨晚有没有备份
#   ops/watch.sh backup   现在就看有没有备份
#   ops/watch.sh test     发一条测试告警
source "$(dirname "$0")/lib.sh"

docker() { timeout 30 docker "$@"; }  # Docker 卡死时，命令会一直不返回

report() { # 类别 标题 详情
  say "$2：$3" >&2
  alert "$@" || true
}

check_backup() {
  [[ -n "$(find "$BACKUP_DIR/daily" -name 'geo-daily-*.tar' -mmin -1560 2>/dev/null)" ]] \
    || report backup_failed "GEO 超过一天没有新备份" "请检查定时任务和备份日志"
}

case "${1:-}" in
  test)
    alert 测试 "这是一条测试消息" "收到就说明告警能用" \
      || die "没有发出去。检查 .env 的 ALERT_WEBHOOK_URL；半小时内只能测一次"
    say "已发送"; exit ;;
  backup) check_backup; exit ;;
esac

# 发版时服务会短暂中断，不算故障
if { exec 9>"$STATE_DIR/lock"; } 2>/dev/null; then
  flock -n 9 || exit 0
  flock -u 9
else
  report service_down "GEO：数据目录用不了" "检查硬盘有没有挂上、是不是写满了"
fi

problem() { # 没问题时没有输出
  local want running s
  want="$(dc config --services)" && running="$(dc ps --status running --services)" || { echo "Docker 没有响应"; return; }
  for s in $want; do
    grep -qx "$s" <<< "$running" || { echo "$s 没有在运行"; return; }
  done
  health >/dev/null || echo "网页或数据库没有响应"
}

# 连续三次都不正常才算，避免把偶尔慢一下当成故障
for i in 1 2 3; do
  p="$(problem)"
  [[ -n "$p" ]] || break
  ((i == 3)) || sleep 10
done
if [[ -n "$p" ]]; then report service_down "GEO：$p" "处理办法见 docs/28 第 8 节"; fi
if [[ "$(date +%H)" == 09 ]]; then check_backup; fi
