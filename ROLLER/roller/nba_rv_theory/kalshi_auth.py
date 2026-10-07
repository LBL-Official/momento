"""Kalshi handshake signing (RSA-PSS SHA-256, salt = digest length), used ONLY for the WebSocket
``GET /trade-api/ws/v2`` handshake. Same algorithm as ``crates/kalshi/src/auth.rs``: the signed
payload is ``f"{timestamp_ms}{METHOD}{path}"``; headers ``KALSHI-ACCESS-KEY``,
``KALSHI-ACCESS-TIMESTAMP``, ``KALSHI-ACCESS-SIGNATURE``.

The secret file has the production shape ``{"environment", "api_key_id", "private_key_pem"}``
(``crates/kalshi/src/secret.rs``). Its contents are never logged. There is no REST signing here:
every REST call in this package is unsigned/public.
"""

from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass
from pathlib import Path

WS_SIGN_PATH = "/trade-api/ws/v2"


class SecretError(RuntimeError):
    pass


@dataclass
class Credentials:
    environment: str
    api_key_id: str
    _private_key: object

    @classmethod
    def from_secret_file(cls, path: str, expected_env: str = "production") -> "Credentials":
        from cryptography.hazmat.primitives import serialization
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise SecretError("kalshi secret file missing") from exc
        except json.JSONDecodeError as exc:
            raise SecretError("kalshi secret json malformed") from exc
        env = str(raw.get("environment") or "")
        if env != expected_env:
            raise SecretError(f"kalshi secret environment {env!r} != {expected_env!r}")
        key_id = str(raw.get("api_key_id") or "")
        pem = str(raw.get("private_key_pem") or "")
        if not key_id or not pem:
            raise SecretError("kalshi secret incomplete")
        key = serialization.load_pem_private_key(pem.encode("utf-8"), password=None)
        return cls(env, key_id, key)

    def sign_headers(self, method: str = "GET", path: str = WS_SIGN_PATH, now_ms: int | None = None) -> dict:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        ts = str(now_ms if now_ms is not None else int(time.time() * 1000))
        payload = f"{ts}{method}{path}".encode("utf-8")
        sig = self._private_key.sign(payload, padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH), hashes.SHA256())
        return {"KALSHI-ACCESS-KEY": self.api_key_id, "KALSHI-ACCESS-TIMESTAMP": ts,
                "KALSHI-ACCESS-SIGNATURE": base64.b64encode(sig).decode("ascii")}

    def redacted(self) -> dict:
        return {"environment": self.environment, "api_key_id_prefix": self.api_key_id[:6] + "…", "purpose": "WS_HANDSHAKE_ONLY"}
