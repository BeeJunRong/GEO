#!/usr/bin/env bash
# 备份数据库、截图和报表，加密保存。失败时发告警。
#   ops/backup.sh           每天的备份，留 7 份；每周第一份另存为周备，留 4 份
#   ops/backup.sh before    发版或覆盖数据之前的备份，留 3 份
source "$(dirname "$0")/lib.sh"

kind="${1:-daily}"
case "$kind" in
  daily) name="geo-daily-$(date +%Y%m%d)"; keep=7 ;;
  before) name="geo-before-$(date +%Y%m%d-%H%M%S)"; keep=3 ;;
  *) die "用法：ops/backup.sh [daily|before]" ;;
esac

step="准备备份目录"
tmp=""
finish() {
  local rc=$?
  [[ -z "$tmp" ]] || rm -rf "$tmp"
  if ((rc)); then
    say "备份失败，步骤：$step" >&2
    alert backup_failed "GEO 备份失败" "步骤：$step。请到服务器上看备份日志。" || true
  fi
  exit "$rc"
}
trap finish EXIT

mkdir -p "$BACKUP_DIR"
tmp="$(mktemp -d "$BACKUP_DIR/.tmp-XXXXXX")"
exec 8>"$BACKUP_DIR/.lock"
flock -w 1800 8 || die "另一个备份半小时还没结束"
check_pass_file

step="导出数据库"
mongo_tool mongodump --db="$DB" --archive 2> "$tmp/dump.log" | gzip | encrypt > "$tmp/db.archive.gz.enc" \
  || { cat "$tmp/dump.log" >&2; exit 1; }
# 记录数取自导出工具自己的记录：备份时可能还在写数据，另外去数会对不上
sed -nE "s/.*done dumping \`?$DB\.([^\` ]+)\`? \(([0-9]+) documents?\).*/collection \1 \2/p" "$tmp/dump.log" \
  | sort > "$tmp/counts"
[[ -s "$tmp/counts" ]] || die "库 $DB 里没有数据，检查 .env 的 MONGO_DB"

step="打包截图和报表"
{ tar -C "$DATA_DIR/artifacts" -cv --index-file="$tmp/files.lst" screenshots reports \
    || [[ $? -eq 1 ]]; } | gzip | encrypt > "$tmp/files.tar.gz.enc"  # 1 表示打包时有文件在变，不算失败

step="检查备份能不能解开"
decrypt < "$tmp/db.archive.gz.enc" | gzip -t
decrypt < "$tmp/files.tar.gz.enc" | gzip -t

step="保存"
{
  echo "time $(date '+%FT%T%z')"
  echo "version $(cfg GEO_VERSION 未知)"
  echo "db $DB"
  echo "files $(grep -vc '/$' "$tmp/files.lst" || true)"
  cat "$tmp/counts"
} > "$tmp/manifest.txt"
(cd "$tmp" && sha256sum manifest.txt ./*.enc > sha256.txt)
mkdir -p "$BACKUP_DIR/$kind" "$BACKUP_DIR/weekly"
tar -C "$tmp" -cf "$tmp/out" manifest.txt sha256.txt db.archive.gz.enc files.tar.gz.enc
out="$BACKUP_DIR/$kind/$name.tar"
mv "$tmp/out" "$out"
if [[ "$kind" == daily ]]; then
  weekly="$BACKUP_DIR/weekly/geo-weekly-$(date +%G-W%V).tar"
  # 先复制到临时目录：硬盘写满时，不能留下半份占着这一周的位置
  if [[ ! -e "$weekly" ]]; then
    cp "$out" "$tmp/out"
    mv "$tmp/out" "$weekly"
  fi
fi

step="清理旧备份"
prune() { # 目录 份数。只删 geo-*.tar；文件名里有日期，按名字排就是按时间排
  local f
  find "$1" -maxdepth 1 -type f -name 'geo-*.tar' | sort | head -n "-$2" | while read -r f; do unlink "$f"; done
}
if [[ -z "${NO_PRUNE:-}" ]]; then
  prune "$BACKUP_DIR/$kind" "$keep"
  prune "$BACKUP_DIR/weekly" 4
fi

say "备份完成：$out（$(du -h "$out" | cut -f1)，$(wc -l < "$tmp/counts") 个集合）"
