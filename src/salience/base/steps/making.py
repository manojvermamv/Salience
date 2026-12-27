"""The steps that make something: research, the brief, and a video or a text."""

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any, get_args

from salience.base import choices, policy, spending, texts, videos
from salience.base.channel import NoOtherTopic, cycle_plan, plan_sentence
from salience.base.contracts import Cycle, Goal, GoalSpec
from salience.base.control import VideoOrder
from salience.base.cycle_words import refusal_sentence
from salience.base.holds import Hold, cause_of
from salience.base.payloads import CreateSubject, CycleData
from salience.base.posting_port import Problems
from salience.base.research_words import no_source_refusal_sentence, reading_events, research_finished_sentence
from salience.base.said import a_person_decides
from salience.base.steps.core import JOB_KEYS, Step
from salience.base.steps.paying import Paying, create_subject
from salience.base.steps.runs import HALT_KEYS, PART_OF, RECORD_NOT_FOUND_REASON, StartFailed
from salience.base.store import NewEvent
from salience.intelligence.run_output import research_reading, research_relevance
from salience.shared.types import Detail
from salience.shared.wording import listed
from salience.studio.production import SHORTEST_POST, Opening, Production, TextSettings
from salience.studio.store import StudioStore

NO_ALLOWANCE_REASON = "this has no spending allowance"
BRIEF_WRITTEN_SENTENCE = "The brief is written from the checked claims."
OWN_STORY = "This is a story of your own, so nothing is researched for it."
STORY_READ_SENTENCE = "Your script was read."
NO_BRIEF = "own-story"  # in the place of a brief, which a story has not
NO_VERIFIED_CLAIMS_SENTENCE = "The brief has no verified claims, so nothing can be written."
ZERO_SPEND_SENTENCE = (
    "The script passed its checks. Nothing was produced because this goal's spending limit is zero."
)
# The creative workflow refuses to make a video for a video intent, after writing its production plan.
VIDEO_INTENT_PRODUCTION_UNAVAILABLE = "video_intent_production_unavailable"
VIDEO_PLAN_READY_SENTENCE = (
    "The production plan is ready; this stack cannot yet check rendered shots against the video's intent, "
    "so it made no video."
)
NO_PLACES = (
    "No place to post is set up on this installation. Set POSTING_PLACES and start it again."
)
TEXT_WAS_WRITTEN = "This goal posts nothing."
NOTHING_NEW = "Everything that research found was told by this goal before, so there is nothing new to {}."
NO_OTHER_TOPIC = "There is no other topic to look into now, so nothing is made this time."
NOT_DRAWN = "The slides were not drawn, as by a worker of an older version. Start the worker again, then change a line or end it."
_CYCLES_LOOKED_AT = 60  # the newest of a goal, for what they told
NO_PLACE_ON_THE_GOAL = "No place to post is set on this goal."
ONLY_A_VIDEO = "Only a video can be posted to this goal's places, and this installation has no tools to make one."
NO_STUDIO = Hold("needs_setup", videos.NO_TOOLS_ANY_MORE, part="studio")
NOWHERE_TO_POST = Problems((NO_PLACES,), part="places")
# What a person may still change a video after: its cycle ended by itself, and not because somebody stopped it.
ENDED_BY_ITSELF = ("completed", "ended_at_ceiling")


def _ordered_sentence(spec: GoalSpec) -> str:
    return BRIEF_WRITTEN_SENTENCE if spec.story is None else STORY_READ_SENTENCE


def no_studio(spec: GoalSpec) -> Hold:
    return replace(NO_STUDIO, sentence=videos.about(spec, NO_STUDIO.sentence))


