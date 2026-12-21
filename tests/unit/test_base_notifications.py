import json

import httpx
import pytest

from salience.base.contracts import GoalSpec
from salience.base.notifications import MAX_ATTEMPTS, WebhookNotifier, deliver_pending
from salience.base.store import InMemoryBaseStore, NewEvent

WS = "00000000-0000-4000-8000-000000000001"
PROG = "00000000-0000-4000-8000-000000000002"


class Failing:
    async def send(self, notification) -> None:
        raise RuntimeError("down")


class Ok:
    def __init__(self) -> None:
        self.sent = []

    async def send(self, notification) -> None:
        self.sent.append(notification)


async def make_store():
    store = InMemoryBaseStore()
    goal = await store.create_goal(GoalSpec(workspace_id=WS, content_program_id=PROG, niche="n"))
    cycle = await store.create_cycle(goal.goal_id, [])
    return store, cycle


@pytest.mark.asyncio
async def test_notify_event_enqueues_one_notification() -> None:
    store, cycle = await make_store()
    await store.save_cycle(
        cycle, [NewEvent("a", "Quiet."), NewEvent("b", "Loud.", {"k": 1}, notify=True)]
    )
    items = await store.list_notifications()
    assert len(items) == 1
    assert (items[0].kind, items[0].summary, items[0].detail) == ("b", "Loud.", {"k": 1})
    assert len(await store.list_events(cycle.cycle_id)) == 2


@pytest.mark.asyncio
async def test_failing_notifier_retries_then_stops() -> None:
    store, cycle = await make_store()
    await store.save_cycle(cycle, [NewEvent("b", "Loud.", notify=True)])
    assert await deliver_pending(store, [Failing()]) == 0
    (n,) = await store.list_notifications(undelivered_only=True)
    assert n.attempts == 1
    for _ in range(MAX_ATTEMPTS + 2):
        await deliver_pending(store, [Failing()])
    (n,) = await store.list_notifications(undelivered_only=True)
    assert n.attempts == MAX_ATTEMPTS


@pytest.mark.asyncio
async def test_delivery_needs_every_notifier() -> None:
    store, cycle = await make_store()
    await store.save_cycle(cycle, [NewEvent("b", "Loud.", notify=True)])
    ok = Ok()
    assert await deliver_pending(store, [ok, Failing()]) == 0
    assert len(await store.list_notifications(undelivered_only=True)) == 1
    assert await deliver_pending(store, [ok]) == 1
    assert await store.list_notifications(undelivered_only=True) == []


def test_webhook_rejects_plain_http() -> None:
    with pytest.raises(ValueError):
        WebhookNotifier("http://example.com/x")
    WebhookNotifier("http://127.0.0.1:9/x")
    WebhookNotifier("https://example.com/x")


@pytest.mark.asyncio
async def test_webhook_posts_json_and_raises_on_error() -> None:
    store, cycle = await make_store()
    await store.save_cycle(cycle, [NewEvent("b", "Loud.", {"k": 1}, notify=True)])
    (n,) = await store.list_notifications()
    seen = []
    status = {"code": 200}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(status["code"])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        hook = WebhookNotifier("https://example.com/x", client=client)
        await hook.send(n)
        status["code"] = 500
        with pytest.raises(httpx.HTTPStatusError):
            await hook.send(n)
    assert seen[0] == {
        "id": n.notification_id,
        "kind": "b",
        "summary": "Loud.",
        "cycle_id": cycle.cycle_id,
        "detail": {"k": 1},
    }


@pytest.mark.parametrize(
    "url",
    ["http://localhost.evil.com/x", "http://127.0.0.1.evil.com/x", "http://localhost@evil.com/x",
     "https://user:pw@example.com/x", "ftp://example.com/x", "https:///x", "http://[::2]/x"],
)
def test_webhook_rejects_lookalike_urls(url) -> None:
    with pytest.raises(ValueError):
        WebhookNotifier(url)


@pytest.mark.parametrize("url", ["http://127.0.0.1:9000/hook", "https://example.com/hook", "http://localhost/x", "http://[::1]:80/x"])
def test_webhook_accepts_good_urls(url) -> None:
    WebhookNotifier(url)


@pytest.mark.asyncio
async def test_runner_delivers_even_when_the_tick_fails() -> None:
    import asyncio

    from salience.base.runtime import BaseRuntime, run_forever

    store, cycle = await make_store()
    await store.save_cycle(cycle, [NewEvent("b", "Loud.", notify=True)])

    class BrokenOrchestrator:
        async def tick(self) -> int:
            raise RuntimeError("tick broke")

    ok = Ok()
    runtime = BaseRuntime(
        store=store, orchestrator=BrokenOrchestrator(), approvals=None, notifiers=[ok], budgets=None, panic=None
    )
    task = asyncio.create_task(run_forever(runtime, interval_seconds=0))
    for _ in range(50):
        await asyncio.sleep(0)
        if ok.sent:
            break
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert len(ok.sent) == 1
    assert await store.list_notifications(undelivered_only=True) == []


@pytest.mark.asyncio
async def test_retry_does_not_resend_to_a_notifier_that_already_succeeded() -> None:
    store, cycle = await make_store()
    await store.save_cycle(cycle, [NewEvent("b", "Loud.", notify=True)])
    ok = Ok()
    flaky = Failing()
    assert await deliver_pending(store, [ok, flaky]) == 0
    assert await deliver_pending(store, [ok, flaky]) == 0
    assert len(ok.sent) == 1
    (n,) = await store.list_notifications(undelivered_only=True)
    assert n.attempts == 2
    later = Ok()
    assert await deliver_pending(store, [ok, later]) == 1
    assert len(ok.sent) == 1 and len(later.sent) == 1
