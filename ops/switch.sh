# release.sh 和 rollback.sh 共用：切换版本。被 source，不单独运行。

switch_to() { # 版本。用那一版自己的 compose 文件，配置才对得上
  set_cfg GEO_VERSION "$1"
  COMPOSE_YML="$STATE_DIR/$1.yml" dc up -d --no-build --remove-orphans --wait --wait-timeout 150 || return 1
  [[ "$(health)" == "$1" ]] || return 1
  echo "$1" >> "$STATE_DIR/history"  # 每次成功切换都记，退回时才知道上一版是哪个
}

drop_images() { # 只删这一版自己的镜像；还在用的删不掉，跳过
  local tag="${1:?}"
  docker image rm "geo-backend:$tag" "geo-web:$tag" >/dev/null 2>&1 || true
  rm -f "${STATE_DIR:?}/$tag.yml"
}