class Making(Paying):
    async def _choose(self, cycle: Cycle, goal: Goal, data: CycleData) -> Step:
        """What a channel's cycle makes. Its research begins with the next step, once this is saved."""
        if self._channel is None:
            return self._held(cycle, data, Hold("needs_owner", "This installation cannot choose what a channel makes."))
        try:
            kept = await self._channel.plan(goal, cycle.cycle_id, tried=data.get("topics_tried", []))
        except NoOtherTopic:
            return self._to(cycle, data, state="ended_empty", kind="ended_empty", summary=NO_OTHER_TOPIC, notify=True)
        data["plan"] = cycle_plan(kept)
        return self._to(cycle, data, kind="planned", summary=plan_sentence(kept))

    async def _research(self, cycle: Cycle, goal: Goal, data: CycleData) -> Step | None:
        spec = goal.spec
        if spec.story is not None:
            return self._to(cycle, data, stage="brief", kind="stage_finished", summary=OWN_STORY)
        run, started = await self._job(
            cycle,
            data,
            lambda key: self._control.start_intelligence(
                workspace_id=spec.workspace_id,
                content_program_id=spec.content_program_id,
                niche=spec.niche,
                dry_run=True,
                idempotency_key=key,
                video_intent=spec.video_intent.model_dump(mode="json") if spec.video_intent else None,
            ),
            self._control.get_intelligence,
        )
        relevance = research_relevance(run.output) if run is not None else None
        # The whole record goes in the detail. What was left out is outside text, so no sentence quotes it.
        checked: Detail = relevance.model_dump(mode="json") if relevance is not None else {}
        if run is not None and run.state == "denied":
            sentence = no_source_refusal_sentence(run.output, relevance)
            if sentence is not None:
                # Say what the refusal means, and keep the code in the detail.
                reason = run.output.get("denial_reason")
                explains = relevance is not None and relevance.outcome != "kept"
                code = relevance.outcome if relevance is not None and explains else str(reason)
                hold = Hold(cause_of("research", code), sentence, part=PART_OF.get(code))
                return self._held(cycle, data, hold, {"reason": reason, **checked})
        if run is None or run.state != "succeeded":
            return await self._pending_or_failed(cycle, data, run, started, checked)
        if self._channel is not None and spec.channel is not None:
            await self._channel.look_at_news(goal, cycle, run.output)
        opportunities = run.output.get("opportunity_ids") or []
        if not opportunities:
            nothing = Hold(cause_of("research", "no_opportunities"), "Research found nothing worth making.")
            return self._held(cycle, data, nothing, checked)
        data["opportunity_id"] = opportunities[0]
        data["first_brief_id"] = run.output.get("content_brief_id")
        read = reading_events(research_reading(run.output))
        if policy.last_stage(spec.mode) == "research":
            ended, events = self._to(
                cycle,
                data,
                state="ended_at_ceiling",
                kind="ended_at_ceiling",
                summary="Research finished, and this goal's mode stops after research.",
                notify=True,
                detail=checked,
            )
            return ended, [*read, *events]
        finished, events = self._to(
            cycle,
            data,
            stage="evidence_gate",
            kind="stage_finished",
            summary=research_finished_sentence(relevance),
            detail=checked,
        )
        return finished, [*events, *read]

    async def _brief(self, cycle: Cycle, goal: Goal, data: CycleData) -> Step | None:
        """Write the brief from the research run's own claims as they were checked; nothing is researched again.

        That is done in place, so there is no run to wait for or cancel, and doing it again (after a lost save or a
        resume) gives the same brief. On a stack with tools for it, a goal with a video intent then has its video
        planned from that brief, which is a run.
        """
        if self._videos is None and ("production_id" in data or goal.spec.text is not None):
            return self._held(cycle, data, no_studio(goal.spec))
        if "video_revision" in data:
            return await self._plan_video(cycle, goal, data)
        if goal.spec.story is not None:
            if self._videos is None:
                return self._held(cycle, data, no_studio(goal.spec))
            data["brief_id"] = NO_BRIEF
            return await self._order_video(cycle, goal, data, self._videos, ())
        try:
            brief = await self._control.issue_checked_brief(research_job_id=data["research_job_id"])
        except KeyError:
            # Only a missing record (such as an unknown research run) is a KeyError; an incomplete or unreadable
            # one is a CheckedBriefUnavailable with its own reason. Its message is the missing key, usually an id,
            # and summaries never carry ids.
            return self._brief_refused(cycle, data, RECORD_NOT_FOUND_REASON)
        except (PermissionError, ValueError) as exc:
            return self._brief_refused(cycle, data, self._why(cycle, exc))
        if brief.claim_ids:
            data["brief_id"] = brief.brief_id
        elif "production_id" not in data:
            hold = Hold(cause_of("brief", "no_verified_claims"), NO_VERIFIED_CLAIMS_SENTENCE)
            return self._held(cycle, data, hold)
        # A video that is there keeps its own brief. Whether its lines may still be said is asked line by line, so that a
        # person can change them, or answer for words about a claim that is only disputed.
        if self._videos is not None and goal.spec.video_intent is not None:
            return await self._order_video(cycle, goal, data, self._videos, brief.claim_ids)
        return self._to(cycle, data, stage="create_gate", kind="stage_finished", summary=BRIEF_WRITTEN_SENTENCE)

    def _brief_refused(self, cycle: Cycle, data: CycleData, reason: str) -> Step:
        summary = refusal_sentence("The brief step could not start", reason)
        return self._held(cycle, data, Hold("needs_owner", summary), {"reason": reason})

    async def _creative(self, cycle: Cycle, goal: Goal, data: CycleData) -> Step | None:
        if "production_id" in data:
            return await self._make_video(cycle, goal, data)
        spec = goal.spec
        dry_run = spec.max_cycle_spend_micros == 0
        # A spending run reserves only against its cycle budget; the goal's budget is used for dry runs alone.
        budget_id = spec.creative_budget_id if dry_run else data.get("cycle_budget_id")
        if budget_id is None and not dry_run and not data.get(JOB_KEYS["creative"]):
            raise StartFailed(NO_ALLOWANCE_REASON)
        if not dry_run and not data.get(JOB_KEYS["creative"]):
            older = await self._older_request(goal, cycle, data)
            if isinstance(older, str):
                return self._held(cycle, data, Hold("needs_owner", older))
            if not await self._may_pay(goal, cycle, older, data):
                return await self._ask_before_paying(cycle, data, spending.most_micros(older))
        run, started = await self._job(
            cycle,
            data,
            lambda key: self._control.start_creative(
                workspace_id=spec.workspace_id,
                content_program_id=spec.content_program_id,
                brief_id=data["brief_id"],
                idempotency_key=key,
                target_profile_key=spec.target_profile_key,
                target_profile_version=spec.target_profile_version,
                dry_run=dry_run,
                budget_id=budget_id,
            ),
            self._control.get_creative,
        )
        if (
            run is not None
            and run.state == "denied"
            and run.output.get("denial_reason") == VIDEO_INTENT_PRODUCTION_UNAVAILABLE
        ):
            # Say what the refusal means, and keep the code in the detail.
            hold = Hold("needs_owner", VIDEO_PLAN_READY_SENTENCE)
            return self._held(cycle, data, hold, {"reason": VIDEO_INTENT_PRODUCTION_UNAVAILABLE})
        if run is None or run.state != "succeeded":
            return await self._pending_or_failed(cycle, data, run, started)
        spent, spend_detail = await self._spend_line(cycle, data)
        data["ready_package_id"] = run.output.get("ready_package_id")
        if not data["ready_package_id"]:
            if dry_run:
                return self._to(
                    cycle, data, state="completed", kind="completed", summary=ZERO_SPEND_SENTENCE, notify=True
                )
            no_package = "The creative step finished without producing a package."
            return self._held(cycle, data, Hold("needs_owner", no_package + spent), spend_detail)
        return self._made(cycle, goal, data, spent, spend_detail)

    def _made(
        self, cycle: Cycle, goal: Goal, data: CycleData, spent: str, detail: Detail | None, about_block: str = ""
    ) -> Step:
        """What comes after a package or a video was made. `about_block` stands before why it cannot be published."""
        spec = goal.spec
        if policy.last_stage(spec.mode) != "publication":
            # The mode's ceiling is before publishing (draft, or a mode changed to research_only mid-cycle).
            return self._to(
                cycle,
                data,
                state="ended_at_ceiling",
                kind="ended_at_ceiling",
                summary="The video was made. This goal posts nothing." + spent,
                notify=True,
                detail=detail,
            )
        blocked = policy.publish_block_reason(spec)
        if spec.places and "production_id" not in data:
            blocked = ONLY_A_VIDEO
        if blocked:
            return self._to(
                cycle,
                data,
                state="completed",
                kind="completed",
                summary=about_block + blocked + spent,
                notify=True,
                detail=detail,
            )
        return self._to(
            cycle,
            data,
            stage="publish_gate",
            kind="stage_finished",
            summary="The video is ready." + spent,
            detail=detail,
        )

    async def _order_video(
        self, cycle: Cycle, goal: Goal, data: CycleData, store: StudioStore, claim_ids: Sequence[str]
    ) -> Step | None:
        """Order the cycle's video from its brief, or bring one that was ordered before up to date.

        The revision that planning starts from and the key of its run are saved before the run is started. So a step
        that is repeated asks for the same run although planning has changed the video since, and a stop finds it.
        """
        if goal.spec.places and policy.last_stage(goal.spec.mode) == "publication":
            # Told now, while nothing has been made yet that could not be posted.
            stands_in_the_way = self._posting.expected_problems(goal) if self._posting is not None else NOWHERE_TO_POST
            if stands_in_the_way is not None:
                return self._held(cycle, data, stands_in_the_way.hold())
        if goal.spec.text is not None:
            return await self._order_text(cycle, goal, data, store, goal.spec.text, claim_ids)
        budget_id = None
        if goal.spec.max_cycle_spend_micros > 0:
            # The plan is held against what this cycle may spend, so its budget is there before the plan.
            budget = await self._budget_or_why_not(goal, cycle.cycle_id)
            if isinstance(budget, str):
                return self._held(cycle, data, Hold("needs_owner", budget))
            data["cycle_budget_id"] = budget_id = budget.budget_id
        is_new = "production_id" not in data
        told = await self._told_before(goal, cycle, data, store)
        if told is None:
            return None
        if is_new and told and set(claim_ids) <= set(told):
            return self._held(cycle, data, Hold("nothing_to_do", NOTHING_NEW.format("show")))
        # Kept before the video is ordered with it, so a step that is repeated orders the same one.
        choice = await self._posting.choice(goal, cycle.cycle_id) if self._posting is not None else None
        known = await self._posting.openings(goal) if self._posting is not None else None
        can_open = get_args(Opening) if known is None else known
        video = await store.create(
            videos.ordered(
                goal,
                cycle,
                brief_id=data["brief_id"],
                budget_id=budget_id,
                settings=choices.chosen_settings(goal.spec, choice, can_open),
                leave_out=told,
            )
        )
        if (video.brief_id, video.budget_id) != (data["brief_id"], budget_id):
            video = await store.save(
                video.model_copy(update={"brief_id": data["brief_id"], "budget_id": budget_id})
            )
        data["production_id"], data["video_revision"] = video.production_id, video.revision
        data["run_key"] = self._video_key(cycle, data, video.revision)
        ordered, events = self._to(
            cycle, data, kind="video_ordered", summary=_ordered_sentence(goal.spec) if is_new else videos.PLANNED_AGAIN
        )
        wished = goal.spec.video.opening if goal.spec.video is not None else None
        if wished is not None and wished not in can_open and is_new:
            events.append(NewEvent("opening_not_asked_for", choices.NOT_ASKED_FOR))
        if choice is not None and is_new:
            events.append(NewEvent("choice_made", choice.why, {"opening": choice.opening, "pace": choice.pace}))
        return ordered, events

    async def _order_text(
        self, cycle: Cycle, goal: Goal, data: CycleData, store: StudioStore, text: TextSettings, claim_ids: Sequence[str]
    ) -> Step | None:
        """Order the cycle's text from its brief, as long as its strictest place takes it, or bring the one that was
        ordered before up to date."""
        is_new = "production_id" not in data
        room = self._posting.room_for_text(goal) if self._posting is not None else None
        characters = text.characters if room is None else max(min(room, text.characters), SHORTEST_POST)
        told = await self._told_before(goal, cycle, data, store)
        if told is None:
            return None
        if is_new and told and set(claim_ids) <= set(told):
            return self._held(cycle, data, Hold("nothing_to_do", NOTHING_NEW.format("write")))
        posts = text.posts
        if text.slides and self._posting is not None:
            # Planned for the place that takes the fewest from the start, since no slide is ever left out later.
            posts = min(posts, self._posting.room_for_slides(goal) or posts)
        text = TextSettings(posts=posts, characters=characters, slides=text.slides)
        ordered = videos.ordered(goal, cycle, brief_id=data["brief_id"], budget_id=None, text=text, leave_out=told)
        there = await store.create(ordered)
        if (there.brief_id, there.text) != (data["brief_id"], text):
            there = await store.save(there.model_copy(update={"brief_id": data["brief_id"], "text": text}))
        data["production_id"], data["video_revision"] = there.production_id, there.revision
        data["run_key"] = self._video_key(cycle, data, there.revision)
        summary = BRIEF_WRITTEN_SENTENCE if is_new else videos.about(goal.spec, videos.PLANNED_AGAIN)
        return self._to(cycle, data, kind="video_ordered", summary=summary)

    async def _told_before(self, goal: Goal, cycle: Cycle, data: CycleData, store: StudioStore) -> tuple[str, ...] | None:
        """What other videos and texts of this goal told, tell or were turned down with: a series says nothing twice. It is
        kept with each, so that one that is changed later is still about the same. None while another one is being
        written, since nobody knows yet what it will tell."""
        if "production_id" in data:
            return (await store.get(data["production_id"])).leave_out
        told: dict[str, None] = {}
        for other in (await self._store.list_cycles(goal.goal_id))[-_CYCLES_LOOKED_AT:]:
            counts = other.cycle_id != cycle.cycle_id and other.state not in ("stopped", "failed")
            if counts and "production_id" in other.data:
                video = await store.get(other.data["production_id"])
                if not video.lines and (other.state, other.stage) == ("running", "brief"):
                    return None
                told |= dict.fromkeys(video.claim_ids)
        return tuple(told)

    async def _text_written(self, cycle: Cycle, goal: Goal, data: CycleData, plan: Mapping[str, Any]) -> Step:
        """The words as they are posted, from here on letter for letter. There is nothing to make, so whoever posts is
        asked next."""
        assert self._videos is not None
        spec, video = goal.spec, await self._videos.get(data["production_id"])
        if video.revision != plan["revision"]:
            return self._plan_again(cycle, goal, data)
        ids = video.claim_ids
        claims = await self._evidence.claims_for(spec.workspace_id, spec.content_program_id, ids) if ids else []
        if video.text is not None and video.text.slides:
            if not plan.get("slides"):
                return self._held(cycle, data, Hold("needs_owner", NOT_DRAWN))
            data["words"] = texts.order_of_slides(video, claims, plan["slides"])
        else:
            data["words"] = texts.order_of(video, claims)
        says = texts.written_sentence(data["words"])
        if policy.last_stage(spec.mode) != "publication":
            return self._to(
                cycle, data, state="ended_at_ceiling", kind="ended_at_ceiling", summary=f"{says} {TEXT_WAS_WRITTEN}",
                notify=True,
            )
        if not spec.places:
            return self._to(
                cycle, data, state="completed", kind="completed", summary=f"{says} {NO_PLACE_ON_THE_GOAL}", notify=True
            )
        there = await self._posting.has_words(goal, replace(cycle, data=data)) if self._posting is not None else []
        if len(there) == len(spec.places):
            nothing_new = f"These very words are on {listed(there)} already, so nothing is posted."
            return self._held(cycle, data, Hold("nothing_to_do", nothing_new))
        return self._to(cycle, data, stage="publish_gate", kind="stage_finished", summary=says)

    async def _plan_video(self, cycle: Cycle, goal: Goal, data: CycleData) -> Step | None:
        key = data.get("run_key") or self._video_key(cycle, data, data["video_revision"])
        order = self._video_order(goal, data, data["video_revision"], key)
        run, started = await self._job(
            cycle, data, lambda _: self._control.start_video(order, "plan"), self._control.get_creative
        )
        data.pop("run_key", None)  # its id is saved instead
        if run is None or run.state != "succeeded":
            return await self._video_not_done(cycle, goal, data, run, started, "plan")
        plan = videos.plan_of(run.output)
        if plan is None:
            return self._held(cycle, data, Hold("needs_owner", videos.about(goal.spec, videos.PLAN_LOST)))
        data.pop("video_revision")
        if goal.spec.text is not None:
            return await self._text_written(cycle, goal, data, plan)
        return self._to(
            cycle,
            data,
            stage="create_gate",
            kind="stage_finished",
            summary=videos.plan_sentence(plan, "The video is planned"),
        )

    async def _make_video(self, cycle: Cycle, goal: Goal, data: CycleData) -> Step | None:
        """Make exactly what was planned: the run is told that plan's job and revision, and refuses any other."""
        if self._videos is None:
            return self._held(cycle, data, NO_STUDIO)
        video, plan = await self._planned(data)
        if video is None or plan is None:
            return self._held(cycle, data, Hold("needs_owner", videos.PLAN_LOST))
        if "creative_job_id" not in data and "run_key" not in data:
            if video.revision != plan["revision"]:
                return self._plan_again(cycle, goal, data)
            most = spending.most_micros(plan)
            subject = self._create_request(goal, data, video, plan)
            if most > 0 and not await self._may_pay(goal, cycle, subject, data):
                return await self._ask_before_paying(cycle, data, most)
            if goal.spec.max_cycle_spend_micros > 0:
                budget = await self._budget_or_why_not(goal, cycle.cycle_id)
                if isinstance(budget, str):
                    return self._held(cycle, data, Hold("needs_owner", budget))
            # Saved before the run is started, so that a stop finds it whatever happens to the save after it.
            data["run_key"] = self._video_key(cycle, data, plan["revision"])
            return replace(cycle, data=data), []
        if "creative_job_id" not in data and spending.most_micros(plan) > 0:
            # Asked once more in the very step that begins the paid run, since the yes can end at any moment. A run that
            # was booked by then has begun.
            subject = self._create_request(goal, data, video, plan)
            if await self._control.find_video(data["run_key"]) is None and not await self._may_pay(
                goal, cycle, subject, data
            ):
                del data["run_key"]
                return await self._ask_before_paying(cycle, data, spending.most_micros(plan))
        order = self._video_order(goal, data, plan["revision"], data.get("run_key", ""), data["plan_job_id"])
        if goal.spec.channel is not None and not await self._videos.changes(video.production_id):
            # Nobody ordered this very video, so it waits for nobody's word on one clip: another is taken instead. Once its
            # owner changes something, they are there.
            order = replace(order, a_person_decides=False)
        run, started = await self._job(
            cycle, data, lambda _: self._control.start_video(order, "make"), self._control.get_creative
        )
        data.pop("run_key", None)
        if run is None or run.state != "succeeded":
            return await self._video_not_done(cycle, goal, data, run, started, "make")
        file = run.output.get("video_sha256")
        if not isinstance(file, str):
            no_video = "The creative step finished without a video. " + videos.RESUMING_HELPS
            return self._held(cycle, data, Hold("needs_owner", no_video))
        data["video_sha256"], data["go_ahead_used"] = file, True
        data.pop("picture_sha256", None)
        if isinstance(picture := run.output.get("picture_sha256"), str):
            data["picture_sha256"] = picture
        spent, spend_detail = await self._spend_line(cycle, data)
        detail: Detail = {**(spend_detail or {}), "notes": videos.notes_of(run.output)}
        return self._made(cycle, goal, data, spent, detail, "The video is made and checked. ")

    def _video_key(self, cycle: Cycle, data: CycleData, revision: int) -> str:
        """What tells one run of a video from every other. It holds the revision, so a change starts a new run."""
        return f"{self._key(cycle, data)}:r{revision}"

    def _video_order(
        self, goal: Goal, data: CycleData, revision: int, key: str, plan_job_id: str | None = None
    ) -> VideoOrder:
        spec = goal.spec
        return VideoOrder(
            workspace_id=spec.workspace_id,
            content_program_id=spec.content_program_id,
            production_id=data["production_id"],
            revision=revision,
            idempotency_key=key,
            dry_run=spec.max_cycle_spend_micros == 0,
            plan_job_id=plan_job_id,
            # A clip that no tool can judge is only kept for a person where one answers.
            a_person_decides=a_person_decides(spec),
        )

    async def _planned(self, data: CycleData) -> tuple[Production | None, Mapping[str, Any] | None]:
        """The cycle's video as it is now, and the last plan of it."""
        if self._videos is None or "production_id" not in data:
            return None, None
        job_id = data.get("plan_job_id")
        run = await self._control.get_creative(job_id) if job_id else None
        plan = videos.plan_of(run.output) if run is not None else None
        return await self._videos.get(data["production_id"]), plan

    @staticmethod
    def _create_request(goal: Goal, data: CycleData, video: Production, plan: Mapping[str, Any]) -> CreateSubject:
        return videos.with_plan(create_subject(goal, data), plan, video)

    async def _was_changed(self, data: CycleData) -> bool:
        """Whether a person changed the cycle's video after it was planned."""
        video, plan = await self._planned(data)
        return video is not None and plan is not None and video.revision != plan["revision"]

    def _plan_again(
        self, cycle: Cycle, goal: Goal, data: CycleData, summary: str | None = None, **detail: Any
    ) -> Step:
        """Go back to the brief step, which plans the video as it is now."""
        for key in HALT_KEYS:
            data.pop(key, None)
        if cycle.pending_approval_id:
            data.setdefault("used_approval_ids", []).append(cycle.pending_approval_id)
        before = videos.going_back(data)
        return self._to(
            replace(cycle, pending_approval_id=None),
            data,
            state="running",
            stage="brief",
            kind="video_changed",
            summary=summary or videos.about(goal.spec, "The video was changed, so it is planned again."),
            detail={**detail, "before": before},
        )
