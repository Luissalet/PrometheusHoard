"""A message to the phone without going through any app that may be down: Web Push (RFC 8291 and RFC 8292) with ``cryptography`` alone.

The phone gave its subscription to Faustus; this reads the same two files (``push/vapid.json`` and ``push/subscriptions.json``). It is one file on
purpose: ``lookout.py`` takes it along to other Sparks, where nothing of the family is installed."""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.request
from typing import Any, Optional
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, hmac, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

GONE = (404, 410)


def enc(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def dec(text: str) -> bytes:
    return base64.urlsafe_b64decode(text.strip() + "=" * (-len(text.strip()) % 4))


def _mac(key: bytes, data: bytes) -> bytes:
    h = hmac.HMAC(key, hashes.SHA256())
    h.update(data)
    return h.finalize()


def _raw(key: Any) -> bytes:
    return key.public_bytes(encoding=serialization.Encoding.X962, format=serialization.PublicFormat.UncompressedPoint)


def seal(message: bytes, p256dh: str, auth: str, *, salt: Optional[bytes] = None, own: Any = None) -> bytes:
    """The body only that phone can read (one ``aes128gcm`` record)."""
    theirs, secret = dec(p256dh), dec(auth)
    salt, own = salt or os.urandom(16), own or ec.generate_private_key(ec.SECP256R1())
    mine = _raw(own.public_key())
    shared = own.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), theirs))
    ikm = _mac(_mac(secret, shared), b"WebPush: info\x00" + theirs + mine + b"\x01")
    prk = _mac(salt, ikm)
    key, nonce = _mac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16], _mac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    return salt + (4096).to_bytes(4, "big") + bytes([len(mine)]) + mine + AESGCM(key).encrypt(nonce, message + b"\x02", b"")


def signature(endpoint: str, vapid: dict[str, str], contact: str = "mailto:faustus@localhost") -> str:
    """The ``Authorization`` header: who sends it, signed with the key the phone was subscribed with."""
    parts = urlsplit(endpoint)
    claims = {"aud": f"{parts.scheme}://{parts.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": contact}
    text = ".".join(enc(json.dumps(x, separators=(",", ":")).encode()) for x in ({"typ": "JWT", "alg": "ES256"}, claims))
    key = serialization.load_pem_private_key(vapid["private_key_pem"].encode("ascii"), password=None)
    r, s = decode_dss_signature(key.sign(text.encode("ascii"), ec.ECDSA(hashes.SHA256())))
    return f"vapid t={text}.{enc(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}, k={vapid['public_key']}"


def post(url: str, body: bytes, headers: dict[str, str], timeout: float = 15.0) -> int:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers, method="POST"), timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except OSError:
        return 0


def send(phone: dict[str, Any], vapid: dict[str, str], message: dict[str, Any], *, ttl: int = 86400, urgency: str = "high", poster: Any = post) -> dict[str, Any]:
    """One message to one phone: ``{ok, status, gone}``. Status 0 is no way out to the internet."""
    try:
        body = seal(json.dumps(message, separators=(",", ":")).encode("utf-8"), phone["keys"]["p256dh"], phone["keys"]["auth"])
        headers = {"Content-Type": "application/octet-stream", "Content-Encoding": "aes128gcm", "TTL": str(int(ttl)), "Urgency": urgency,
                   "Authorization": signature(phone["endpoint"], vapid)}
    except Exception as exc:  # noqa: BLE001 - a subscription that cannot be used is an answer, not a crash
        return {"ok": False, "status": -1, "gone": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
    status = poster(phone["endpoint"], body, headers)
    return {"ok": 200 <= status < 300, "status": status, "gone": status in GONE}


def tell(keys: dict[str, Any], message: dict[str, Any], **how: Any) -> dict[str, Any]:
    """The same message to every phone in ``{"vapid": {...}, "phones": [...]}``."""
    results = [{"phone": p.get("device_name") or "", **send(p, keys["vapid"], message, **how)} for p in keys.get("phones") or []] if keys.get("vapid") else []
    return {"ok": any(r["ok"] for r in results), "offline": bool(results) and all(r["status"] == 0 for r in results), "results": results}
