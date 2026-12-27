import json
import logging
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from salience.base.contracts import GoalSpec
from salience.base.notifications import MAX_ATTEMPTS, WebhookNotifier, deliver_pending
from salience.base.store import NewEvent
from salience.base.store_memory import InMemoryBaseStore
from support.steady import WS as ENV_WS
from support.steady import Env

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


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 24, 9, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.mark.asyncio
async def test_a_channel_that_is_away_is_tried_for_days_with_growing_waits() -> None:
    store, cycle = await make_store()
    await store.save_cycle(cycle, [NewEvent("b", "Loud.", notify=True)])
    clock, begun, tries = Clock(), datetime(2026, 12, 24, 9, tzinfo=UTC), []

    class Away:
        async def send(self, notification) -> None:
            tries.append(clock.now - begun)
            raise RuntimeError("down")

    while clock.now - begun < timedelta(days=9):
        await deliver_pending(store, [Away()], clock=clock)
        clock.now += timedelta(seconds=2) if clock.now - begun < timedelta(minutes=2) else timedelta(minutes=5)
    waits = [later - earlier for earlier, later in zip(tries, tries[1:], strict=False)]
    assert waits == sorted(waits) and waits[0] == timedelta(seconds=2)
    assert len(tries) == MAX_ATTEMPTS and timedelta(days=5) < tries[-1] < timedelta(days=6)
    (n,) = await store.list_notifications(undelivered_only=True)
    assert (n.attempts, n.next_try_at) == (MAX_ATTEMPTS, None)


@pytest.mark.asyncio
async def test_a_message_arrives_when_the_channel_is_back_after_the_computer_woke() -> None:
    store, cycle = await make_store()
    await store.save_cycle(cycle, [NewEvent("b", "Loud.", notify=True)])
    clock, ok, log = Clock(), Ok(), Ok()
    for seconds in range(0, 90, 2):
        clock.now = datetime(2026, 12, 24, 9, tzinfo=UTC) + timedelta(seconds=seconds)
        await deliver_pending(store, [log, Failing() if seconds < 15 else ok], clock=clock)
    assert (len(ok.sent), len(log.sent)) == (1, 1)
    assert await store.list_notifications(undelivered_only=True) == []


@pytest.mark.asyncio
async def test_a_time_from_a_clock_that_was_wrong_has_come() -> None:
    store, cycle = await make_store()
    await store.save_cycle(cycle, [NewEvent("b", "Loud.", notify=True)])
    clock, ok = Clock(), Ok()
    clock.now += timedelta(days=400)
    await deliver_pending(store, [Failing()], clock=clock)
    clock.now -= timedelta(days=400)
    assert await deliver_pending(store, [ok], clock=clock) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [503, 302, None])
@pytest.mark.parametrize("host", ["hooks.example", "Hooks.Example", "hooks.example:443"])
async def test_the_log_says_what_failed_and_never_where_the_webhook_is(caplog, host: str, answer: int | None) -> None:
    store, cycle = await make_store()
    await store.save_cycle(cycle, [NewEvent("b", "Loud.", notify=True)])

    def route(request: httpx.Request) -> httpx.Response:
        if answer is None:
            raise httpx.ConnectError(f"no way to {request.url}", request=request)
        return httpx.Response(answer, headers={"location": "https://hooks.example/other/SECRET"})

    caplog.set_level(logging.DEBUG)
    async with httpx.AsyncClient(transport=httpx.MockTransport(route)) as client:
        hook = WebhookNotifier(f"https://{host}/services/T0/SECRET", client=client)
        assert await deliver_pending(store, [hook]) == 0
    assert "SECRET" not in caplog.text and "hooks.example" not in caplog.text.lower()
    assert ("ConnectError" if answer is None else f"status {answer}") in caplog.text


@pytest.mark.asyncio
async def test_the_status_says_what_has_not_reached_the_owner() -> None:
    env = Env()
    await env.goal()

    async def says() -> tuple[int, str]:
        status = await env.panic.status(ENV_WS)
        return status.undelivered, status.undelivered_says

    await env.store.add_notification(ENV_WS, "b", "Loud.")
    assert await says() == (0, "")  # it was not tried yet
    await deliver_pending(env.store, [Failing()], clock=env.clock)
    assert await says() == (
        1, "1 notification has not reached you. It is tried again by itself. Read it with `content base notifications`."
    )
    for _ in range(MAX_ATTEMPTS):
        env.clock.forward(hours=6)
        await deliver_pending(env.store, [Failing()], clock=env.clock)
    await env.store.add_notification(ENV_WS, "b", "Another.")
    await deliver_pending(env.store, [Failing()], clock=env.clock)
    assert (await says())[1].startswith(
        "2 notifications have not reached you. 1 of them is tried again; the others were given up after five days."
    )
    await deliver_pending(env.store, [Ok()], clock=lambda: env.clock() + timedelta(seconds=3))
    assert await says() == (1, "1 notification has not reached you. It was tried for five days and given up. "
                               "Read it with `content base notifications`.")
    env.clock.forward(days=31)
    assert await says() == (0, "")


@pytest.mark.asyncio
async def test_delivery_needs_every_notifier() -> None:
    store, cycle = await make_store()
    await store.save_cycle(cycle, [NewEvent("b", "Loud.", notify=True)])
    ok, clock = Ok(), Clock()
    assert await deliver_pending(store, [ok, Failing()], clock=clock) == 0
    assert len(await store.list_notifications(undelivered_only=True)) == 1
    clock.now += timedelta(seconds=2)
    assert await deliver_pending(store, [ok], clock=clock) == 1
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
    ok, clock = Ok(), Clock()
    flaky = Failing()
    assert await deliver_pending(store, [ok, flaky], clock=clock) == 0
    clock.now += timedelta(seconds=2)
    assert await deliver_pending(store, [ok, flaky], clock=clock) == 0
    assert len(ok.sent) == 1
    (n,) = await store.list_notifications(undelivered_only=True)
    assert n.attempts == 2
    later = Ok()
    clock.now += timedelta(minutes=1)
    assert await deliver_pending(store, [ok, later], clock=clock) == 1
    assert len(ok.sent) == 1 and len(later.sent) == 1
