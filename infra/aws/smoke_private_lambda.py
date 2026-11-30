#!/usr/bin/env python3
"""Invoca las tres sondas privadas de Lambda sin crear órdenes, reservas ni tickets."""

import json
import subprocess
import tempfile
from pathlib import Path

from configure_tickets_lambda import FUNCTION, REGION


def main():
    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory) / "response.json"
        result = subprocess.run(
            ["aws", "lambda", "invoke", "--region", REGION, "--function-name", FUNCTION,
             "--cli-binary-format", "raw-in-base64-out", "--payload", '{"smokePrivate":true}',
             str(output), "--output", "json"],
            capture_output=True, text=True, check=True,
        )
        metadata = json.loads(result.stdout)
        response = json.loads(output.read_text(encoding="utf-8"))
    expected = {"ordersReachable": True, "eventsReachable": True, "ticketsReachable": True}
    if metadata.get("FunctionError") or response != expected:
        raise RuntimeError(f"Sonda privada falló: {response}")
    print("Lambda alcanzó Órdenes, Eventos y Tickets con la clave compartida; sin escrituras")


if __name__ == "__main__":
    main()
