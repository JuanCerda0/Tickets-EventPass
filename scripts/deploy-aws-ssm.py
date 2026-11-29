#!/usr/bin/env python3
"""Deploy the current Swarm stack through AWS Systems Manager Run Command."""

import argparse
import base64
import json
import re
import subprocess
import sys
import time
from pathlib import Path


REGION = "us-east-1"
MANAGER_ID = "i-045eedc6284531cab"
IMAGE_PATTERN = re.compile(
    r"(?P<account>\d{12})\.dkr\.ecr\.us-east-1\.amazonaws\.com/"
    r"(?P<repository>eventpass-(?:users|tickets)):(?P<sha>[0-9a-f]{40})\Z"
)


def aws(*args):
    result = subprocess.run(
        ["aws", *args, "--region", REGION, "--output", "json"],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def encoded_file(path):
    return base64.b64encode(path.read_bytes()).decode("ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--stack", required=True, choices=("eventpass-users", "eventpass-tickets"))
    args = parser.parse_args()

    match = IMAGE_PATTERN.fullmatch(args.image)
    if not match or match.group("repository") != args.stack:
        parser.error("La imagen debe ser ECR us-east-1, del stack indicado y con SHA completo")

    root = Path(__file__).resolve().parent.parent
    stack_file = encoded_file(root / "stack.swarm.yaml")
    deploy_file = encoded_file(root / "scripts" / "deploy-swarm.sh")
    service = args.stack.removeprefix("eventpass-")
    deploy_dir = f"/opt/eventpass/{service}"
    registry = f"{match.group('account')}.dkr.ecr.{REGION}.amazonaws.com"

    # These values are fixed or validated above. The .env remains only on the manager.
    command = f"""set -eu
install -d -m 755 {deploy_dir}/scripts
printf '%s' '{stack_file}' | base64 -d > {deploy_dir}/stack.swarm.yaml
printf '%s' '{deploy_file}' | base64 -d > {deploy_dir}/scripts/deploy-swarm.sh
test -f {deploy_dir}/.env || {{ echo 'Falta {deploy_dir}/.env en el manager' >&2; exit 1; }}
cd {deploy_dir}
aws ecr get-login-password --region {REGION} | docker login --username AWS --password-stdin {registry} >/dev/null
sh scripts/deploy-swarm.sh {args.image}
for attempt in $(seq 1 60); do
  app=$(docker service ls --filter name={args.stack}_{service} --format '{{{{.Replicas}}}}')
  db=$(docker service ls --filter name={args.stack}_postgres --format '{{{{.Replicas}}}}')
  current=$(docker service inspect --format '{{{{.Spec.TaskTemplate.ContainerSpec.Image}}}}' {args.stack}_{service})
  update=$(docker service inspect --format '{{{{if .UpdateStatus}}}}{{{{.UpdateStatus.State}}}}{{{{end}}}}' {args.stack}_{service})
  case "$current" in
    '{args.image}'|'{args.image}'@*) ;;
    *) echo "Swarm conserva otra imagen: $current" >&2; exit 1 ;;
  esac
  case "$update" in
    rollback*|paused) echo "Actualización de Swarm falló: $update" >&2; exit 1 ;;
  esac
  if [ "$app" = '2/2' ] && [ "$db" = '1/1' ] && [ "$update" != 'updating' ]; then
    echo '{args.stack}: aplicación 2/2, PostgreSQL 1/1, imagen {args.image}'
    exit 0
  fi
  sleep 5
done
echo 'Las réplicas no alcanzaron el estado esperado' >&2
docker stack services {args.stack} >&2
docker service ps {args.stack}_{service} >&2
exit 1
"""
    sent = aws(
        "ssm", "send-command",
        "--instance-ids", MANAGER_ID,
        "--document-name", "AWS-RunShellScript",
        "--comment", f"EventPass CD {args.stack} {match.group('sha')}",
        "--timeout-seconds", "600",
        "--parameters", json.dumps({"commands": [command]}),
    )
    command_id = sent["Command"]["CommandId"]
    print(f"SSM command: {command_id}", flush=True)

    for _ in range(130):
        time.sleep(5)
        try:
            invocation = aws(
                "ssm", "get-command-invocation",
                "--command-id", command_id,
                "--instance-id", MANAGER_ID,
            )
        except subprocess.CalledProcessError:
            # The invocation may not be visible immediately after send-command.
            continue
        status = invocation["Status"]
        if status not in ("Pending", "InProgress", "Delayed"):
            output = invocation.get("StandardOutputContent", "").strip()
            error = invocation.get("StandardErrorContent", "").strip()
            if output:
                print(output)
            if error:
                print(error, file=sys.stderr)
            if status != "Success" or invocation.get("ResponseCode") != 0:
                raise SystemExit(f"Despliegue SSM falló: {status}")
            return
    raise SystemExit(f"Tiempo de espera agotado; consulta el comando SSM {command_id}")


if __name__ == "__main__":
    main()
