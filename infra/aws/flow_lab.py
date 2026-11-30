#!/usr/bin/env python3
"""Prueba desde un nodo del clúster una compra SQS real sin imprimir el JWT."""

import argparse
import json
import time
from urllib import error, request


def http(method, url, payload=None, token=None):
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    call = request.Request(url, data=body, headers=headers, method=method)
    try:
        with request.urlopen(call, timeout=8) as response:
            return response.status, json.load(response)
    except error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {url}: HTTP {exc.code}: {detail}") from exc


def run_purchase(users, orders, events, tickets, event_id, quantity, expect, before_order=None):
    """Ejecuta y verifica una compra; before_order permite iniciar una prueba de escalado."""
    email = f"ep3-{time.time_ns()}@example.invalid"
    password = "eventpasslab2026"
    _, before = http("GET", f"{events}/api/v1/eventos/{event_id}")
    status, buyer = http("POST", f"{users}/api/v1/usuarios",
                         {"nombre": "Comprador EP3", "email": email, "contrasena": password})
    if status != 201:
        raise RuntimeError(f"Registro respondió {status}")
    buyer_id = buyer["id"]
    status, login = http("POST", f"{users}/api/v1/auth/login",
                         {"email": email, "contrasena": password})
    if status != 200:
        raise RuntimeError(f"Login respondió {status}")
    token = login["token"]
    if before_order:
        before_order()
    status, order = http("POST", f"{orders}/api/v1/ordenes",
                         {"usuarioId": buyer_id, "eventoId": event_id,
                          "cantidad": quantity}, token)
    if status != 202 or order["estado"] != "PENDIENTE":
        raise RuntimeError(f"La orden no comenzó pendiente: HTTP {status}, {order}")
    order_id = order["ordenId"]
    print(f"Registro 201; login 200; orden {order_id} aceptada 202/PENDIENTE", flush=True)

    for _ in range(90):
        time.sleep(2)
        _, order = http("GET", f"{orders}/api/v1/ordenes/{order_id}", token=token)
        if order["estado"] != "PENDIENTE":
            break
    if order["estado"] != expect:
        raise RuntimeError(f"Orden {order_id}: se esperaba {expect}, obtuvo {order['estado']}")

    _, buyer_tickets = http("GET", f"{tickets}/api/v1/tickets/mis-tickets?usuarioId={buyer_id}",
                            token=token)
    issued = [ticket for ticket in buyer_tickets if ticket["ordenId"] == order_id]
    _, after = http("GET", f"{events}/api/v1/eventos/{event_id}")
    expected_count = quantity if expect == "EMITIDA" else 0
    expected_capacity = before["cupoDisponible"] - expected_count
    if len(issued) != expected_count or after["cupoDisponible"] != expected_capacity:
        raise RuntimeError(f"Orden {order_id}: tickets={len(issued)}, aforo={after['cupoDisponible']}; "
                           f"se esperaba {expected_count} y {expected_capacity}")
    if expect == "RECHAZADA" and order.get("motivo") != "AFORO_INSUFICIENTE":
        raise RuntimeError(f"Orden {order_id}: motivo inesperado {order.get('motivo')}")
    print(f"Orden {order_id}: {order['estado']}; tickets={len(issued)}; "
          f"aforo {before['cupoDisponible']}->{after['cupoDisponible']}")
    return {"order_id": order_id, "event_id": event_id,
            "before_capacity": before["cupoDisponible"], "after_capacity": after["cupoDisponible"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    destination = parser.add_mutually_exclusive_group(required=True)
    destination.add_argument("--manager-ip", help="IP privada del manager para pruebas desde el clúster")
    destination.add_argument("--gateway-url", help="URL pública de API Gateway para prueba externa")
    parser.add_argument("--event-id", type=int, required=True)
    parser.add_argument("--quantity", type=int, required=True)
    parser.add_argument("--expect", choices=("EMITIDA", "RECHAZADA"), required=True)
    args = parser.parse_args()
    if args.event_id <= 0 or args.quantity <= 0:
        parser.error("El evento y la cantidad deben ser positivos")

    if args.gateway_url:
        users = orders = events = tickets = args.gateway_url.rstrip("/")
    else:
        users = f"http://{args.manager_ip}:8080"
        orders = f"http://{args.manager_ip}:8083"
        events = f"http://{args.manager_ip}:8084"
        tickets = f"http://{args.manager_ip}:8081"
    run_purchase(users, orders, events, tickets, args.event_id, args.quantity, args.expect)


if __name__ == "__main__":
    main()
