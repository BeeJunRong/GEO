#!/usr/bin/env bash
# 在开发电脑上运行：把当前提交的代码传到服务器。只传代码，服务器上不用放仓库密钥。
#   ops/push-code.sh 服务器 目录      例：ops/push-code.sh geo-server geo
# 传完在服务器上运行 ops/release.sh 才会更新。
set -euo pipefail
[[ $# -eq 2 ]] || { echo "用法：ops/push-code.sh 服务器 目录" >&2; exit 1; }
[[ "$2" =~ ^[A-Za-z0-9_/][A-Za-z0-9_./-]*$ ]] || { echo "目录名只能用字母、数字和 . _ - /" >&2; exit 1; }
cd "$(dirname "$0")/.."

version="$(git rev-parse --short HEAD)"
[[ -z "$(git status --porcelain --untracked-files=no)" ]] || echo "注意：没有提交的改动不会传上去"
# 先删旧的代码目录再解开，仓库里删掉的文件才不会留在服务器上。不碰 .env、数据和备份
git -c core.autocrlf=false archive HEAD docker-compose.yml .env.example requirements.txt \
    src backend frontend tools scripts ops config data | ssh "$1" "set -e
  mkdir -p '$2'
  cd '$2'
  if [ -n \"\$(ls -A)\" ] && [ ! -f ops/release.sh ]; then
    echo '这个目录里有别的东西，没有动它' >&2; exit 1
  fi
  rm -rf ./src ./backend ./frontend ./tools ./scripts ./ops
  tar -x
  echo '$version' > ops/VERSION"
echo "已传到 $1:$2，版本 $version"
