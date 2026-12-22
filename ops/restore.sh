#!/usr/bin/env bash
# 把备份恢复到指定的库，并逐个集合核对记录数。
#   ops/restore.sh 备份文件 目标库 [--files 目录] [--overwrite]
# --files      同时把截图和报表解到这个目录（里面不能已有文件）
# --overwrite  目标库里已有数据时，先清空再恢复。覆盖正在用的库时，会先自动备份、停下后端，恢复完再启动
source "$(dirname "$0")/lib.sh"

usage="用法：ops/restore.sh 备份文件 目标库 [--files 目录] [--overwrite]"
[[ $# -ge 2 ]] || die "$usage"
file="$1"; target="$2"; shift 2
files_dir=""; overwrite=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --files) files_dir="${2:?$usage}"; shift 2 ;;
    --overwrite) overwrite=1; shift ;;
    *) die "$usage" ;;
  esac
done
[[ -f "$file" ]] || die "没有这个备份文件：$file"
[[ "$target" =~ ^[A-Za-z0-9_-]+$ && ! "$target" =~ ^(admin|local|config)$ ]] || die "库名不能用：$target"
[[ -z "$files_dir" || ! -e "$files_dir" || -z "$(find "$files_dir" -type f)" ]] || die "目录里已有文件：$files_dir"
check_pass_file

tmp="$(mktemp -d "${BACKUP_DIR:?}/.tmp-XXXXXX")"
stopped=""
finish() {
  local rc=$?
  rm -rf "${tmp:?}"
  if ((rc)) && [[ -n "$stopped" ]]; then say "后端还停着。处理好之后运行 docker compose up -d 启动" >&2; fi
}
trap finish EXIT

say "检查备份文件"
tar -C "$tmp" -xf "$file"
(cd "$tmp" && sha256sum --quiet -c sha256.txt) || die "备份文件损坏"
decrypt < "$tmp/db.archive.gz.enc" 2>/dev/null | gzip -t 2>/dev/null || die "解不开，备份密码不对"
source_db="$(sed -n 's/^db //p' "$tmp/manifest.txt")"

live=""
if [[ "$target" == "$DB" ]]; then
  live=1
  exec 9>"$STATE_DIR/lock"  # 和发版共用一把锁：两件事不能同时做，监控看到锁也不会误报
  flock -n 9 || die "正在发版，等它结束"
fi
existing="$(mongo_eval "$target" 'print(t.getCollectionNames().length)')"
if [[ "$existing" != 0 ]]; then
  [[ -n "$overwrite" ]] || die "库 $target 里已有 $existing 个集合。换个库名，或加 --overwrite 覆盖"
  if [[ -n "$live" ]]; then
    [[ -n "${SKIP_BACKUP:-}" ]] || "$ROOT/ops/backup.sh" before
    stopped=1
    COMPOSE_PROFILES=worker dc stop backend worker
  fi
  mongo_eval "$target" 't.dropDatabase()' >/dev/null
fi

say "恢复到库 $target"
decrypt < "$tmp/db.archive.gz.enc" | gunzip \
  | mongo_tool mongorestore --archive --nsInclude="$source_db.*" --nsFrom="$source_db.*" --nsTo="$target.*" \
      2> "$tmp/restore.log" || { cat "$tmp/restore.log" >&2; die "恢复中断"; }

say "核对记录数"
grep '^collection ' "$tmp/manifest.txt" | sort > "$tmp/expect"
mongo_eval "$target" 't.getCollectionNames().forEach(n => print("collection " + n + " " + t.getCollection(n).countDocuments({})))' \
  | sort > "$tmp/actual"
if diff "$tmp/expect" "$tmp/actual"; then
  say "$(wc -l < "$tmp/expect") 个集合、$(awk '{n += $3} END {print n + 0}' "$tmp/expect") 条记录，全部一致"
else
  die "记录数对不上（< 备份里的，> 恢复出来的）"
fi

if [[ -n "$files_dir" ]]; then
  mkdir -p "$files_dir"
  decrypt < "$tmp/files.tar.gz.enc" | tar -C "$files_dir" -xz
  want="$(sed -n 's/^files //p' "$tmp/manifest.txt")"; got="$(find "$files_dir" -type f | wc -l)"
  [[ "$want" == "$got" ]] || die "文件数对不上：备份 $want 个，恢复 $got 个"
  say "截图和报表 $got 个文件已放到 $files_dir"
fi

stopped=""
[[ -z "$live" ]] || { dc up -d --no-build --wait >/dev/null 2>&1 || die "数据已恢复，但服务没有起来"; }
say "恢复完成"
