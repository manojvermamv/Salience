import logging
from collections.abc import Sequence
from typing import Protocol

import httpx

from salience.base.store import BaseStore, Notification

MAX_ATTEMPTS = 5
_log = logging.getLogger("salience.base.notify")


class Notifier(Protocol):
    async def send(self, notification: Notification) -> None: ...


class LogNotifier:
    async def send(self, notification: Notification) -> None:
        _log.info("%s: %s", notification.kind, notification.summary)


class WebhookNotifier:
    def __init__(self, url: str, *, client: httpx.AsyncClient | None = None) -> None:
        if not (
            url.startswith("https://")
            or url.startswith("http://127.0.0.1")
            or url.startswith("http://localhost")
        ):
            raise ValueError("Webhook URL must use https (or http on localhost).")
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
