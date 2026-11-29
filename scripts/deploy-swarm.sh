#!/bin/sh
set -eu

cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
  echo "Falta .env: copia .env.example y configura las variables locales." >&2
  exit 1
fi

# Carga valores simples de KEY=VALUE sin ejecutar el contenido del .env.
while IFS='=' read -r key value || [ -n "$key" ]; do
  key=$(printf '%s' "$key" | tr -d '\r')
  case "$key" in
    ''|'#'*) continue ;;
  esac
  value=$(printf '%s' "$value" | tr -d '\r')
  export "$key=$value"
done < .env

export TICKETS_IMAGE="${1:-eventpass-tickets:local}"

case "$TICKETS_IMAGE" in
  *:local)
    docker stack deploy --resolve-image never -c stack.swarm.yaml eventpass-tickets
    ;;
  *)
    docker stack deploy --with-registry-auth -c stack.swarm.yaml eventpass-tickets
    ;;
esac
