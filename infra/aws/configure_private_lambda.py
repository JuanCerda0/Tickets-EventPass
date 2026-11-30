#!/usr/bin/env python3
"""Configura las tres URL privadas de Lambda sin activar SQS ni exponer la clave."""

import json

from configure_tickets_lambda import FUNCTION, MANAGER_ID, aws, service_key, wait_lambda


def main():
    account = aws("sts", "get-caller-identity")["Account"]
    manager = aws("ec2", "describe-instances", "--instance-ids", MANAGER_ID)["Reservations"][0]["Instances"][0]
    if manager["State"]["Name"] != "running":
        raise RuntimeError("El manager debe estar encendido")
    group = manager["SecurityGroups"][0]["GroupId"]
    address = manager["PrivateIpAddress"]
    function = aws("lambda", "get-function-configuration", "--function-name", FUNCTION)
    if function["FunctionArn"].split(":")[4] != account:
        raise RuntimeError("Lambda no pertenece a la cuenta activa")
    if group not in function.get("VpcConfig", {}).get("SecurityGroupIds", []):
        raise RuntimeError("Lambda y el manager no comparten el grupo de seguridad")

    key = service_key()
    variables = function.get("Environment", {}).get("Variables", {}).copy()
    if variables.get("INTERNAL_SERVICE_KEY") != key:
        raise RuntimeError("La clave local de Tickets y la de Lambda no coinciden")
    permissions = aws("ec2", "describe-security-groups", "--group-ids", group)["SecurityGroups"][0]["IpPermissions"]
    for port in (8083, 8084):
        allowed = any(rule.get("IpProtocol") == "tcp"
                      and rule.get("FromPort", 65536) <= port <= rule.get("ToPort", -1)
                      and any(pair.get("GroupId") == group for pair in rule.get("UserIdGroupPairs", []))
                      for rule in permissions)
        if not allowed:
            aws("ec2", "authorize-security-group-ingress", "--group-id", group,
                "--ip-permissions", json.dumps([{
                    "IpProtocol": "tcp", "FromPort": port, "ToPort": port,
                    "UserIdGroupPairs": [{"GroupId": group,
                                           "Description": f"Lambda EventPass a {port}"}],
                }]))
    variables.update({
        "ORDENES_BASE_URL": f"http://{address}:8083",
        "EVENTOS_BASE_URL": f"http://{address}:8084",
        "TICKETS_BASE_URL": f"http://{address}:8081",
    })
    aws("lambda", "update-function-configuration", "--function-name", FUNCTION,
        "--environment", json.dumps({"Variables": variables}))
    wait_lambda()
    print(f"Lambda configurada con Órdenes, Eventos y Tickets en {address}; disparador SQS sin cambios")


if __name__ == "__main__":
    main()
