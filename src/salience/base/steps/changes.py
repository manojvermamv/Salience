"""Changes of a video that a person asks for, from its plan until it is posted."""

import copy
from collections.abc import Sequence
from dataclasses import replace
from typing import cast

from salience.base import policy, videos
from salience.base.contracts import (
    STAGES,
    TERMINAL_STATES,
    Actor,
    Cycle,
    CycleState,
    Goal,
    GoalSpec,
    Stage,
    called,
    is_agent,
)
from salience.base.control import FINISHED, ControlCreativeRun
from salience.base.cycle_words import without_ids
from salience.base.payloads import CycleData
from salience.base.said import a_person_decides
from salience.base.steps.core import Step, require_owner
from salience.base.steps.gates import WAS_CHANGED, Gates
from salience.base.steps.making import ENDED_BY_ITSELF
from salience.base.steps.runs import IN_FLIGHT, has_a_run
from salience.base.store import NewEvent
from salience.shared.types import Detail
from salience.studio.accepting import is_as_it_was, why_not_acceptable
from salience.studio.production import (
    AcceptVideo,
    Change,
    ChangeRefused,
    ConfirmWords,
    Production,
    SettleUnknown,
    apply,
)
from salience.studio.store import CHANGED_MEANWHILE
from salience.told import Conflict, NotFound

SAVES = 3  # how often a cycle is sent back when others save it at the same moment
IS_BEING_POSTED = (
    "This video is on its way to one more place, so it cannot be changed. Stop that first, and post it again when it is "
    "changed."
)
IS_POSTED = (
    "This video is posted, or may be, so it cannot be changed. Take it down first, or start a new one instead."
)


def order_stands(run: ControlCreativeRun | None, data: CycleData) -> bool:
    """Whether a held cycle's order of a video's run still stands: nobody asked the run to stop, and it has not ended.
    One that is not found may not be booked yet."""
    if "production_id" not in data or "halt_requested_at" in data:
        return False
    return "run_key" in data if run is None else run.state in IN_FLIGHT


class _MovedOn(Exception):
    """Another process saved the cycle meanwhile."""


