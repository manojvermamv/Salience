"""The step that posts what is finished, and what becomes of the posts that it planned."""

import copy
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Literal

from salience.base import going_out, post_words, videos
from salience.base.contracts import TERMINAL_STATES, Actor, Approval, ApproverKind, Cycle, CycleState, Goal
from salience.base.cycle_words import REPLIES_NOT_DROPPED, replies_being_sent, without_ids
from salience.base.holds import Hold
from salience.base.payloads import CycleData, PostSubject
from salience.base.posting import CannotPost, NotAsAllowed, PostingPort, Problems
from salience.base.said import StillSaid
from salience.base.steps.core import Step, logger, require_owner
from salience.base.steps.making import NOWHERE_TO_POST, Making, no_studio
from salience.base.store import NewEvent
from salience.posting.ledger import Row
from salience.shared.record import Note
from salience.shared.types import Detail
from salience.told import Conflict, Refused, kind_and_place

_NOWHERE = NOWHERE_TO_POST.hold()
NOT_ALLOWED_YET = "This goal's posts still need a yes for the way it is set now, so nothing more is sent until then."
NOT_AS_ALLOWED = "What would be posted has changed since the yes, so it is asked about again."
KEEPS_CHANGING = (
    "What would be posted came out different each time it was looked at, so nothing more was sent. "
    "Let it go on to try again."
)
_ASKS_ANEW = 3  # in a row, before a cycle whose posts never come out as they were shown is held
# What a cycle remembers only from the yes, or from being resumed, until its posts are planned.
_ONLY_UNTIL_PLANNED: tuple[Literal["post_from", "posts_again", "asked_anew"], ...] = (
    "post_from",
    "posts_again",
    "asked_anew",
)
# What it remembers of its posts while it is held for them.
_HELD_KEYS: tuple[Literal["held_reason", "posts_hold", "post_ids", "asked_anew"], ...] = (
    "held_reason",
    "posts_hold",
    "post_ids",
    "asked_anew",
)


def as_read(subject: PostSubject) -> set[tuple[str, str, str | None, str]]:
    """Where the posts of a request go, as whom and with which words. The words can differ for the same video: a place
    may take less text than before, and then fewer sources fit."""
    return {(post["place_id"], post["account"], post["title"], post["text"]) for post in subject["posts"]}


def ready_package(data: CycleData) -> str:
    """The package the creative step made. A cycle reaches the publish gate only with one."""
    package = data.get("ready_package_id")
    if not package:
        raise RuntimeError("this cycle reached publishing without a ready package")
    return package


def resumed_by(cycle: Cycle, actor: Actor) -> NewEvent:
    says = f"{actor.called} let it go on."
    told = Note("resume", actor.label, says, {"cycle_id": cycle.cycle_id, "stage": cycle.stage})
    return NewEvent("resumed", says, {"stage": cycle.stage}, recorded=(told,))


