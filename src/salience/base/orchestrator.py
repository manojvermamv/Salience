"""Step machine that carries one content cycle from research to publication."""

import copy
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from typing import Literal, cast

from salience.base import tries, videos
from salience.base.approvals import SAYS_TOO_MUCH
from salience.base.contracts import TERMINAL_STATES, Actor, Approval, Cycle, Goal, Stage
from salience.base.control import FINISHED
from salience.base.cycle_words import (
    GOAL_STOPPED_SENTENCE,
    STEP_WORDS,
    advice_on,
    refusal_sentence,
    shown_advice,
    without_ids,
)
from salience.base.holds import Hold, is_due
from salience.base.payloads import CycleData, HaltableStage, JobKey, WordsOrder
from salience.base.steps.changes import SAVES, Changes, order_stands
from salience.base.steps.core import GATES, JOB_KEYS, Step, logger, require_owner
from salience.base.steps.gates import may_not_say
from salience.base.steps.making import ENDED_BY_ITSELF
from salience.base.steps.posts import resumed_by
from salience.base.steps.runs import HALT_KEYS, StartFailed, has_a_run
from salience.base.store import NewEvent
from salience.shared.record import Note
from salience.shared.types import Detail
from salience.told import Conflict, Refused, kind_and_place

MAX_RESUMES = 3
MAX_TICK_FAILURES = 3
PARKED_SENTENCE = "There was an error inside this system, so this was put aside."
SETUP_LOOKED_AT = "It is tried again by itself, to see whether what was missing is there now."
# What the publish gate asks about a video that another cycle made.
_OF_A_FINISHED_VIDEO = frozenset(
    {"production_id", "plan_job_id", "creative_job_id", "video_sha256", "picture_sha256", "go_ahead_used", "words"}
)


def _with_runs_recorded(before: Cycle, after: Cycle, events: list[NewEvent]) -> list[NewEvent]:
    """The events with what the record says of the older steps that pay or publish. A video's takes and the posts are
    recorded where each is written down."""
    keys: dict[Stage, JobKey] = {"creative": "creative_job_id", "publication": "publication_job_id"}
    key = keys.get(before.stage)
    if key is None or "production_id" in after.data or not events:
        return events
    if key == "creative_job_id" and "cycle_budget_id" not in after.data:
        return events  # it can pay for nothing
    job_id = after.data.get(key) or before.data.get(key)
    if job_id is None:
        return events
    what = "Paid creative work" if key == "creative_job_id" else "Publishing"
    kind = "paid" if key == "creative_job_id" else "public"
    detail: Detail = {"cycle_id": before.cycle_id, "job_id": job_id}
    told = []
    if key not in before.data:
        told.append(Note(f"{kind}_start", "base", f"{what} was started.", detail))
    if after.stage != before.stage or after.state != before.state:
        told.append(Note(f"{kind}_outcome", "base", events[0].summary, detail | {"state": after.state}))
    first, *rest = events
    return [replace(first, recorded=(*first.recorded, *told)), *rest]


