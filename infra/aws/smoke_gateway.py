#!/usr/bin/env python3
"""Comprueba acceso externo y exclusión de rutas internas en API Gateway."""

import argparse
from urllib import error, request


def status(url, method="GET", token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    call = request.Request(url, method=method, headers=headers)
    try:
        with request.urlopen(call, timeout=12) as response:
            return response.status
    except error.HTTPError as exc:
        return exc.code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway-url", required=True)
    args = parser.parse_args()
    base = args.gateway_url.rstrip("/")
    cases = [
        ("GET", "/api/v1/eventos/1", None, 200),
        ("GET", "/api/v1/ordenes/1", None, 401),
        ("GET", "/api/v1/ordenes/1", "token-invalido", 403),
        ("GET", "/api/v1/tickets/mis-tickets?usuarioId=4", None, 401),
        ("POST", "/api/v1/interno/emisiones", None, 404),
        ("POST", "/api/v1/interno/ordenes/1/estado", None, 404),
        ("POST", "/api/v1/usuarios/staff", None, 404),
        ("POST", "/api/v1/eventos", None, 404),
        ("GET", "/actuator/health", None, 404),
    ]
    for method, path, token, expected in cases:
        actual = status(base + path, method, token)
        print(f"{method} {path}: {actual} (esperado {expected})")
        if actual != expected:
            raise RuntimeError(f"Protección incorrecta para {method} {path}")


if __name__ == "__main__":
    main()