class Posts(Making):
    async def replies_left(self, cycle: Cycle) -> str:
        """Drop the replies under a cycle's posts that were not sent, and tell what may still go out. Never raises: a stop
        must always stop the cycle."""
        if self._posting is None:
            return ""
        try:
            workspace_id = (await self._store.get_goal(cycle.goal_id)).spec.workspace_id
            being_sent = await self._posting.drop_replies(workspace_id, cycle.goal_id, cycle.cycle_id)
        except Exception as error:
            logger.error("Dropping the replies of cycle %s failed: %s", cycle.cycle_id, kind_and_place(error))
            return REPLIES_NOT_DROPPED
        return replies_being_sent(being_sent)

    async def _post(self, cycle: Cycle, goal: Goal, data: CycleData) -> Step | None:
        """Plan the posts that the yes was for, and wait until each has its final state, however long that takes.

        The cycle was saved at this step before anything is planned, because posts are only sent from here. So a stop
        between the two finds nothing to send, and a step that is repeated plans the same posts again.
        """
        if self._posting is None:
            return self._held(cycle, data, _NOWHERE)
        allowed = await self._allowed_posts(goal, data)
        gone = await self._not_said_any_more(goal, data)
        if "post_ids" not in data:
            if gone is not None:
                return self._hold_for_posts(cycle, data, gone)
            if allowed is None:
                return self._ask_anew(cycle, data, NOT_ALLOWED_YET)
            return await self._plan_posts(cycle, goal, data, allowed, self._posting)
        posts = await self._posting.standing(goal, cycle.cycle_id)
        if gone is not None and posts.some_planned:
            return self._hold_for_posts(cycle, data, gone)
        why_ask = await self._why_not_allowed(goal, data, posts)
        if why_ask is not None:
            # The mode has become stricter since the yes, or a post that may have been there turned out not to be. The
            # ledger would refuse it in every round. What was sent by then is waited for all the same.
            return self._ask_anew(cycle, data, why_ask)
        return self._after_posts(cycle, data, posts)

    async def _not_said_any_more(self, goal: Goal, data: CycleData) -> str | None:
        """Why the finished video may not go out as it is, since a claim that it says was turned down or contradicted; and
        what its owner can do. None when it may. It is kept with the video as well, where `confirm-words` finds it."""
        production_id = data.get("production_id")
        if self._videos is None or production_id is None:
            return None
        doubts = await StillSaid(self._videos, self._evidence, self._store).doubts(goal.spec, production_id)
        if not doubts:
            return None
        says = " ".join(dict.fromkeys(one.says for one in doubts))
        if (await self._videos.get(production_id)).doing != says:
            await self._videos.progress(production_id, says)
        return says

    async def _allowed_posts(self, goal: Goal, data: CycleData) -> PostSubject | None:
        """What the yes was for, as long as it is one that the goal's mode asks for now."""
        request = await self._yes(data)
        return going_out.allowed(goal.spec, request, await self._ahead(goal, request))

    async def _why_not_allowed(self, goal: Goal, data: CycleData, posts: post_words.CyclePosts) -> str | None:
        """Why it has to be asked anew: a post is still to be sent that the ledger will not let out. It is asked by the
        ledger's own rule, so that none waits without anybody being asked. None when there is none."""
        request = await self._yes(data)
        ahead = await self._ahead(goal, request)
        planned = [row for row in posts.rows if row.state == "planned"]
        refused = [row for row in planned if not going_out.allows(goal.spec, request, row, ahead)]
        if not refused:
            return None
        if going_out.allowed(goal.spec, request, ahead) is None:
            return NOT_ALLOWED_YET
        return post_words.not_there(posts, refused)

    async def _yes(self, data: CycleData) -> Approval | None:
        approval_id = data.get("publish_approval_id")
        return await self._store.get_approval(approval_id) if approval_id else None

    async def _plan_posts(
        self, cycle: Cycle, goal: Goal, data: CycleData, subject: PostSubject, posting: PostingPort
    ) -> Step:
        again = data.get("posts_again", False)
        video, _ = await self._planned(data)
        if again and (video is not None or "words" in data):
            # The owner has changed something outside, such as the connection to a place. So all of it is looked at anew.
            ready = await posting.prepare(goal, replace(cycle, data=data), video)
            if isinstance(ready, Problems):
                if not ready.passing:  # What passes by itself is waited for by whoever sends.
                    where = post_words.and_what_goes_on(await posting.standing(goal, cycle.cycle_id))
                    return self._hold_for_posts(cycle, data, f"{ready} {where} {post_words.TRY_AGAIN}")
            elif not as_read(ready) <= as_read(subject):  # `plan` looks at the rest, and what is there is not asked about
                return self._ask_anew(cycle, data, NOT_AS_ALLOWED)
        try:
            data["post_ids"] = await posting.plan(goal, replace(cycle, data=data), subject, again=again)
        except NotAsAllowed:
            return self._ask_anew(cycle, data, NOT_AS_ALLOWED)
        except CannotPost as cannot:
            where = post_words.and_what_goes_on(await posting.standing(goal, cycle.cycle_id))
            return self._hold_for_posts(cycle, data, f"{cannot} {where} {post_words.TRY_AGAIN}")
        posts = await posting.standing(goal, cycle.cycle_id)
        asked = data.get("asked_anew")
        for key in _ONLY_UNTIL_PLANNED:
            data.pop(key, None)
        if asked is not None and await self._why_not_allowed(goal, data, posts) is not None:
            data["asked_anew"] = asked  # Planning did not settle it, so this still counts towards the limit.
        summary = without_ids(post_words.planned(posts))
        step = self._to(cycle, data, kind="posts_planned", summary=summary, detail=post_words.told_of(posts))
        not_counted = await posting.why_not_counted(cycle.cycle_id, video) if video is not None else None
        if not_counted is not None:
            step[1].insert(0, NewEvent("choice_not_made", not_counted))
        return step

    def _after_posts(self, cycle: Cycle, data: CycleData, posts: post_words.CyclePosts) -> Step | None:
        """Where the cycle stands because of its posts. None while they go on and the cycle knows it."""
        verdict = post_words.verdict(posts)
        if verdict.now == "held":
            if cycle.state == "held" and data.get("posts_hold") == verdict.sentence:
                return None
            return self._hold_for_posts(
                cycle, data, verdict.sentence, post_words.told_of(posts), notify=not verdict.is_told
            )
        if verdict.now == "wait" and cycle.state == "running":
            return None
        data.pop("posts_hold", None)
        data.pop("held_reason", None)
        if verdict.now == "wait":
            return self._to(
                cycle, data, state="running", kind="posts_go_on", summary=without_ids(verdict.sentence)
            )
        return self._to(
            cycle,
            data,
            state="completed",
            kind="completed",
            summary=without_ids(verdict.sentence),
            notify=True,
            detail=post_words.told_of(posts),
        )

    def _hold_for_posts(
        self, cycle: Cycle, data: CycleData, sentence: str, detail: Detail | None = None, *, notify: bool = True
    ) -> Step:
        """Held until the posts are settled. Then it goes on by itself (see `posts_moved`)."""
        data["posts_hold"] = sentence
        return self._held(cycle, data, Hold("needs_owner", sentence), detail, notify=notify)

    def _ask_anew(self, cycle: Cycle, data: CycleData, summary: str) -> Step:
        """Back to the publish gate. Posts that were planned are not sent from there, and follow the new yes. It is asked
        about refused ones as well, so the new yes has them sent once more."""
        asked = data.get("asked_anew", 0) + 1
        data.pop("publish_approval_id", None)
        data.pop("post_ids", None)
        data.pop("post_from", None)
        gate = replace(cycle, stage="publish_gate", pending_approval_id=None)
        if asked > _ASKS_ANEW:
            return self._held(gate, data, Hold("needs_owner", KEEPS_CHANGING))
        data["asked_anew"], data["posts_again"] = asked, True
        return self._to(gate, data, state="running", kind="asked_anew", summary=summary)

    async def _posts_request(
        self, cycle: Cycle, goal: Goal, data: CycleData, approver: ApproverKind
    ) -> tuple[PostSubject, str, ApproverKind] | Hold:
        """What is asked before a video or words are posted, and of whom; or why nothing can be asked now."""
        if self._posting is None:
            return _NOWHERE
        video, plan = await self._planned(data)
        if video is None and ("words" not in data or "production_id" in data):
            return no_studio(goal.spec)
        ready = await self._posting.prepare(goal, replace(cycle, data=data), video)
        if isinstance(ready, Problems):
            where = post_words.and_where_it_is(await self._posting.standing(goal, cycle.cycle_id))
            return ready.hold(where)
        if video is not None and video.text is not None:
            ready["notes"] += videos.notes_of(plan) if plan is not None else []
        elif video is not None:
            made = await self._control.get_creative(data["creative_job_id"])
            ready["notes"] = videos.notes_of(made.output) if made is not None else []
        summary = post_words.asks(ready)
        if going_out.outside(ready):
            summary = f"{summary} {going_out.ONLY_A_PERSON}"
        return ready, summary, going_out.who_is_asked(approver, ready)

    async def _resume_posts(self, cycle: Cycle, actor: Actor) -> Cycle:
        """The owner has mended what stood in the way: refused posts are sent once more, and a time of day counts from
        now. Called with the cycle's lock."""
        goal, data = await self._store.get_goal(cycle.goal_id), copy.deepcopy(cycle.data)
        if self._posting is not None:
            unknown = [
                row for row in (await self._posting.standing(goal, cycle.cycle_id)).rows if row.state == "unknown"
            ]
            if unknown:
                raise Refused(f"Say first whether the {unknown[0].post.called} is there. {unknown[0].reason or ''}".strip())
        for key in _HELD_KEYS:
            data.pop(key, None)
        data["posts_again"], data["post_from"] = True, self._clock().isoformat()
        event = resumed_by(cycle, actor)
        return await self._store.save_cycle(replace(cycle, state="running", data=data), [event])

    async def _look_after_held_posts(self) -> int:
        """Go on with cycles whose posts were settled while they were held, by an answer or because a place could tell
        after all."""
        if self._posting is None:
            return 0
        try:
            held = await self._posting.held_cycles()
        except Exception:
            logger.exception("Listing the cycles that are held for their posts failed")
            return 0
        moved = 0
        for cycle_id in held:
            try:
                before = await self._store.get_cycle(cycle_id)
                moved += (await self.posts_moved(cycle_id)).revision != before.revision
            except Exception:
                logger.exception("Looking after the posts of cycle %s failed", cycle_id)
        return moved

    async def posts_moved(self, cycle_id: str) -> Cycle:
        """Look again at a cycle that is held at the step that posts. Any other cycle is left alone.

        Its other posts still go out at their times, so what the goal's mode allows now counts here too.
        """
        async with self._lock(cycle_id):
            cycle = await self._store.get_cycle(cycle_id)
            data = copy.deepcopy(cycle.data)
            if self._posting is None or (cycle.state, cycle.stage) != ("held", "publication"):
                return cycle
            goal = await self._store.get_goal(cycle.goal_id)
            if goal.stopped or not goal.spec.places:
                return cycle
            # The ledger's rows say what still goes out. What the cycle remembers of them can be missing, as after a
            # resume that was held once more.
            posts = await self._posting.standing(goal, cycle_id)
            step: Step | None = None
            if posts.some_planned and self._beyond_mode(cycle, goal, data):
                step = self._mode_gone(cycle, data, await self._left_by(cycle))
            elif posts.some_planned and (gone := await self._not_said_any_more(goal, data)) is not None:
                if data.get("posts_hold") != gone:
                    step = self._hold_for_posts(cycle, data, gone)
            elif (why_ask := await self._why_not_allowed(goal, data, posts)) is not None:
                step = self._ask_anew(cycle, data, why_ask)
            elif "posts_hold" in data and "post_ids" in data:  # otherwise it was parked for another reason, and the owner resumes it
                step = self._after_posts(cycle, data, posts)
            if step is None:
                return cycle
            try:
                return await self._store.save_cycle(*step)
            except Conflict:
                return await self._store.get_cycle(cycle_id)

    async def send_again(
        self, row: Row, actor: Actor, send: Callable[[], Awaitable[None]], *, is_answer: bool = False
    ) -> None:
        """Carry out an owner's command that has a post sent anew, with its cycle open for it.

        First it is asked whether the yes still covers this post. If not, the cycle goes back to ask before the post is
        touched. A post is only sent while its cycle is at work, so one that had ended by itself is opened. Raises
        Conflict when the cycle was ended otherwise. `is_answer`: the owner says that an unknown post is not there. That
        is written down in any case, and nothing is sent when the cycle is over.
        """
        require_owner(actor)
        async with self._lock(row.cycle_id):
            cycle = await self._store.get_cycle(row.cycle_id)
            goal = await self._store.get_goal(cycle.goal_id)
            is_over = cycle.state in TERMINAL_STATES and cycle.state != "completed"
            if is_answer and (goal.stopped or is_over or cycle.stage != "publication"):
                return await send()
            if goal.stopped:
                raise Conflict("This goal is stopped, so nothing of it is sent. Start it again first.")
            if is_over or cycle.stage != "publication":
                raise Conflict("This is not at the step that posts any more, so nothing of it is sent.")
            data = copy.deepcopy(cycle.data)
            again = NewEvent(
                "posts_go_on", f"{actor.called} had a post sent once more.", {"stage": cycle.stage, "by": actor.label}
            )
            request = await self._yes(data)
            if not going_out.allows(goal.spec, request, row, await self._ahead(goal, request)):
                if self._beyond_mode(cycle, goal, data):
                    if not is_answer:
                        raise Conflict("This goal's mode does not post any more, so nothing of it is sent.")
                    step = self._mode_gone(cycle, data, await self._left_by(cycle))
                else:
                    why_ask = NOT_ALLOWED_YET
                    if self._posting is not None and await self._allowed_posts(goal, data) is not None:
                        why_ask = post_words.not_there(await self._posting.standing(goal, cycle.cycle_id), [row])
                    step = self._ask_anew(cycle, data, why_ask)
                await self._store.save_cycle(step[0], [again, *step[1]])
            else:
                # One that had ended by itself is opened, since a post is only sent while its cycle is at work.
                state: CycleState = "running" if cycle.state == "completed" else cycle.state
                await self._store.save_cycle(replace(cycle, state=state), [again])
            await send()

    async def _and_what_stays(self, cycle: Cycle, step: Step) -> Step:
        """The end of a cycle, with where its video stays."""
        left = await self._left_by(cycle)
        return step[0], [*step[1], *([NewEvent("posts_stay", without_ids(left))] if left else [])]

    async def _left_by(self, cycle: Cycle) -> str:
        """What a cycle that ends now leaves at the places. Never raises: a stop must always stop the cycle."""
        if self._posting is None or cycle.stage not in ("publish_gate", "publication"):
            return ""
        try:
            return await self._posting.left_by(await self._store.get_goal(cycle.goal_id), cycle.cycle_id)
        except Exception:
            logger.exception("Reading the posts of cycle %s failed", cycle.cycle_id)
            return ""

    async def _publication(self, cycle: Cycle, goal: Goal, data: CycleData) -> Step | None:
        if goal.spec.places:
            return await self._post(cycle, goal, data)
        if data.get("video_sha256"):
            return self._to(
                cycle, data, state="completed", kind="completed", summary=videos.POSTING_NOT_CONNECTED, notify=True
            )
        spec = goal.spec
        target = spec.publish
        if target is None:
            return self._held(cycle, data, Hold("needs_owner", "No publishing account is set on this goal."))
        run, started = await self._job(
            cycle,
            data,
            lambda key: self._control.start_publication(
                workspace_id=spec.workspace_id,
                content_program_id=spec.content_program_id,
                ready_package_id=ready_package(data),
                publisher_account_id=target.publisher_account_id,
                publication_approval_request_id=data["publish_approval_id"],
                budget_id=target.budget_id,
                idempotency_key=key,
                platform=target.platform,
                destination=target.destination,
                locale=target.locale,
                territory=target.territory,
                visibility=target.visibility,
                capability_profile_version=target.capability_profile_version,
            ),
            self._control.get_publication,
        )
        if run is None or run.state != "succeeded":
            return await self._pending_or_failed(cycle, data, run, started)
        return self._to(cycle, data, state="completed", kind="completed", summary="Published.", notify=True)
