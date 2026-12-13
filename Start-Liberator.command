#!/bin/bash
set -eu
export PATH="$PATH:$HOME/.docker/bin:/usr/local/bin:/opt/homebrew/bin:/Applications/Docker.app/Contents/Resources/bin"
cd "$(dirname "$0")"
if ! command -v docker >/dev/null; then
    echo "Install Docker Desktop for Mac, then run this launcher again."
    exit 1
fi
if ! docker info >/dev/null 2>&1; then
    open -a Docker
    echo "Waiting for Docker Desktop..."
    for i in {1..90}; do
        if docker info >/dev/null 2>&1; then break; fi
        sleep 2
    done
fi
case "${DOCKER_HOST:-$(docker context inspect --format '{{.Endpoints.docker.Host}}')}" in
    unix://*) ;;
    *) echo "Select your local Docker Desktop context before starting Unanchored."; exit 1 ;;
esac
docker compose up -d --build --wait
if [[ "${LIBERATOR_MAC_LAN:-}" = 1 ]]; then
    exec python3 docker/setup_server.py --mac-helper
fi
open http://127.0.0.1:4471/