class Orchestrator(Changes):
    async def start_cycle(self, goal_id: str, actor: Actor) -> Cycle:
        require_owner(actor)
        goal = await self._store.get_goal(goal_id)
        if goal.stopped:
            raise Refused("goal is stopped")
        if actor.is_person:
            return await self._store.create_cycle(goal_id, [NewEvent("cycle_started", "It was started.")])
        says = f"{actor.called} started it."
        told = (Note("start", actor.label, says, {"goal_id": goal_id}),)
        return await self._store.create_cycle(goal_id, [NewEvent("cycle_started", says, recorded=told)])

    async def post_finished(self, cycle: Cycle, goal_id: str, actor: Actor) -> Cycle:
        """Begin at the publish gate of a goal of its own with the video or the text that `cycle` made. All that is asked
        and checked there is what any post has to pass."""
        require_owner(actor)
        async with self._lock(cycle.cycle_id):
            # Under the lock that a change of the video takes too, so neither begins in the middle of the other.
            now = await self._store.get_cycle(cycle.cycle_id)
            is_the_same = all(now.data.get(name) == cycle.data.get(name) for name in ("video_sha256", "words"))
            what = "text" if "words" in cycle.data else "video"
            if now.state not in ENDED_BY_ITSELF or not is_the_same:
                raise Conflict(f"This {what} is being changed. Post it when it is finished again.")
            kept = {name: value for name, value in now.data.items() if name in _OF_A_FINISHED_VIDEO}
            data = cast(CycleData, {"attempts": {}, **copy.deepcopy(kept)})
            says = f"{actor.called} wants to post a {what} that is finished."
            told = Note("start", actor.label, says, {"goal_id": goal_id, "made_in": cycle.cycle_id})
            event = NewEvent("cycle_started", says, {"made_in": cycle.cycle_id}, recorded=(told,))
            return await self._store.create_cycle(goal_id, [event], begin=("publish_gate", data))

    async def post_text(self, goal_id: str, order: WordsOrder, actor: Actor) -> Cycle:
        """Begin at the publish gate of a goal of its own with words that have no video. A person is always asked."""
        require_owner(actor)
        says = f"{actor.called} wants to post {'a thread' if len(order['parts']) > 1 else 'a text'}."
        event = NewEvent("cycle_started", says, recorded=(Note("start", actor.label, says, {"goal_id": goal_id}),))
        data = cast(CycleData, {"attempts": {}, "words": order})
        return await self._store.create_cycle(goal_id, [event], begin=("publish_gate", data))

    async def advance(self, cycle_id: str) -> Cycle:
        async with self._lock(cycle_id):
            cycle = await self._store.get_cycle(cycle_id)
            if await self._was_answered(cycle):
                # Whoever answered has shown that everything can be reached, so nothing is waited for.
                cycle = self._as_it_was(cycle, copy.deepcopy(cycle.data))
            step = await self._step(cycle)
            if step is None:
                return cycle
            updated, events = step
            try:
                return await self._store.save_cycle(updated, _with_runs_recorded(cycle, updated, events))
            except Conflict:
                # Side effects of the lost step are safe to repeat: control starts reuse the
                # same idempotency key and gates reuse their unconsumed approval.
                now = await self._store.get_cycle(cycle_id)
                await self._stop_what_was_lost(updated, now, cycle.data.get("run_key"))
                return now

    async def run_until_blocked(self, cycle_id: str, max_steps: int = 40) -> Cycle:
        cycle = await self._store.get_cycle(cycle_id)
        for _ in range(max_steps):
            after = await self.advance(cycle_id)
            changed = after.revision != cycle.revision
            cycle = after
            if not changed or cycle.state != "running":
                break
        return cycle

    async def tick(self) -> int:
        try:
            await self._approvals.expire_due()
        except Exception:
            logger.exception("Expiring approval requests failed; advancing cycles anyway")
        try:
            # Finished cycles' budgets refuse further reservations, and their unspent limit returns to the goal.
            await self._budgets.close_finished()
        except Exception:
            logger.exception("Closing finished cycle budgets failed; advancing cycles anyway")
        touched = 0
        for cycle in await self._store.list_due_cycles(self._clock()):
            try:
                touched += await self._try_again(cycle.cycle_id)
            except Exception:
                logger.exception("Trying cycle %s again failed; it is tried in the next round", cycle.cycle_id)
        for cycle in await self._store.list_active_cycles():
            try:
                after = await self.run_until_blocked(cycle.cycle_id)
            except Exception as error:
                logger.error("Advancing cycle %s failed: %s", cycle.cycle_id, kind_and_place(error))
                touched += await self._count_failure(cycle.cycle_id, error)
                continue
            self._failures.pop(cycle.cycle_id, None)
            touched += after.revision != cycle.revision
        return touched + await self._look_after_held_posts()

    async def _count_failure(self, cycle_id: str, error: Exception) -> int:
        """Park a cycle after its third consecutive failed tick. Returns 1 when it was parked.

        When the database or Temporal was away, it is looked at again by itself, with all that it had.
        """
        failures = self._failures.get(cycle_id, 0) + 1
        if failures < MAX_TICK_FAILURES:
            self._failures[cycle_id] = failures
            return 0
        self._failures.pop(cycle_id, None)
        try:
            async with self._lock(cycle_id):
                cycle = await self._store.get_cycle(cycle_id)
                if cycle.state not in ("running", "waiting"):
                    return 0
                data = copy.deepcopy(cycle.data)
                if tries.is_outage(error):
                    zone = self._zones.get(cycle.goal_id, "UTC")
                    comes = tries.out_of_reach(data, cycle.state, self._clock(), zone)
                    step = self._hold_as(cycle, data, comes, detail={"error": type(error).__name__})
                else:
                    hold = Hold("needs_owner", PARKED_SENTENCE)
                    step = self._held(cycle, data, hold, {"error": type(error).__name__})
                    if cycle.state == "waiting":
                        tries.park(data, cycle.state, self._clock())  # its request stays open, and an answer counts
                await self._store.save_cycle(*step)
        except Exception:
            logger.exception("Parking cycle %s failed", cycle_id)
            return 0
        return 1

    async def _was_answered(self, cycle: Cycle) -> bool:
        """Whether a cycle was put aside while it waited for a person, and they have answered since."""
        if cycle.state != "held" or cycle.data.get("parked", {}).get("state") != "waiting":
            return False
        if cycle.pending_approval_id is None:
            return False
        request = await self._store.get_approval(cycle.pending_approval_id)
        return request.status != "pending" and request.status != "expired"

    async def _try_again(self, cycle_id: str) -> int:
        """Go on by itself with a held cycle whose time has come. Returns 1 when it goes on.

        Saved with the cycle's revision, so of two processes one goes on with it. It never counts as one of the owner's
        resumes. Only research is begun anew; everywhere else the step is looked at again as it stands (see `tries`).
        """
        async with self._lock(cycle_id):
            cycle, now = await self._store.get_cycle(cycle_id), self._clock()
            if cycle.state != "held" or cycle.retry_at is None or not is_due(cycle.retry_at, now):
                return 0
            goal, data = await self._goal_of(cycle), copy.deepcopy(cycle.data)
            events: list[NewEvent] = []
            if goal.stopped:
                goes_on = replace(cycle, state="running", data=data)  # and its next step stops it
            elif "parked" in data:
                goes_on = self._as_it_was(cycle, data)
            else:
                part = data.get("held_part")
                if cycle.hold_cause == "needs_setup" and await self._is_set_up(part, goal) is False:
                    return await self._look_later(replace(cycle, retry_at=now + tries.LOOK_AT_SETUP))
                if cycle.stage == "research":
                    not_yet, events = await self._begin_anew(cycle, data)
                    if not_yet is not None:
                        return await self._look_later(not_yet, events)
                tries.count_try(data, cycle.stage)
                data.pop("held_reason", None)
                goes_on = replace(cycle, state="running", data=data)
                if cycle.hold_cause == "needs_setup":
                    events = [*events, NewEvent("tried_again", SETUP_LOOKED_AT, {"stage": cycle.stage})]
            try:
                await self._store.save_cycle(goes_on, events)
            except Conflict:
                return 0  # another process goes on with it, or somebody has stopped it
            return 1

    async def _look_later(self, cycle: Cycle, events: Sequence[NewEvent] = ()) -> int:
        try:
            await self._store.save_cycle(cycle, events)
        except Conflict:
            pass
        return 0

    async def _is_set_up(self, part: str | None, goal: Goal) -> bool | None:
        """Whether what was missing is there now. None when nobody here can tell, so that only trying the step shows it.
        Free, and nothing is started by asking."""
        if part is None or not self._can_look(part):
            return None
        if part == "studio":
            return self._videos is not None
        try:
            if part in self._setup:
                return await self._setup[part](goal)
            return self._posting is not None and await self._posting.is_set_up(goal, part)
        except Exception as error:
            # Only the type: the text of an error can hold an address or a key.
            logger.error("Asking whether %s is set up failed (%s).", part, type(error).__name__)
            return False

    async def resume(self, cycle_id: str, actor: Actor) -> Cycle:
        require_owner(actor)
        async with self._lock(cycle_id):
            cycle = await self._store.get_cycle(cycle_id)
            if cycle.state != "held":
                raise Refused("This is not held, so there is nothing to let go on.")
            if "parked" in cycle.data:
                # Nothing failed but the look. So nothing is begun anew, and it is none of the owner's three tries.
                back = self._as_it_was(cycle, copy.deepcopy(cycle.data))
                return await self._store.save_cycle(back, [resumed_by(cycle, actor)])
            has_places = bool((await self._goal_of(cycle)).spec.places)
            if has_places and cycle.stage == "publication":
                return await self._resume_posts(cycle, actor)
            data = copy.deepcopy(cycle.data)
            attempts = data.setdefault("attempts", {})
            tries.owner_goes_on(data, cycle.stage)
            job_key = JOB_KEYS.get(cycle.stage)
            ordered = copy.deepcopy(data)
            await self._find_lost_run(cycle.stage, data)
            earlier = await self._ended_run(cycle.stage, data)
            if earlier is not None and earlier.state not in FINISHED and data.get("halt_failed"):
                # It never heard that it should stop, so it is asked once more now.
                await self._cancel_run(cast(HaltableStage, cycle.stage), earlier.job_id)
                earlier = await self._earlier_run(cycle.stage, earlier.job_id)
            goes_on = order_stands(earlier, data)
            if goes_on:
                # The cycle was only parked. It takes its run up again, or orders it once more by the same key, which
                # begins one that was booked and never began. A start that is only slow then is this very run.
                data = ordered
            elif earlier is not None and earlier.state not in FINISHED:
                raise Refused("The earlier run of this step has not stopped yet.")
            elif earlier is None or earlier.state != "succeeded":
                # Retry under the next attempt. A run that succeeded meanwhile is kept for the next advance.
                used = attempts.get(cycle.stage, 0)
                # Asking whether a place can be used starts nothing, so it may be done as often as the owner likes.
                if used >= MAX_RESUMES and not (has_places and cycle.stage == "publish_gate"):
                    raise Refused("this step has been resumed too many times")
                attempts[cycle.stage] = used + 1
                if job_key:
                    data.pop(job_key, None)
                data.pop("run_key", None)
                if cycle.stage == "brief":
                    data.pop("video_revision", None)
            if not goes_on:
                data.pop("stage_started_at", None)
            data.pop("held_reason", None)
            # Any run asked to stop has ended (checked above), so its stop request is history.
            for key in HALT_KEYS:
                data.pop(key, None)
            updated = replace(cycle, state="running", data=data, pending_approval_id=None)
            saved = await self._store.save_cycle(
                updated, [resumed_by(cycle, actor)]
            )
        # Outside the lock: advance takes it itself.
        if cycle.stage in GATES:
            return await self.advance(cycle_id)
        return saved

    async def advise(self, approval: Approval, actor: Actor, action: Literal["approve", "reject"], reason: str) -> None:
        """Write down what an agent says of a request that a person answers. It changes nothing: the request stays open,
        and the person reads this beside it. The same advice once more is not written again."""
        said: Detail = {"approval_id": approval.approval_id, "by": actor.label, "action": action, "reason": reason.strip()}
        async with self._lock(approval.cycle_id):
            for _ in range(SAVES):
                cycle = await self._store.get_cycle(approval.cycle_id)
                before = advice_on(approval.approval_id, await self._store.list_events(cycle.cycle_id))
                if any(shown_advice(one) == shown_advice(said) for one in before):
                    return
                if cycle.pending_approval_id != approval.approval_id:
                    raise Conflict("This request is not open any more.")
                yes = "yes" if action == "approve" else "no"
                event = NewEvent("advised", f"{actor.called} advises {yes}. A person still decides.", said)
                try:
                    await self._store.save_cycle(cycle, [event])
                    return
                except Conflict:
                    continue
        raise Conflict("This video is moving on just now. Try again in a moment.")

    async def end(
        self,
        cycle_id: str,
        actor: Actor,
        *,
        summary: str | None = None,
        notify: bool = True,
        pressed_at: datetime | None = None,
    ) -> Cycle:
        """Stop a cycle that has not finished, cancelling its open request and any run of a step still going.

        A cycle that has stopped stays as it is, except that its run is asked again if it could not be asked before.
        `summary` is the timeline line and the reason recorded on a cancelled request; without one it says who ended it. A caller that
        ends many cycles at once passes `notify=False` and sends one notification itself. It gives `pressed_at`, when it
        began, since the runner may come to a cycle before it does.
        """
        require_owner(actor)
        summary = summary or f"{actor.called} ended it."
        async with self._lock(cycle_id):
            cycle = await self._store.get_cycle(cycle_id)
            again = self.may_be_asked_again(cycle)
            if cycle.state in TERMINAL_STATES and not again:
                return cycle
            data, events = await self._halt_in_flight(cycle, summary, pressed_at)
            if not again:
                data["stopped_at"] = self._clock().isoformat()
                told = Note("stop", actor.label, without_ids(summary), {"cycle_id": cycle_id, "stage": cycle.stage})
                events = [NewEvent("stopped", summary, notify=notify, recorded=(told,)), *events]
            elif not events and data == cycle.data:
                return cycle
            left = await self.replies_left(cycle)
            events += [NewEvent("replies_left", left, notify=True)] if left else []
            updated = replace(cycle, state="stopped", pending_approval_id=None, data=data)
            return await self._store.save_cycle(updated, events)

    async def stop_goal(self, goal_id: str, actor: Actor, *, line: str | None = None) -> Goal:
        """`line` is for a caller that ends the cycles itself and sends one notification for all. A tick that comes
        to a cycle first then writes the same line, and no notification."""
        require_owner(actor)
        if line is None:
            self._stop_lines.pop(goal_id, None)
        else:
            self._stop_lines[goal_id] = line
        return await self._store.stop_goal(goal_id, who=actor.label)

    async def _step(self, cycle: Cycle) -> Step | None:
        if cycle.state in TERMINAL_STATES or cycle.state == "held":
            return None
        goal = await self._goal_of(cycle)
        self._zones[goal.goal_id] = goal.spec.time_zone or "UTC"
        if goal.stopped:
            line = self._stop_lines.get(goal.goal_id)
            halted, asked = await self._halt_in_flight(cycle, line or "The goal was stopped.")
            step = self._to(
                replace(cycle, pending_approval_id=None),
                halted,
                state="stopped",
                kind="stopped",
                summary=line or GOAL_STOPPED_SENTENCE,
                notify=line is None,
            )
            return step[0], [*step[1], *asked]
        data = copy.deepcopy(cycle.data)
        data.setdefault("attempts", {})
        if cycle.state == "waiting":
            if not cycle.pending_approval_id:
                return self._held(cycle, data, Hold("needs_owner", "This lost track of its approval request."))
            approval = await self._store.get_approval(cycle.pending_approval_id)
            if approval.status in ("pending", "approved") and await self._was_changed(data):
                # The video was changed, and the program ended before its cycle went back.
                return self._plan_again(cycle, goal, data)
            if approval.status == "pending" and cycle.stage in ("create_gate", "publish_gate"):
                gone = await self._not_said_any_more(goal, data)
                if gone is not None:  # whoever answers has to know, so they are not left with the question as it was
                    await self._approvals.cancel(approval.approval_id, videos.about(goal.spec, SAYS_TOO_MUCH))
                    return self._held(replace(cycle, pending_approval_id=None), data, may_not_say(gone))
            return await self._on_decision(cycle, goal, data, approval)
        if "change" in data:
            return (await self._finish_change(cycle, goal, data))[0]
        if self._beyond_mode(cycle, goal, data):
            await self._find_lost_run(cycle.stage, data)
            if self._beyond_mode(cycle, goal, data):
                return self._mode_gone(cycle, data, await self._left_by(cycle))
        if cycle.stage in GATES:
            return await self._open_gate(cycle, goal, data)
        try:
            if cycle.stage == "research" and goal.spec.channel is not None and "plan" not in data:
                return await self._choose(cycle, goal, data)
            if cycle.stage == "research":
                return await self._research(cycle, goal, data)
            if cycle.stage == "brief":
                return await self._brief(cycle, goal, data)
            if cycle.stage == "creative":
                return await self._creative(cycle, goal, data)
            return await self._publication(cycle, goal, data)
        except StartFailed as failed:
            word = STEP_WORDS[cycle.stage]
            summary = refusal_sentence(f"The {word} step could not start", failed.message)
            return self._held(cycle, data, Hold("needs_owner", summary), {"reason": failed.message})

    async def _halt_in_flight(
        self, cycle: Cycle, reason: str, pressed_at: datetime | None = None
    ) -> tuple[CycleData, list[NewEvent]]:
        """Cancel what is still running for this cycle.

        Returns the cycle data to save (with `halt_requested_at` and `halted_stage` when a
        cancellation was requested) and the "asked to stop" events. The runs may take a moment to
        stop, so the events only say they were asked.
        """
        if cycle.pending_approval_id:
            await self._approvals.cancel(cycle.pending_approval_id, reason)
        data = copy.deepcopy(cycle.data)
        events = await self._drop_change(data, reason)
        left = await self._left_by(cycle)
        if left:
            events.append(NewEvent("posts_stay", without_ids(left)))
        if not has_a_run(cycle.stage):
            return data, events
        # Only the step the cycle is at can still have a run going: a cycle moves on when that run has succeeded.
        try:
            await self._find_lost_run(cycle.stage, data)
        except Exception:
            # The cycle stops all the same. It keeps the key, so the status does not call it quiet.
            logger.exception("Looking for a run of cycle %s failed", cycle.cycle_id)
        return data, [*events, *await self._ask_to_stop(cycle.stage, data, pressed_at=pressed_at)]
