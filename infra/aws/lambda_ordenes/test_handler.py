"""Pruebas independientes del consumidor SQS, sin servicios ni AWS reales."""

import json
import os
import unittest
from unittest.mock import patch

import handler


MESSAGE = {"version": 1, "tipo": "ORDEN_PENDIENTE", "ordenId": 901,
           "usuarioId": 12, "eventoId": 45, "cantidad": 2}
CONFIG = {"ORDENES_BASE_URL": "http://ordenes", "EVENTOS_BASE_URL": "http://eventos",
          "TICKETS_BASE_URL": "http://tickets", "INTERNAL_SERVICE_KEY": "a" * 32}


class HandlerTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, CONFIG)
        self.env.start()
        self.addCleanup(self.env.stop)

    def event(self, *messages):
        return {"Records": [{"messageId": str(i), "body": json.dumps(message)}
                            for i, message in enumerate(messages)]}

    def test_emite_despues_de_reservar_y_confirma_orden(self):
        calls = []

        def fake_call(base, path, key, method="GET", payload=None):
            calls.append((base, path, method, payload))
            if base == "http://ordenes" and method == "GET":
                return {**MESSAGE, "estado": "PENDIENTE"}
            if base == "http://eventos":
                return {"resultado": "RESERVADA", "ordenId": 901, "eventoId": 45, "cantidad": 2}
            if base == "http://tickets":
                return {"ordenId": 901, "tickets": [{"codigo": "uno"}, {"codigo": "dos"}]}
            return {"estado": "EMITIDA"}

        with patch.object(handler, "call", side_effect=fake_call):
            self.assertEqual(handler.lambda_handler(self.event(MESSAGE), None),
                             {"batchItemFailures": []})
        self.assertEqual([entry[0] for entry in calls],
                         ["http://ordenes", "http://eventos", "http://tickets", "http://ordenes"])
        self.assertEqual(calls[-1][3], {"estado": "EMITIDA", "motivo": None})

    def test_sin_cupos_rechaza_sin_emitir_tickets(self):
        calls = []

        def fake_call(base, path, key, method="GET", payload=None):
            calls.append((base, method, payload))
            if method == "GET":
                return {**MESSAGE, "estado": "PENDIENTE"}
            if base == "http://eventos":
                raise handler.ServiceError(409, '{"code":"AFORO_INSUFICIENTE","detail":"No hay cupos suficientes"}')
            return {"estado": "RECHAZADA"}

        with patch.object(handler, "call", side_effect=fake_call):
            self.assertEqual(handler.lambda_handler(self.event(MESSAGE), None),
                             {"batchItemFailures": []})
        self.assertEqual([entry[0] for entry in calls],
                         ["http://ordenes", "http://eventos", "http://ordenes"])
        self.assertEqual(calls[-1][2], {"estado": "RECHAZADA", "motivo": "AFORO_INSUFICIENTE"})

    def test_otro_conflicto_de_reserva_se_reintenta(self):
        def fake_call(base, path, key, method="GET", payload=None):
            if method == "GET":
                return {**MESSAGE, "estado": "PENDIENTE"}
            raise handler.ServiceError(409, '{"code":"RESERVA_CONFLICTO"}')

        with patch.object(handler, "call", side_effect=fake_call):
            self.assertEqual(handler.lambda_handler(self.event(MESSAGE), None),
                             {"batchItemFailures": [{"itemIdentifier": "0"}]})

    def test_falla_parcial_y_no_acepta_mensaje_con_datos_distintos(self):
        def fake_call(base, path, key, method="GET", payload=None):
            if base == "http://ordenes":
                return {**MESSAGE, "cantidad": 3, "estado": "PENDIENTE"}
            self.fail("No debe llamar a Eventos o Tickets")

        with patch.object(handler, "call", side_effect=fake_call):
            result = handler.lambda_handler(self.event(MESSAGE, MESSAGE), None)
        self.assertEqual(result, {"batchItemFailures": [
            {"itemIdentifier": "0"}, {"itemIdentifier": "1"}]})

    def test_orden_finalizada_no_repite_efectos(self):
        with patch.object(handler, "call", return_value={**MESSAGE, "estado": "EMITIDA"}) as call:
            self.assertEqual(handler.lambda_handler(self.event(MESSAGE), None),
                             {"batchItemFailures": []})
        self.assertEqual(call.call_count, 1)

    def test_smoke_tickets_exige_autenticacion_y_validacion(self):
        with patch.object(handler, "call", side_effect=handler.ServiceError(400, "Bad Request")) as call:
            self.assertEqual(handler.lambda_handler({"smokeTickets": True}, None),
                             {"ticketsReachable": True})
        self.assertEqual(call.call_args.args[0:2],
                         ("http://tickets", "/api/v1/interno/emisiones"))
        self.assertEqual(call.call_args.args[3:], ("POST", {}))

    def test_smoke_private_comprueba_los_tres_destinos_sin_efectos(self):
        def fake_call(base, path, key, method="GET", payload=None):
            status = 404 if base == "http://ordenes" else 400
            raise handler.ServiceError(status, "error esperado")

        with patch.object(handler, "call", side_effect=fake_call) as call:
            result = handler.lambda_handler({"smokePrivate": True}, None)
        self.assertEqual(result, {"ordersReachable": True, "eventsReachable": True,
                                  "ticketsReachable": True})
        self.assertEqual([entry.args[0] for entry in call.call_args_list],
                         ["http://ordenes", "http://eventos", "http://tickets"])

    def test_smoke_private_rechaza_un_destino_sin_clave_valida(self):
        with patch.object(handler, "call", side_effect=handler.ServiceError(401, "Unauthorized")):
            with self.assertRaises(handler.ServiceError):
                handler.lambda_handler({"smokePrivate": True}, None)


if __name__ == "__main__":
    unittest.main()
