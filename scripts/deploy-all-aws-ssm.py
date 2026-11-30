#!/usr/bin/env python3
"""Ejecuta el plan o despliegue de los cuatro stacks Swarm por SSM."""

import argparse
import base64
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "infra" / "aws"))
from configure_tickets_lambda import MANAGER_ID, aws  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="despliega los cuatro stacks; por defecto solo muestra el plan")
    args = parser.parse_args()
    manager = aws("ec2", "describe-instances", "--instance-ids", MANAGER_ID)["Reservations"][0]["Instances"][0]
    if manager["State"]["Name"] != "running":
        raise RuntimeError("El manager debe estar encendido")
    script = Path(__file__).with_name("deploy-all-swarm.sh")
    encoded = base64.b64encode(script.read_bytes()).decode("ascii")
    mode = "--apply" if args.apply else "--plan"
    command = ("set -eu\n"
               "install -d -m 755 /opt/eventpass\n"
               f"printf '%s' '{encoded}' | base64 -d > /opt/eventpass/deploy-all-swarm.sh\n"
               f"sh /opt/eventpass/deploy-all-swarm.sh {mode}")
    sent = aws("ssm", "send-command", "--instance-ids", MANAGER_ID,
               "--document-name", "AWS-RunShellScript",
               "--comment", f"EventPass cuatro stacks {mode}",
               "--timeout-seconds", "1800",
               "--parameters", json.dumps({"commands": [command]}))
    command_id = sent["Command"]["CommandId"]
    print(f"SSM command: {command_id}", flush=True)
    for _ in range(300):
        time.sleep(5)
        try:
            result = aws("ssm", "get-command-invocation", "--command-id", command_id,
                         "--instance-id", MANAGER_ID)
        except RuntimeError as exc:
            if "InvocationDoesNotExist" in str(exc):
                continue
            raise
        if result["Status"] in ("Pending", "InProgress", "Delayed"):
            continue
        if result.get("StandardOutputContent"):
            print(result["StandardOutputContent"].strip())
        if result.get("StandardErrorContent"):
            print(result["StandardErrorContent"].strip(), file=sys.stderr)
        if result["Status"] != "Success" or result.get("ResponseCode") != 0:
            raise RuntimeError(f"SSM terminó en {result['Status']}; revisa {command_id}")
        return
    raise RuntimeError(f"SSM excedió el tiempo de espera; revisa {command_id}")


if __name__ == "__main__":
    main()