class Changes(Gates):
    async def _drop_change(self, data: CycleData, reason: str) -> list[NewEvent]:
        """Give up a change that was let in and not finished, since its cycle stops."""
        pending = data.pop("change", None)
        if pending is None:
            return []
        if pending["approval_id"]:
            await self._approvals.cancel(pending["approval_id"], reason)
        by = pending["changed_by"]
        whose = f"The last change, by an{called(by)[2:]}," if is_agent(by) else "The owner's last change"
        return [NewEvent("change_dropped", f"{whose} was not carried out.", {"by": by})]

    async def change_video(
        self, production_id: str, actor: Actor, *, expected_revision: int, changes: Sequence[Change]
    ) -> Production:
        """Change a video and send its cycle back to plan it anew. Nothing that was made is lost.

        The change is tried first without writing anything. Then the cycle notes what is to be done, whatever state it
        had ended in. From there on every step can be repeated, so when the program ends in between, the next tick
        finishes it, and whoever sends the same change again hears that it is done. An answer to the open request that
        came first wins: after a no nothing is changed.

        Raises Conflict when the video cannot be changed now, saying why.
        """
        require_owner(actor)
        if self._videos is None:
            raise NotFound(production_id)
        cycle_id = (await self._videos.get(production_id)).cycle_id
        if cycle_id is None:
            raise Conflict("This video belongs to no goal, so nothing would make it again.")
        async with self._lock(cycle_id):
            for _ in range(SAVES):
                try:
                    return await self._change_now(cycle_id, production_id, actor, expected_revision, changes)
                except _MovedOn:
                    continue  # another process saved the cycle: look at it again from the start
        raise Conflict("This video is moving on just now. Try again in a moment.")

    async def _change_now(
        self, cycle_id: str, production_id: str, actor: Actor, expected_revision: int, changes: Sequence[Change]
    ) -> Production:
        assert self._videos is not None
        cycle = await self._store.get_cycle(cycle_id)
        goal = await self._store.get_goal(cycle.goal_id)
        wanted = videos.to_be_changed(
            expected_revision, changes, actor.label, approval_id=cycle.pending_approval_id, state_before=cycle.state
        )
        pending = cycle.data.get("change")
        if pending is None or not videos.is_the_same(pending, wanted):
            video = await self._videos.get(production_id)
            if videos.is_made(wanted, await self._videos.changes(production_id)):
                return video
            # What a lost request cost says nothing about the video. It has to be told also when the cycle is over, or
            # its price would be held for ever.
            is_only_told = cycle.state in TERMINAL_STATES and all(isinstance(one, SettleUnknown) for one in changes)
            why_not = None if is_only_told else await self._why_not_change(cycle, production_id)
            if why_not is not None:
                raise Conflict(videos.about(goal.spec, why_not))
            if is_only_told:
                return await self._videos.change(
                    production_id, expected_revision=expected_revision, changes=changes, changed_by=actor.label
                )
            if video.revision != expected_revision:
                raise Conflict(CHANGED_MEANWHILE)
            if any(isinstance(one, ConfirmWords) for one in changes) and not a_person_decides(goal.spec):
                raise Conflict(videos.about(goal.spec, videos.NOBODY_ANSWERS))
            await self._look_at_accepting(goal.spec, video, changes)
            await self._try_change(video, changes)
            data = copy.deepcopy(cycle.data)
            await self._find_lost_run(cycle.stage, data)
            wanted["stage_before"] = cycle.stage
            data["change"] = wanted
            # Posts are sent only from the last step. So from the moment the change is noted none is, and
            # `_finish_change` sees every one that was begun before.
            stage: Stage = "publish_gate" if cycle.stage == "publication" else cycle.stage
            noted = replace(cycle, state="running", stage=stage, pending_approval_id=None, data=data)
            cycle = await self._save_change(noted, [])
        step, video, refused = await self._finish_change(cycle, goal, copy.deepcopy(cycle.data))
        await self._save_change(*step)
        if refused is not None:
            raise refused
        return video

    async def _save_change(self, cycle: Cycle, events: list[NewEvent]) -> Cycle:
        try:
            return await self._store.save_cycle(cycle, events)
        except Conflict:
            raise _MovedOn from None

    async def _look_at_accepting(self, spec: GoalSpec, video: Production, changes: Sequence[Change]) -> None:
        """Raise Conflict when a person wants to take a finished video as it is, and cannot."""
        assert self._videos is not None
        accept = next((one for one in changes if isinstance(one, AcceptVideo)), None)
        if accept is None:
            return
        if not a_person_decides(spec):
            raise Conflict(videos.NOBODY_ACCEPTS)
        if len(changes) > 1:
            raise Conflict(videos.ACCEPTED_ALONE)
        renders = await self._videos.renders(video.production_id)
        there = await self._videos.changes(video.production_id)
        newest = renders[-1] if renders else None
        if newest is None or newest.file_sha256 != accept.file_sha256 or not is_as_it_was(newest.revision, there):
            raise Conflict(videos.NOT_THE_NEWEST)
        why_not = why_not_acceptable(video, newest.checks)
        if why_not is not None:
            raise Conflict(why_not)

    async def _try_change(self, video: Production, changes: Sequence[Change]) -> None:
        """Raise ChangeRefused when these changes make no sense for the video. Writes nothing."""
        assert self._videos is not None
        takes = await self._videos.takes(video.production_id)
        if not changes:
            raise ChangeRefused("There is nothing to change.")
        for change in changes:
            video = apply(video, change, takes)

    async def _finish_change(
        self, cycle: Cycle, goal: Goal, data: CycleData
    ) -> tuple[Step, Production, Exception | None]:
        """Carry out the change that the cycle has noted: the step to save, the video, and why it was refused after all.

        The open request is withdrawn first. From then on nobody can answer it, so an answer that is there now came
        before the change.
        """
        if self._videos is None:
            raise RuntimeError("a video cannot be changed without a studio")
        pending = data["change"]
        production_id = data["production_id"]
        if pending["approval_id"]:
            answered = await self._approvals.cancel(pending["approval_id"], videos.about(goal.spec, WAS_CHANGED))
            if answered.status == "rejected":
                del data["change"]
                waiting = replace(cycle, state="waiting", pending_approval_id=answered.approval_id)
                turned_down = await self._on_decision(waiting, goal, data, answered)
                assert turned_down is not None
                video = await self._videos.get(production_id)
                return turned_down, video, Conflict(videos.about(goal.spec, videos.TURNED_DOWN))
        if videos.is_made(pending, await self._videos.changes(production_id)):
            video = await self._videos.get(production_id)
        else:
            if self._posting is not None and (await self._posting.standing(goal, cycle.cycle_id)).there:
                posted = Conflict(videos.about(goal.spec, IS_POSTED))
                return self._take_back(cycle, data, posted), await self._videos.get(production_id), posted
            try:
                video = await self._videos.change(
                    production_id,
                    expected_revision=pending["expected_revision"],
                    changes=videos.changes_in(pending),
                    changed_by=pending["changed_by"],
                )
            except (Conflict, ChangeRefused) as error:
                return self._take_back(cycle, data, error), await self._videos.get(production_id), error
        told: Detail = {
            "revision": pending["expected_revision"] + len(pending["changes"]),
            "changes": [change["kind"] for change in pending["changes"]],
        }
        del data["change"]
        if pending["approval_id"]:
            data.setdefault("used_approval_ids", []).append(pending["approval_id"])
        by = pending["changed_by"]
        return self._plan_again(cycle, goal, data, videos.changed_by(by, goal.spec), **told, by=by), video, None

    def _take_back(self, cycle: Cycle, data: CycleData, error: Exception) -> Step:
        """The cycle as it was before a change that another process made impossible. Its request was withdrawn, so a
        gate asks again."""
        change = data.pop("change")
        before = cast(CycleState, change["state_before"])
        return self._to(
            replace(cycle, stage=cast(Stage, change.get("stage_before", cycle.stage)), hold_cause="needs_owner"),
            data,
            state="running" if before == "waiting" else before,
            kind="change_refused",
            summary=without_ids(f"The change was not made: {error}"),
        )

    async def _why_not_change(self, cycle: Cycle, production_id: str) -> str | None:
        """Why this cycle's video cannot be changed now, or None."""
        if cycle.pending_approval_id:
            request = await self._store.get_approval(cycle.pending_approval_id)
            if request.status == "rejected":
                return videos.TURNED_DOWN
        goal = await self._store.get_goal(cycle.goal_id)
        if goal.stopped:
            return "This video's goal is stopped. Start it again before you change the video."
        if STAGES.index(policy.last_stage(goal.spec.mode)) < STAGES.index("creative"):
            return "This goal's mode no longer includes making a video. Change the mode before you change the video."
        if cycle.data.get("production_id") != production_id:
            return "This video is not the one that is worked on."
        if cycle.data.get("publication_job_id"):
            return "This video was published already, so it cannot be changed. Start a new one instead."
        for other in await self._store.cycles_with_video(production_id):
            if other.cycle_id == cycle.cycle_id:
                continue
            if other.state not in TERMINAL_STATES:
                return IS_BEING_POSTED
            # What goes out there is the file as it is now, and what it says is looked up in the video.
            if self._posting is not None and (
                await self._posting.standing(await self._store.get_goal(other.goal_id), cycle_id=other.cycle_id)
            ).there:
                return IS_POSTED
        if self._posting is not None and goal.spec.places:
            posts = await self._posting.standing(goal, cycle_id=cycle.cycle_id)
            if posts.there:
                return IS_POSTED
            if cycle.stage == "publication" and cycle.state == "running":
                return "This video is about to be posted. Cancel its posts before you change it."
        if cycle.state == "running":
            doing = "planned" if cycle.stage in ("brief", "create_gate") else "made"
            return f"The video is being {doing} now. Change it when that has ended."
        if cycle.state in TERMINAL_STATES and cycle.state not in ENDED_BY_ITSELF:
            ended = {"stopped": "was stopped", "rejected": "was turned down"}.get(cycle.state, "has failed")
            return f"This {ended}, so its video cannot be changed any more. Start a new one instead."
        data = copy.deepcopy(cycle.data)
        await self._find_lost_run(cycle.stage, data)
        earlier = await self._ended_run(cycle.stage, data)
        if earlier is not None and earlier.state == "queued" and has_a_run(cycle.stage):
            # It never began, or waits for a worker. Giving it up first means that it cannot begin beside the next one.
            await self._cancel_run(cycle.stage, earlier.job_id)
            earlier = await self._earlier_run(cycle.stage, earlier.job_id)
        if earlier is not None and order_stands(earlier, data):
            return "This video has a run that still goes on. Let it go on to go on with it, and change it then."
        if earlier is not None and earlier.state not in FINISHED:
            return "The earlier run of this step has not stopped yet. Change the video when it has."
        return None
