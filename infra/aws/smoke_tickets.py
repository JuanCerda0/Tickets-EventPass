#!/usr/bin/env python3
"""Comprueba en Swarm la ruta interna sin crear tickets."""

import json
import subprocess
import time


REGION = "us-east-1"
MANAGER_ID = "i-045eedc6284531cab"


def aws(*arguments):
    result = subprocess.run(
        ["aws", *arguments, "--region", REGION, "--output", "json"],
        capture_output=True, text=True,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip())
    return json.loads(result.stdout) if result.stdout.strip() else {}


def main():
    command = """set -eu
cd /opt/eventpass/tickets
key=$(sed -n 's/^INTERNAL_SERVICE_KEY=//p' .env | tail -n 1)
test ${#key} -ge 32
url=http://127.0.0.1:8081/api/v1/interno/emisiones
without=$(curl -sS -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' -d '{}' "$url")
with=$(curl -sS -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' -H "X-EventPass-Service-Key: $key" -d '{}' "$url")
echo "Sin clave: $without; con clave y cuerpo inválido: $with"
test "$without" = 401
test "$with" = 400
"""
    sent = aws("ssm", "send-command", "--instance-ids", MANAGER_ID,
               "--document-name", "AWS-RunShellScript",
               "--comment", "EventPass smoke Tickets servicio",
               "--parameters", json.dumps({"commands": [command]}))
    command_id = sent["Command"]["CommandId"]
    for _ in range(60):
        time.sleep(2)
        try:
            result = aws("ssm", "get-command-invocation", "--command-id", command_id,
                         "--instance-id", MANAGER_ID)
        except RuntimeError as error:
            if "InvocationDoesNotExist" in str(error):
                continue
            raise
        if result["Status"] in ("Pending", "InProgress", "Delayed"):
            continue
        if result["Status"] != "Success" or result.get("ResponseCode") != 0:
            raise RuntimeError(f"Smoke falló: {result['Status']}; {result.get('StandardErrorContent', '')}")
        print(result["StandardOutputContent"].strip())
        return
    raise RuntimeError("El smoke de Tickets agotó el tiempo de espera")


if __name__ == "__main__":
    main()
