#!/bin/sh
# Despliega los cuatro stacks existentes sin compartir bases ni archivos .env.
set -eu

ROOT=/opt/eventpass
REGION=us-east-1

usage() {
  echo 'Uso: deploy-all-swarm.sh --plan|--apply [USERS_IMAGE TICKETS_IMAGE EVENTOS_IMAGE ORDENES_IMAGE]' >&2
  exit 2
}

[ "$#" -ge 1 ] || usage
MODE=$1
shift
case "$MODE" in --plan|--apply) ;; *) usage ;; esac

[ "$(docker info --format '{{.Swarm.ControlAvailable}}')" = true ] || {
  echo 'Ejecuta este script en el manager de Swarm' >&2
  exit 1
}

current_image() {
  value=$(docker service inspect --format '{{.Spec.TaskTemplate.ContainerSpec.Image}}' "eventpass-$1"_"$1")
  printf '%s\n' "${value%@*}"
}

if [ "$#" -eq 0 ]; then
  USERS_IMAGE=$(current_image users)
  TICKETS_IMAGE=$(current_image tickets)
  EVENTOS_IMAGE=$(current_image eventos)
  ORDENES_IMAGE=$(current_image ordenes)
elif [ "$#" -eq 4 ]; then
  USERS_IMAGE=$1
  TICKETS_IMAGE=$2
  EVENTOS_IMAGE=$3
  ORDENES_IMAGE=$4
else
  usage
fi

ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
REGISTRY="$ACCOUNT.dkr.ecr.$REGION.amazonaws.com"

check_image() {
  service=$1
  image=$2
  case "$image" in
    "$REGISTRY/eventpass-$service:"*) ;;
    *) echo "Imagen ECR inválida para $service" >&2; exit 1 ;;
  esac
  sha=${image##*:}
  [ "${#sha}" -eq 40 ] || { echo "La imagen de $service requiere SHA completo" >&2; exit 1; }
  case "$sha" in *[!0-9a-f]*) echo "SHA inválido para $service" >&2; exit 1 ;; esac
  dir="$ROOT/$service"
  for file in .env stack.swarm.yaml scripts/deploy-swarm.sh; do
    [ -f "$dir/$file" ] || { echo "Falta $dir/$file" >&2; exit 1; }
  done
}

check_image users "$USERS_IMAGE"
check_image tickets "$TICKETS_IMAGE"
check_image eventos "$EVENTOS_IMAGE"
check_image ordenes "$ORDENES_IMAGE"

printf 'Swarm manager: %s\n' "$(docker info --format '{{.Name}}')"
docker node ls --format 'Nodo {{.Hostname}}: {{.Status}} / {{.Availability}}'
printf 'Plan de despliegue:\n'
printf '  eventpass-users   %s\n' "$USERS_IMAGE"
printf '  eventpass-tickets %s\n' "$TICKETS_IMAGE"
printf '  eventpass-eventos %s\n' "$EVENTOS_IMAGE"
printf '  eventpass-ordenes %s\n' "$ORDENES_IMAGE"

[ "$MODE" = --apply ] || exit 0

DOCKER_CONFIG=$(mktemp -d /tmp/eventpass-docker.XXXXXX)
export DOCKER_CONFIG
trap 'rm -rf "$DOCKER_CONFIG"' EXIT HUP INT TERM
if ! aws ecr get-login-password --region "$REGION" |
    docker login --username AWS --password-stdin "$REGISTRY" >/dev/null 2>"$DOCKER_CONFIG/login.err"; then
  cat "$DOCKER_CONFIG/login.err" >&2
  exit 1
fi

deploy_one() {
  service=$1
  db=$2
  image=$3
  stack="eventpass-$service"
  (cd "$ROOT/$service" && sh scripts/deploy-swarm.sh "$image")
  attempt=0
  while [ "$attempt" -lt 60 ]; do
    app_replicas=$(docker service ls --filter "name=${stack}_${service}" --format '{{.Replicas}}')
    db_replicas=$(docker service ls --filter "name=${stack}_${db}" --format '{{.Replicas}}')
    actual_image=$(docker service inspect --format '{{.Spec.TaskTemplate.ContainerSpec.Image}}' "${stack}_${service}")
    update=$(docker service inspect --format '{{if .UpdateStatus}}{{.UpdateStatus.State}}{{end}}' "${stack}_${service}")
    case "$actual_image" in "$image"|"$image"@*) ;; *) echo "Imagen inesperada en $stack: $actual_image" >&2; exit 1 ;; esac
    case "$update" in rollback*|paused) echo "Actualización fallida en $stack: $update" >&2; exit 1 ;; esac
    if [ "$app_replicas" = '2/2' ] && [ "$db_replicas" = '1/1' ] && [ "$update" != updating ]; then
      nodes=$(docker service ps --filter desired-state=running --format '{{.Node}}' "${stack}_${service}" | sort -u | paste -sd, -)
      printf '%s: API %s, base %s, nodos %s, imagen verificada\n' "$stack" "$app_replicas" "$db_replicas" "$nodes"
      return
    fi
    attempt=$((attempt + 1))
    sleep 5
  done
  echo "Réplicas incompletas en $stack" >&2
  exit 1
}

deploy_one users postgres "$USERS_IMAGE"
deploy_one tickets postgres "$TICKETS_IMAGE"
deploy_one eventos mysql "$EVENTOS_IMAGE"
deploy_one ordenes mysql "$ORDENES_IMAGE"

printf 'Servicios distribuidos:\n'
for stack in eventpass-users eventpass-tickets eventpass-eventos eventpass-ordenes; do
  docker stack services "$stack" --format '{{.Name}} {{.Replicas}}'
done
