"""Casos de autenticación del Gateway con JWT firmados como Users."""

import base64
import hashlib
import hmac
import json
import os
import time
import unittest
from unittest.mock import patch

import gateway_authorizer


def segment(value):
    return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()


def signed_token(secret, expiration):
    content = f'{segment({"alg": "HS256", "typ": "JWT"})}.{segment({"iss": "eventpass-users", "sub": "4", "rol": "COMPRADOR", "exp": expiration})}'
    signature = base64.urlsafe_b64encode(hmac.new(secret, content.encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
    return f"{content}.{signature}"


class GatewayAuthorizerTest(unittest.TestCase):
    def test_firma_valida_y_firma_alterada(self):
        secret = b"a" * 32
        with patch.dict(os.environ, {"JWT_SECRET_BASE64": base64.b64encode(secret).decode()}):
            token = signed_token(secret, int(time.time()) + 60)
            self.assertTrue(gateway_authorizer.handler({"headers": {"Authorization": f"Bearer {token}"}}, None)["isAuthorized"])
            first = token.split(".")[2][0]
            altered = token.rsplit(".", 1)[0] + "." + ("A" if first != "A" else "B") + token.split(".")[2][1:]
            self.assertFalse(gateway_authorizer.handler({"headers": {"Authorization": f"Bearer {altered}"}}, None)["isAuthorized"])

    def test_expirado_o_sin_token(self):
        secret = b"b" * 32
        with patch.dict(os.environ, {"JWT_SECRET_BASE64": base64.b64encode(secret).decode()}):
            token = signed_token(secret, int(time.time()) - 60)
            self.assertFalse(gateway_authorizer.handler({"headers": {"authorization": f"Bearer {token}"}}, None)["isAuthorized"])
            self.assertFalse(gateway_authorizer.handler({"headers": {}}, None)["isAuthorized"])


if __name__ == "__main__":
    unittest.main()
