#!/bin/sh
set -eu

if [ "$#" -ne 1 ]; then
  echo "Uso: $0 <IP privada del manager>" >&2
  exit 2
fi

docker swarm init --advertise-addr "$1"
docker node update --label-add eventpass_db=true "$(docker info --format '{{.Swarm.NodeID}}')"
docker node ls
