#!/bin/bash
set -u
export PATH="$PATH:$HOME/.docker/bin:/usr/local/bin:/opt/homebrew/bin:/Applications/Docker.app/Contents/Resources/bin"
cd "$(dirname "$0")" || exit 1
ip=${1:-}
if [[ -z "$ip" ]]; then
    read -r -p "Printer IPv4 address: " ip || exit 1
fi
echo "Mac"
python3 docker/setup_server.py --check "$ip"
mac=$?
echo "Docker"
# Feed both interpreters the same code, even before the image is rebuilt.
docker compose exec -T liberator python - --check "$ip" < docker/setup_server.py
container=$?
if [[ $mac -eq 0 && $container -eq 0 ]]; then
    echo "Both checks passed. Rebuild with bash Start-Liberator.command and retry."
elif [[ $mac -eq 0 ]]; then
    echo "The Mac reached the printer. Run bash Start-Mac-LAN.command to use the Mac for LAN checks."
elif [[ $container -eq 0 ]]; then
    echo "Docker reached the printer. Retry setup with the latest image."
else
    echo "Compare the messages above. Check the IP in your router and confirm both devices can communicate."
fi
exit "$container"
