"""How a person who is far away is told. With nobody at home the PC and its Hub are off, so the message goes straight to the phone's push service with
the subscription the phone gave to Faustus; Faustus itself may be the thing that is down. With the PC on, the Hub decides as always."""

from __future__ import annotations

import json
import logging
from typing import Any, Callable, Optional

from ..errors import SparkError
from . import webpush

log = logging.getLogger("prometheus.house.phone")


class Phone:
    def __init__(self, where: Callable[[], Optional[tuple[Any, str]]], *, send: Callable[..., dict[str, Any]] = webpush.tell):
        self.where = where                    # () -> (node, folder of Faustus) or None
        self.sender = send
        self._keys: dict[str, Any] = {}

    def keys(self) -> dict[str, Any]:
        """The two files the phone's subscription lives in, read every time (the phone may have renewed it); the last ones known if they cannot be."""
        place = self.where()
        if place:
            node, folder = place
            try:
                res = node.transport.run(f"cat '{folder}/data/push/vapid.json'; echo; echo @@@; cat '{folder}/data/push/subscriptions.json'", timeout=15)
                vapid, _, subs = res.out.partition("@@@")
                got = {"vapid": {k: v for k, v in json.loads(vapid).items() if k in ("private_key_pem", "public_key")},
                       "phones": [{k: p.get(k) for k in ("endpoint", "keys", "device_name", "last_ok", "failures")} for p in json.loads(subs).get("subscriptions") or []]}
                self._keys = got
            except (SparkError, ValueError, AttributeError) as exc:
                log.debug("phone keys: %s", exc)
        return self._keys

    def view(self) -> dict[str, Any]:
        """What can be said on a page: never the keys."""
        keys = self.keys()
        return {"ready": bool(keys.get("vapid") and keys.get("phones")), "phones": [p.get("device_name") or "" for p in keys.get("phones") or []]}

    def send(self, title: str, body: str, url: str, *, key: str, urgency: str = "high", actions: Optional[list[dict[str, str]]] = None) -> dict[str, Any]:
        keys = self.keys()
        if not keys.get("vapid") or not keys.get("phones"):
            return {"ok": False, "offline": False, "results": [], "error": "no phone"}
        message = {"title": title, "body": body, "url": url, "kind": "house", "id": key, **({"actions": actions[:2]} if actions else {})}
        return self.sender(keys, message, urgency=urgency)
