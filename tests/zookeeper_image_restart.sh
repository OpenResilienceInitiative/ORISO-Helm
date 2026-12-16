#!/usr/bin/env bash
# Exercise the non-root image with a read-only root filesystem and no external network.
set -euo pipefail
image=${1:?pass the rebuilt image}
name="zk-test-$(cat /proc/sys/kernel/random/uuid)"
volume=$(docker volume create)
cleanup() {
  docker rm -fv "$name" >/dev/null 2>&1 || true
  docker volume rm "$volume" >/dev/null
}
trap cleanup EXIT
docker run -d --name "$name" --network none --read-only --cap-drop ALL \
  --user 1001:0 -e ALLOW_ANONYMOUS_LOGIN=yes -e ZOO_4LW_COMMANDS_WHITELIST=ruok,srvr \
  --mount "type=volume,source=$volume,target=/bitnami/zookeeper" \
  --tmpfs /tmp:mode=1777 --tmpfs /opt/bitnami/zookeeper/logs:uid=1001 \
  --mount type=volume,target=/opt/bitnami/zookeeper/conf \
  "$image" >/dev/null
ready() {
  for attempt in {1..45}; do
    if docker exec "$name" bash -c 'echo ruok | nc -w 2 localhost 2181 | grep imok' >/dev/null 2>&1; then
      return 0
    fi
    if [[ $(docker inspect --format '{{.State.Running}}' "$name") != true ]]; then break; fi
    sleep 1
  done
  docker logs "$name" >&2
  return 1
}
ready
docker exec "$name" zkCli.sh -server 127.0.0.1:2181 create /restart-check "$name" 2>&1 | grep 'Created /restart-check'
docker restart "$name" >/dev/null
ready
docker exec "$name" zkCli.sh -server 127.0.0.1:2181 get /restart-check 2>&1 | grep -Fx "$name"
echo "PASS: ZooKeeper responds to the chart probe and retains a znode over restart"
