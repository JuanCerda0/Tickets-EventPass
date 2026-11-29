#!/usr/bin/env python3
"""Configura la clave compartida y la conexión privada Lambda -> Tickets."""

import json
import os
import re
import subprocess
import time
from pathlib import Path


REGION = "us-east-1"
MANAGER_ID = "i-045eedc6284531cab"
FUNCTION = "eventpass-procesar-ordenes"


def aws(*arguments):
    result = subprocess.run(
        ["aws", *arguments, "--region", REGION, "--output", "json"],
        capture_output=True, text=True,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip())
    return json.loads(result.stdout) if result.stdout.strip() else {}


def service_key():
    key = os.environ.get("INTERNAL_SERVICE_KEY", "")
    if not key:
        env_file = Path(__file__).resolve().parents[2] / ".env"
        if env_file.exists():
            for line in env_file.read_text(encoding="utf-8").splitlines():
                if line.startswith("INTERNAL_SERVICE_KEY="):
                    key = line.partition("=")[2]
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,}", key):
        raise ValueError("Define INTERNAL_SERVICE_KEY de 32+ caracteres alfanuméricos en el entorno o .env local")
    return key


def wait_lambda():
    for _ in range(90):
        config = aws("lambda", "get-function-configuration", "--function-name", FUNCTION)
        if config.get("State") == "Active" and config.get("LastUpdateStatus") == "Successful":
            return
        if config.get("State") == "Failed" or config.get("LastUpdateStatus") == "Failed":
            raise RuntimeError(config.get("LastUpdateStatusReason") or config.get("StateReason"))
        time.sleep(2)
    raise RuntimeError("Lambda no terminó la configuración")


def wait_ssm(command_id):
    for _ in range(90):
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
            raise RuntimeError(f"SSM falló: {result['Status']}; {result.get('StandardErrorContent', '')}")
        return
    raise RuntimeError("SSM no terminó la configuración")


def main():
    key = service_key()
    account = aws("sts", "get-caller-identity")["Account"]
    manager = aws("ec2", "describe-instances", "--instance-ids", MANAGER_ID)["Reservations"][0]["Instances"][0]
    if manager["State"]["Name"] != "running":
        raise RuntimeError("El manager debe estar encendido")
    group = manager["SecurityGroups"][0]["GroupId"]
    private_ip = manager["PrivateIpAddress"]
    function = aws("lambda", "get-function-configuration", "--function-name", FUNCTION)
    if function["FunctionArn"].split(":")[4] != account:
        raise RuntimeError("Lambda no pertenece a la cuenta activa")

    permissions = aws("ec2", "describe-security-groups", "--group-ids", group)["SecurityGroups"][0]["IpPermissions"]
    allows_self = any(rule.get("IpProtocol") == "tcp"
                      and rule.get("FromPort", 65536) <= 8081 <= rule.get("ToPort", -1)
                      and any(pair.get("GroupId") == group for pair in rule.get("UserIdGroupPairs", []))
                      for rule in permissions)
    if not allows_self:
        aws("ec2", "authorize-security-group-ingress", "--group-id", group,
            "--ip-permissions", json.dumps([{
                "IpProtocol": "tcp", "FromPort": 8081, "ToPort": 8081,
                "UserIdGroupPairs": [{"GroupId": group, "Description": "Lambda EventPass a Tickets"}],
            }]))

    command = (
        "set -eu\n"
        "cd /opt/eventpass/tickets\n"
        "test -f .env\n"
        "sed -i '/^INTERNAL_SERVICE_KEY=/d' .env\n"
        f"printf '%s\\n' 'INTERNAL_SERVICE_KEY={key}' >> .env\n"
        "chmod 600 .env\n"
    )
    sent = aws("ssm", "send-command", "--instance-ids", MANAGER_ID,
               "--document-name", "AWS-RunShellScript",
               "--comment", "EventPass configurar Tickets Lambda",
               "--parameters", json.dumps({"commands": [command]}))
    wait_ssm(sent["Command"]["CommandId"])

    variables = function.get("Environment", {}).get("Variables", {}).copy()
    variables["TICKETS_BASE_URL"] = f"http://{private_ip}:8081"
    variables["INTERNAL_SERVICE_KEY"] = key
    aws("lambda", "update-function-configuration", "--function-name", FUNCTION,
        "--environment", json.dumps({"Variables": variables}))
    wait_lambda()
    print(f"Tickets y Lambda configurados en cuenta {account}; URL privada: http://{private_ip}:8081")
    print("Clave compartida configurada; el disparador SQS sigue sin cambios")


if __name__ == "__main__":
    main()
