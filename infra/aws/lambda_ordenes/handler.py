"""Procesa órdenes pendientes de SQS tras reservar aforo en Eventos."""

import json
import logging
import os
from urllib import error, request


LOG = logging.getLogger(__name__)
LOG.setLevel(logging.INFO)
SERVICE_HEADER = "X-EventPass-Service-Key"


class ServiceError(Exception):
    def __init__(self, status, body):
        super().__init__(f"HTTP {status}")
        self.status = status
        self.body = body


def positive_int(value):
    return type(value) is int and value > 0


def parse_message(body):
    message = json.loads(body)
    if not isinstance(message, dict) or message.get("version") != 1 \
            or message.get("tipo") != "ORDEN_PENDIENTE" \
            or not all(positive_int(message.get(field)) for field in
                       ("ordenId", "usuarioId", "eventoId", "cantidad")):
        raise ValueError("Mensaje ORDEN_PENDIENTE inválido")
    return {field: message[field] for field in
            ("ordenId", "usuarioId", "eventoId", "cantidad")}


def config(required=None):
    names = ("ORDENES_BASE_URL", "EVENTOS_BASE_URL", "TICKETS_BASE_URL", "INTERNAL_SERVICE_KEY")
    required = required or names
    values = {name: os.environ.get(name, "").strip() for name in names}
    if any(not values[name] for name in required) or len(values["INTERNAL_SERVICE_KEY"]) < 32:
        raise ValueError("Falta configuración de endpoints o INTERNAL_SERVICE_KEY válida")
    if any(values[name] and not values[name].startswith(("http://", "https://")) for name in names[:3]):
        raise ValueError("Los endpoints deben usar HTTP o HTTPS")
    return values


def call(base, path, key, method="GET", payload=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {SERVICE_HEADER: key, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = request.Request(base.rstrip("/") + path, data=data, headers=headers, method=method)
    try:
        with request.urlopen(req, timeout=5) as response:
            body = response.read()
            return json.loads(body) if body else {}
    except error.HTTPError as exc:
        raise ServiceError(exc.code, exc.read().decode("utf-8", errors="replace")) from exc


def is_no_capacity(exc):
    if exc.status != 409:
        return False
    try:
        return json.loads(exc.body).get("code") == "AFORO_INSUFICIENTE"
    except (ValueError, AttributeError):
        return False


def expect_error(base, path, key, expected, method="GET", payload=None):
    try:
        call(base, path, key, method, payload)
    except ServiceError as exc:
        if exc.status == expected:
            return
        raise
    raise ValueError(f"La ruta de sondeo no devolvió HTTP {expected}")


def update_order(values, order_id, state, reason=None):
    response = call(
        values["ORDENES_BASE_URL"], f"/api/v1/interno/ordenes/{order_id}/estado",
        values["INTERNAL_SERVICE_KEY"], "PATCH",
        {"estado": state, "motivo": reason},
    )
    if response.get("estado") != state:
        raise ValueError("Órdenes no confirmó el estado solicitado")


def process(body):
    message = parse_message(body)
    values = config()
    order_id = message["ordenId"]
    key = values["INTERNAL_SERVICE_KEY"]

    order = call(values["ORDENES_BASE_URL"], f"/api/v1/interno/ordenes/{order_id}", key)
    if any(order.get(field) != message[field] for field in
           ("ordenId", "usuarioId", "eventoId", "cantidad")):
        raise ValueError("El mensaje no coincide con la orden persistida")
    if order.get("estado") in ("EMITIDA", "RECHAZADA"):
        LOG.info("Orden %s ya finalizada", order_id)
        return
    if order.get("estado") != "PENDIENTE":
        raise ValueError("La orden no está pendiente")

    try:
        reservation = call(
            values["EVENTOS_BASE_URL"],
            f"/api/v1/interno/eventos/{message['eventoId']}/reservas", key, "POST",
            {"ordenId": order_id, "cantidad": message["cantidad"]},
        )
    except ServiceError as exc:
        if is_no_capacity(exc):
            update_order(values, order_id, "RECHAZADA", "AFORO_INSUFICIENTE")
            LOG.info("Orden %s rechazada por aforo", order_id)
            return
        raise
    if reservation.get("resultado") != "RESERVADA" \
            or reservation.get("ordenId") != order_id \
            or reservation.get("eventoId") != message["eventoId"] \
            or reservation.get("cantidad") != message["cantidad"]:
        raise ValueError("Eventos no confirmó la reserva esperada")

    issued = call(values["TICKETS_BASE_URL"], "/api/v1/interno/emisiones", key, "POST", message)
    if issued.get("ordenId") != order_id \
            or not isinstance(issued.get("tickets"), list) \
            or len(issued["tickets"]) != message["cantidad"]:
        raise ValueError("Tickets no confirmó la emisión esperada")
    update_order(values, order_id, "EMITIDA")
    LOG.info("Orden %s emitida", order_id)


def lambda_handler(event, context):
    if event.get("smokePrivate") is True and not event.get("Records"):
        values = config()
        key = values["INTERNAL_SERVICE_KEY"]
        expect_error(values["ORDENES_BASE_URL"], "/api/v1/interno/ordenes/0", key, 404)
        expect_error(values["EVENTOS_BASE_URL"], "/api/v1/interno/eventos/0/reservas",
                     key, 400, "POST", {"ordenId": 0, "cantidad": 0})
        expect_error(values["TICKETS_BASE_URL"], "/api/v1/interno/emisiones",
                     key, 400, "POST", {})
        return {"ordersReachable": True, "eventsReachable": True, "ticketsReachable": True}

    if event.get("smokeTickets") is True and not event.get("Records"):
        values = config(("TICKETS_BASE_URL", "INTERNAL_SERVICE_KEY"))
        try:
            call(values["TICKETS_BASE_URL"], "/api/v1/interno/emisiones",
                 values["INTERNAL_SERVICE_KEY"], "POST", {})
        except ServiceError as exc:
            if exc.status == 400:
                return {"ticketsReachable": True}
            raise
        raise ValueError("Tickets aceptó una solicitud inválida")

    failures = []
    for record in event.get("Records", []):
        message_id = record["messageId"]
        try:
            process(record["body"])
        except (ServiceError, ValueError, KeyError, OSError) as exc:
            LOG.error("Falló mensaje %s: %s", message_id, exc)
            failures.append({"itemIdentifier": message_id})
    return {"batchItemFailures": failures}
