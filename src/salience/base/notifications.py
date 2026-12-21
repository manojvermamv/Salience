import logging
from collections.abc import Sequence
from typing import Protocol
from urllib.parse import urlsplit

import httpx

from salience.base.store import BaseStore, Notification

MAX_ATTEMPTS = 5
_log = logging.getLogger("salience.base.notify")


class Notifier(Protocol):
    async def send(self, notification: Notification) -> None: ...


class LogNotifier:
    async def send(self, notification: Notification) -> None:
        _log.info("%s: %s", notification.kind, notification.summary)


def _check_url(url: str) -> None:
    message = "Webhook URL must use https (or http on localhost)."
    try:
        parts = urlsplit(url)
        host = parts.hostname
        parts.port  # noqa: B018 - raises ValueError on a malformed port
    except ValueError:
        raise ValueError(message) from None
    if not host or parts.username is not None or parts.password is not None:
        raise ValueError(message)
    if parts.scheme == "https":
        return
    if parts.scheme == "http" and host in ("127.0.0.1", "localhost", "::1"):
        return
    raise ValueError(message)


class WebhookNotifier:
    def __init__(self, url: str, *, client: httpx.AsyncClient | None = None) -> None:
        _check_url(url)
        self._url = url
        self._client = client

    async def send(self, notification: Notification) -> None:
        payload = {
            "id": notification.notification_id,
            "kind": notification.kind,
            "summary": notification.summary,
            "cycle_id": notification.cycle_id,
            "detail": notification.detail,
        }
        if self._client is not None:
            response = await self._client.post(self._url, json=payload)
        else:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.post(self._url, json=payload)
        response.raise_for_status()


async def deliver_pending(store: BaseStore, notifiers: Sequence[Notifier]) -> int:
    delivered = 0
    for notification in await store.list_notifications(undelivered_only=True):
        if notification.attempts >= MAX_ATTEMPTS:
            continue
        ok = True
        for notifier in notifiers:
            try:
                await notifier.send(notification)
            except Exception:
                _log.exception("Notification %s failed", notification.notification_id)
                ok = False
        await store.mark_notification(notification.notification_id, delivered=ok)
        delivered += ok
    return delivered
