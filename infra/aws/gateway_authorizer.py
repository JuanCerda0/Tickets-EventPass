"""Autoriza JWT de Users en API Gateway sin registrar ni devolver el token."""

import base64
import hashlib
import hmac
import json
import os
import time


HASHES = {"HS256": hashlib.sha256, "HS384": hashlib.sha384, "HS512": hashlib.sha512}


def _decode(segment):
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def handler(event, _context):
    try:
        headers = {key.lower(): value for key, value in event.get("headers", {}).items()}
        scheme, token = headers.get("authorization", "").split(" ", 1)
        if scheme.lower() != "bearer":
            return {"isAuthorized": False}
        parts = token.split(".")
        if len(parts) != 3:
            return {"isAuthorized": False}
        header = json.loads(_decode(parts[0]))
        algorithm = header.get("alg")
        if algorithm not in HASHES or header.get("typ", "JWT") != "JWT":
            return {"isAuthorized": False}
        key = base64.b64decode(os.environ["JWT_SECRET_BASE64"], validate=True)
        signature = hmac.new(key, f"{parts[0]}.{parts[1]}".encode("ascii"), HASHES[algorithm]).digest()
        if not hmac.compare_digest(signature, _decode(parts[2])):
            return {"isAuthorized": False}
        claims = json.loads(_decode(parts[1]))
        now = int(time.time())
        valid = (claims.get("iss") == "eventpass-users"
                 and str(claims.get("sub", "")).isdigit()
                 and claims.get("rol") in ("COMPRADOR", "STAFF")
                 and isinstance(claims.get("exp"), (int, float))
                 and claims["exp"] > now
                 and claims.get("nbf", 0) <= now)
        return {"isAuthorized": bool(valid)}
    except (ValueError, TypeError, KeyError, UnicodeError, AttributeError, OverflowError):
        return {"isAuthorized": False}
