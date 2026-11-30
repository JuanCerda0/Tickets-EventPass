#!/usr/bin/env python3
"""Compra externa mientras Eventos escala en Swarm, con restauración a 2 réplicas."""

import argparse
import json
import re
import time

from configure_tickets_lambda import MANAGER_ID, aws
from flow_lab import http, run_purchase


SERVICE = "eventpass-eventos_eventos"


def ssm(script, comment):
    sent = aws("ssm", "send-command", "--instance-ids", MANAGER_ID,
               "--document-name", "AWS-RunShellScript", "--comment", comment,
               "--timeout-seconds", "240",
               "--parameters", json.dumps({"commands": ["set -eu\n" + script]}))
    command_id = sent["Command"]["CommandId"]
    for _ in range(90):
        time.sleep(2)
        try:
            result = aws("ssm", "get-command-invocation", "--command-id", command_id,
                         "--instance-id", MANAGER_ID)
        except RuntimeError as exc:
            if "InvocationDoesNotExist" in str(exc):
                continue
            raise
        if result["Status"] in ("Pending", "InProgress", "Delayed"):
            continue
        if result["Status"] != "Success" or result.get("ResponseCode") != 0:
            raise RuntimeError(f"SSM {command_id}: {result['Status']}: "
                               f"{result.get('StandardErrorContent', '').strip()}")
        output = result.get("StandardOutputContent", "").strip()
        print(f"SSM {command_id}: {output}", flush=True)
        return output
    raise RuntimeError(f"SSM {command_id}: tiempo agotado")


def create_event():
    name = f"EP3 escalado {time.time_ns()}"
    body = json.dumps({"nombre": name, "fecha": "2026-12-02", "lugar": "AWS Academy",
                       "cupoTotal": 3, "cupoDisponible": 3})
    script = ("cd /opt/eventpass/eventos\n"
              "key=$(sed -n 's/^INTERNAL_SERVICE_KEY=//p' .env | head -n 1 | tr -d '\\r')\n"
              "[ \"${#key}\" -ge 32 ]\n"
              "curl -fsS --max-time 15 -X POST http://127.0.0.1:8084/api/v1/eventos "
              "-H \"X-EventPass-Service-Key: $key\" -H 'Content-Type: application/json' "
              f"--data '{body}'")
    output = ssm(script, "EventPass evento de prueba de escalado")
    event = json.loads(output)
    if event["cupoDisponible"] != 3 or event["nombre"] != name:
        raise RuntimeError("Evento de prueba no coincide con la solicitud")
    return event["id"]


def scale_to(replicas):
    output = ssm(f"docker service scale --detach=true {SERVICE}={replicas}\n"
                 f"docker service ls --filter name={SERVICE} --format 'REPLICAS={{{{.Replicas}}}}'",
                 f"EventPass escalar Eventos a {replicas}")
    match = re.search(r"REPLICAS=(\d+/\d+)", output)
    if not match:
        raise RuntimeError("No se pudo leer el estado de réplicas")
    return match.group(1)


def wait_replicas(replicas):
    script = ("for attempt in $(seq 1 90); do\n"
              f"  state=$(docker service ls --filter name={SERVICE} --format '{{{{.Replicas}}}}')\n"
              f"  [ \"$state\" = '{replicas}/{replicas}' ] && {{ echo \"REPLICAS=$state\"; exit 0; }}\n"
              "  sleep 2\n"
              "done\n"
              "echo 'Réplicas incompletas' >&2; exit 1")
    output = ssm(script, f"EventPass esperar Eventos {replicas}/{replicas}")
    if f"REPLICAS={replicas}/{replicas}" not in output:
        raise RuntimeError("Estado final inesperado de Swarm")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway-url", required=True)
    args = parser.parse_args()
    base = args.gateway_url.rstrip("/")
    account = aws("sts", "get-caller-identity")["Account"]
    if account != "058264497385":
        raise RuntimeError("La cuenta AWS no es el laboratorio EventPass")
    mappings = aws("lambda", "list-event-source-mappings",
                   "--function-name", "eventpass-procesar-ordenes")["EventSourceMappings"]
    if not any(mapping["State"] == "Enabled"
               and mapping.get("EventSourceArn", "").endswith(":eventpass-ordenes-pendientes")
               for mapping in mappings):
        raise RuntimeError("Activa el disparador SQS->Lambda antes de iniciar la prueba")
    current = ssm(f"docker service inspect --format '{{{{.Spec.Mode.Replicated.Replicas}}}}' {SERVICE}",
                  "EventPass verificar réplicas iniciales")
    if current != "2":
        raise RuntimeError(f"Se esperaban dos réplicas iniciales de Eventos; hay {current}")
    event_id = create_event()
    print(f"Evento de prueba {event_id} creado con 3 cupos", flush=True)

    try:
        def start_scale():
            state = scale_to(3)
            print(f"Escalado iniciado: {state}; enviando compra externa", flush=True)
            if state != "2/3":
                raise RuntimeError(f"No se observó la transición 2/3: {state}")

        run_purchase(base, base, base, base, event_id, 1, "EMITIDA", before_order=start_scale)
        during = ssm(f"docker service ls --filter name={SERVICE} --format '{{{{.Replicas}}}}'",
                     "EventPass réplicas tras compra durante escalado")
        print(f"Réplicas al finalizar la primera compra: {during}", flush=True)
        wait_replicas(3)
        print("Eventos estable en 3/3 después de la compra", flush=True)
    finally:
        scale_to(2)
        wait_replicas(2)
        print("Eventos restaurado a 2/2", flush=True)

    run_purchase(base, base, base, base, event_id, 1, "EMITIDA")
    status, event = http("GET", f"{base}/api/v1/eventos/{event_id}")
    if status != 200 or event["cupoDisponible"] != 1:
        raise RuntimeError("El evento no conservó el aforo esperado después del escalado")
    print(f"Prueba completa: evento {event_id} conserva 1 cupo", flush=True)


if __name__ == "__main__":
    main()
