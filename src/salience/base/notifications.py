import logging
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Protocol
from urllib.parse import urlsplit

import httpx

from salience.base.store import BaseStore, Notification
from salience.shared.clock import utcnow
from salience.shared.record import Record
from salience.told import kind_and_place

_LONGEST = timedelta(hours=6)
# How long to wait after each try that failed. All of them together are a little more than five days.
WAITS = (timedelta(seconds=2), timedelta(minutes=1), timedelta(minutes=10), timedelta(hours=1), *(_LONGEST,) * 20)
MAX_ATTEMPTS = len(WAITS) + 1
_CLOCKS_DIFFER = timedelta(minutes=5)
_log = logging.getLogger("salience.base.notify")


class Notifier(Protocol):
    async def send(self, notification: Notification) -> None: ...


class LogNotifier:
    async def send(self, notification: Notification) -> None:
        head = notification.detail.get("record")
        end = f" [record: entry {head['seq']}, {head['sha256']}]" if head else ""
        _log.info("%s: %s%s", notification.kind, notification.summary, end)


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
        # Whoever has the address can write to the channel, and these two tell the log what they ask for, and where.
        for name in ("httpx", "httpcore"):
            logging.getLogger(name).setLevel(logging.WARNING)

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


async def _with_the_record(notification: Notification, record: Record | None) -> Notification:
    head = await record.latest(notification.workspace_id) if record is not None else None
    if head is None:
        return notification
    return replace(notification, detail={**notification.detail, "record": {"seq": head.seq, "sha256": head.sha256}})


def _is_due(notification: Notification, now: datetime) -> bool:
    """Whether to try it now. A time further ahead than the longest wait was written by a clock that was wrong."""
    at = notification.next_try_at
    if at is None:
        return False
    return notification.attempts == 0 or at <= now or at > now + _LONGEST + _CLOCKS_DIFFER


def _why(error: Exception) -> str:
    """For the log. Never the error's own words: they have the whole address in them."""
    status = f", status {error.response.status_code}" if isinstance(error, httpx.HTTPStatusError) else ""
    return f"{kind_and_place(error)}{status}"


# (notification_id, notifier index) pairs already sent by this process, so a retry skips them.
_SENT: set[tuple[str, int]] = set()


async def deliver_pending(
    store: BaseStore,
    notifiers: Sequence[Notifier],
    *,
    sent: set[tuple[str, int]] | None = None,
    record: Record | None = None,
    clock: Callable[[], datetime] = utcnow,
) -> int:
    """Send undelivered notifications; one is marked delivered only once every notifier has taken it. One that failed is
    tried again after growing waits, for several days.

    Each carries the number and hash of the record's newest entry. Noted by whoever gets it, they show later whether the
    record was written anew.
    """
    sent = _SENT if sent is None else sent
    delivered = 0
    for notification in await store.list_notifications(undelivered_only=True):
        if not _is_due(notification, clock()):
            continue
        notification = await _with_the_record(notification, record)
        ok = True
        for index, notifier in enumerate(notifiers):
            key = (notification.notification_id, index)
            if key in sent:
                continue
            try:
                await notifier.send(notification)
            except Exception as error:
                _log.error("Notification %s could not be delivered: %s", notification.notification_id, _why(error))
                ok = False
            else:
                sent.add(key)
        tried = notification.attempts + 1
        again = None if ok or tried > len(WAITS) else clock() + WAITS[tried - 1]
        await store.mark_notification(notification.notification_id, delivered=ok, next_try_at=again)
        if again is None:
            sent.difference_update({(notification.notification_id, i) for i in range(len(notifiers))})
        delivered += ok
    return delivered
