#!/usr/bin/env python3
"""Create or reconcile EventPass order queues in AWS Academy us-east-1."""

import json
import subprocess
import time


REGION = "us-east-1"
PENDING_NAME = "eventpass-ordenes-pendientes"
FAILED_NAME = "eventpass-ordenes-fallidas"


def aws(*arguments):
    result = subprocess.run(
        ["aws", *arguments, "--region", REGION, "--output", "json"],
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip())
    return json.loads(result.stdout) if result.stdout.strip() else {}


def ensure_queue(name):
    try:
        return aws("sqs", "get-queue-url", "--queue-name", name)["QueueUrl"]
    except RuntimeError as error:
        if not any(code in str(error) for code in ("QueueDoesNotExist", "NonExistentQueue")):
            raise
    return aws("sqs", "create-queue", "--queue-name", name)["QueueUrl"]


def queue_arn(url):
    for _ in range(10):
        attributes = aws(
            "sqs", "get-queue-attributes", "--queue-url", url,
            "--attribute-names", "QueueArn",
        )["Attributes"]
        if arn := attributes.get("QueueArn"):
            return arn
        time.sleep(2)
    raise RuntimeError(f"SQS no entregó el ARN de {url}")


def configure(url, attributes):
    aws("sqs", "set-queue-attributes", "--queue-url", url,
        "--attributes", json.dumps(attributes))


def main():
    account = aws("sts", "get-caller-identity")["Account"]
    failed_url = ensure_queue(FAILED_NAME)
    failed_arn = queue_arn(failed_url)
    pending_url = ensure_queue(PENDING_NAME)
    pending_arn = queue_arn(pending_url)
    if not all(arn.startswith(f"arn:aws:sqs:{REGION}:{account}:")
               for arn in (failed_arn, pending_arn)):
        raise RuntimeError("Las colas no pertenecen a la cuenta y región activas")

    configure(failed_url, {
        "MessageRetentionPeriod": "1209600",
        "SqsManagedSseEnabled": "true",
        "RedriveAllowPolicy": json.dumps({
            "redrivePermission": "byQueue",
            "sourceQueueArns": [pending_arn],
        }),
    })
    configure(pending_url, {
        "VisibilityTimeout": "120",
        "ReceiveMessageWaitTimeSeconds": "20",
        "MessageRetentionPeriod": "345600",
        "SqsManagedSseEnabled": "true",
        "RedrivePolicy": json.dumps({
            "deadLetterTargetArn": failed_arn,
            "maxReceiveCount": 5,
        }),
    })
    print(f"Cuenta: {account}; región: {REGION}")
    print(f"Órdenes pendientes: {pending_url}")
    print(f"Órdenes fallidas: {failed_url}")


if __name__ == "__main__":
    main()
