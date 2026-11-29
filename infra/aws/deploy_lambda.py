#!/usr/bin/env python3
"""Despliega el consumidor SQS y deja el disparador apagado hasta integrar Órdenes."""

import argparse
import io
import json
import os
import subprocess
import time
import zipfile
from pathlib import Path


REGION = "us-east-1"
FUNCTION = "eventpass-procesar-ordenes"
QUEUE = "eventpass-ordenes-pendientes"
MANAGER_ID = "i-045eedc6284531cab"


def aws(*arguments):
    result = subprocess.run(
        ["aws", *arguments, "--region", REGION, "--output", "json"],
        capture_output=True, text=True,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip())
    return json.loads(result.stdout) if result.stdout.strip() else {}


def wait_for_update():
    for _ in range(180):
        status = aws("lambda", "get-function-configuration", "--function-name", FUNCTION)
        if status.get("LastUpdateStatus", "Successful") == "Successful" and status["State"] == "Active":
            return
        if status.get("LastUpdateStatus") == "Failed" or status["State"] == "Failed":
            raise RuntimeError(status.get("LastUpdateStatusReason")
                               or status.get("StateReason", "Actualización Lambda fallida"))
        time.sleep(2)
    raise RuntimeError("Lambda no terminó su actualización")


def package_code():
    output = io.BytesIO()
    source = Path(__file__).parent / "lambda_ordenes" / "handler.py"
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.write(source, "handler.py")
    return output.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--enable", action="store_true", help="Habilita el disparador SQS")
    args = parser.parse_args()

    account = aws("sts", "get-caller-identity")["Account"]
    role = aws("iam", "get-role", "--role-name", "LabRole")["Role"]["Arn"]
    if not role.startswith(f"arn:aws:iam::{account}:role/"):
        raise RuntimeError("LabRole no pertenece a la cuenta activa")
    queue_url = aws("sqs", "get-queue-url", "--queue-name", QUEUE)["QueueUrl"]
    queue_arn = aws("sqs", "get-queue-attributes", "--queue-url", queue_url,
                    "--attribute-names", "QueueArn")["Attributes"]["QueueArn"]
    if not queue_arn.startswith(f"arn:aws:sqs:{REGION}:{account}:"):
        raise RuntimeError("La cola no pertenece a la cuenta y región activas")
    manager = aws("ec2", "describe-instances", "--instance-ids", MANAGER_ID)["Reservations"][0]["Instances"][0]
    subnet = manager["SubnetId"]
    security_group = manager["SecurityGroups"][0]["GroupId"]

    variables = {name: os.environ.get(name, "").strip() for name in
                 ("ORDENES_BASE_URL", "EVENTOS_BASE_URL", "TICKETS_BASE_URL", "INTERNAL_SERVICE_KEY")}
    if args.enable and (any(not value for value in variables.values())
                        or len(variables["INTERNAL_SERVICE_KEY"]) < 32):
        parser.error("--enable exige los tres *_BASE_URL y una INTERNAL_SERVICE_KEY de 32 caracteres")
    if args.enable and any(not variables[name].startswith(("http://", "https://")) for name in
                           ("ORDENES_BASE_URL", "EVENTOS_BASE_URL", "TICKETS_BASE_URL")):
        parser.error("Los *_BASE_URL deben usar HTTP o HTTPS")

    package_path = Path(__file__).parent / "lambda_ordenes" / ".deploy.zip"
    try:
        package_path.write_bytes(package_code())
        try:
            aws("lambda", "get-function", "--function-name", FUNCTION)
        except RuntimeError as error:
            if "ResourceNotFoundException" not in str(error):
                raise
            aws("lambda", "create-function", "--function-name", FUNCTION,
                "--runtime", "python3.12", "--handler", "handler.lambda_handler",
                "--role", role, "--timeout", "20", "--memory-size", "128",
                "--vpc-config", json.dumps({"SubnetIds": [subnet], "SecurityGroupIds": [security_group]}),
                "--environment", json.dumps({"Variables": variables}),
                "--zip-file", f"fileb://{package_path.resolve()}")
            wait_for_update()
        else:
            wait_for_update()
            aws("lambda", "update-function-code", "--function-name", FUNCTION,
                "--zip-file", f"fileb://{package_path.resolve()}")
            wait_for_update()
            if args.enable:
                aws("lambda", "update-function-configuration", "--function-name", FUNCTION,
                    "--environment", json.dumps({"Variables": variables}))
                wait_for_update()
    finally:
        package_path.unlink(missing_ok=True)

    mappings = aws("lambda", "list-event-source-mappings", "--function-name", FUNCTION,
                   "--event-source-arn", queue_arn)["EventSourceMappings"]
    if not mappings:
        mapping = aws("lambda", "create-event-source-mapping", "--function-name", FUNCTION,
                      "--event-source-arn", queue_arn, "--batch-size", "1",
                      "--function-response-types", "ReportBatchItemFailures",
                      "--enabled" if args.enable else "--no-enabled")
    else:
        mapping = mappings[0]
        if args.enable:
            mapping = aws("lambda", "update-event-source-mapping", "--uuid", mapping["UUID"],
                          "--enabled", "--function-response-types", "ReportBatchItemFailures")
    print(f"Función: {FUNCTION}; cola: {queue_arn}; mapping: {mapping['UUID']}")
    print("Disparador solicitado: habilitado" if args.enable else "Disparador conservado o creado apagado")


if __name__ == "__main__":
    main()
