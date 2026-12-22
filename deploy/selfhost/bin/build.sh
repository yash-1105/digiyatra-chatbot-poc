#!/bin/bash
# Build the two Digi Yatra images. Run as root. A normal `docker build` may use every CPU of the server, so this uses a
# temporary builder of its own, limited to 1.5 CPUs and 3 GB, and removes that builder and its cache at the end.
# No other image, container, network or cache is touched. Nothing is pushed.
set -euo pipefail
cd "$(dirname "$0")/.."
NAME=digiyatra-build
IMAGE=moby/buildkit:buildx-stable-1@sha256:806a47f64ca083ba5729962932a9a5221cce2caf09948e20e671161835091f0c
free_gb=$(($(df --output=avail -k /var/lib/docker | tail -1) / 1048576))
[ "$free_gb" -ge 15 ] || { echo "STOPPED: only $free_gb GB of disk free, 15 needed" >&2; exit 1; }
docker compose config -q
if docker buildx inspect "$NAME" >/dev/null 2>&1; then echo "STOPPED: a builder named $NAME already exists" >&2; exit 1; fi
trap 'docker buildx rm "$NAME"' EXIT
docker buildx create --name "$NAME" --driver docker-container --driver-opt "image=$IMAGE" \
  --driver-opt cpu-period=100000 --driver-opt cpu-quota=150000 --driver-opt memory=3g --driver-opt memory-swap=3g >/dev/null
docker compose --progress plain build --builder "$NAME" backend
docker compose --progress plain build --builder "$NAME" frontend
docker image ls --filter reference='digiyatra-*'
