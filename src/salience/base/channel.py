"""A goal that is a channel: it chooses by itself what each of its posts is about, in which form, and when it goes out.

What is chosen is kept with the cycle. From there on it is a cycle like any other, of a goal that has this topic and this
form: `for_cycle` gives that goal. What the owner allows ahead of time is for the goal as they set it, so it covers every
topic, form and time that the channel chooses.

Topics are ideas. The owner's own come first. The others are found in what research reads anyway, and in what people ask
under the channel's posts.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

from salience.base.contracts import Cycle, Goal, GoalSpec, is_agent
from salience.base.ideas import Idea, Ideas, Source
from salience.base.payloads import CyclePlan
from salience.base.topics import (
    NEWS_IS_OLD_AFTER,
    Candidate,
    Found,
    Headline,
    Told,
    about_words,
    asked_in,
    choose,
    found_in,
    is_told,
)
from salience.intelligence.run_output import research_reading
from salience.posting.learning import Form, Kind, Lesson, Turn, lesson_of, next_turn
from salience.posting.records import KeptPlan, Planned, PostRecords
from salience.posting.talk import TalkStore
from salience.shared.clock import utcnow
from salience.studio.production import TextSettings
from salience.told import Conflict, kind_and_place

logger = logging.getLogger("salience.base.channel")

FOUND_BY = "salience"  # who added an idea that nobody added
_QUESTIONS_FROM = timedelta(days=30)
_IDEAS_LOOKED_AT = 300  # the newest of a channel, so that none comes twice
_SECONDS_A_POST = 10  # research looks for as many facts as a video of this length for each post tells


def for_cycle(goal: Goal, cycle: Cycle) -> Goal:
    """The goal as it is for one cycle: a channel's has the topic, the form and the time that were chosen for it. Any
    other is as it is."""
    plan = cycle.data.get("plan")
    return goal if plan is None else as_planned(goal, plan)


def as_planned(goal: Goal, plan: CyclePlan) -> Goal:
    channel = goal.spec.channel
    if channel is None:
        return goal
    changes: dict[str, Any] = {"niche": plan["topic"]}
    if plan["form"] != "video":
        text = TextSettings(posts=channel.posts if plan["form"] == "thread" else 1, characters=channel.characters)
        # A text costs nothing, and has none of a video's settings.
        changes |= {"text": text, "video": None, "max_cycle_spend_micros": 0, "creative_budget_id": None}
        if goal.spec.video_intent is not None:
            seconds = max(30, _SECONDS_A_POST * text.posts)
            changes["video_intent"] = goal.spec.video_intent.model_copy(update={"duration_seconds": seconds})
    if plan["at"] is not None:
        when = {"at": plan["at"], "time_zone": plan["time_zone"]}
        changes["places"] = tuple(wish.model_copy(update=when) for wish in goal.spec.places)
    return replace(goal, spec=goal.spec.model_copy(update=changes), as_set=goal.own_spec)


def in_each_form(spec: GoalSpec) -> list[GoalSpec]:
    """The settings as they will be for each form of a channel, to look what stands in its way; else just the settings."""
    if spec.channel is None:
        return [spec]
    goal = Goal(goal_id="", spec=spec, stopped=False, revision=0)
    at, zone = spec.channel.times[0] if spec.channel.times else None, spec.channel.time_zone
    plans = [
        CyclePlan(about=spec.niche, topic=spec.niche, is_owners=True, form=form, at=at, time_zone=zone)
        for form in spec.channel.forms
    ]
    return [as_planned(goal, plan).spec for plan in plans]


class NoOtherTopic(Exception):
    """All that there is was looked into in this cycle."""


class Channel:
    """`talk` holds what people wrote under the posts; without it nobody asks anything."""

    def __init__(
        self,
        ideas: Ideas,
        records: PostRecords,
        talk: TalkStore | None = None,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._ideas = ideas
        self._records = records
        self._talk = talk
        self._clock = clock

    async def plan(self, goal: Goal, cycle_id: str, *, tried: Sequence[str] = ()) -> KeptPlan:
        """What this cycle makes, chosen on the first call and the same ever after. With more topics `tried`, those that gave
        nothing to tell, another is chosen. Raises NoOtherTopic when there is none."""
        assert goal.spec.channel is not None
        await self._look_at_questions(goal)
        now, ideas = self._clock(), await self._ideas.all("open", goal_id=goal.goal_id)
        kept = await self._records.plan(
            goal.goal_id, cycle_id, lambda history, number: _chosen(goal, ideas, history, number, now, tried), now,
            topics_before=len(tried),
        )
        if kept.plan.idea_id is not None:
            try:
                await self._ideas.settle(kept.plan.idea_id, "used", cycle_id)
            except Conflict:
                # Done already, before a save was lost. Or somebody ordered it at this very moment: then it is made twice.
                logger.info("The idea of cycle %s was settled before.", cycle_id)
        return kept

    async def look_at_news(self, goal: Goal, cycle: Cycle, output: Mapping[str, Any]) -> None:
        """Keep the topics of the articles that a research run found, for later. Never raises: no post waits for this."""
        try:
            reading = research_reading(output)
            plan = cycle.data.get("plan")
            is_of_this_field = plan is not None and plan["about"] == goal.own_spec.niche  # which can be changed meanwhile
            if reading is None or goal.spec.video_intent is None or not is_of_this_field:
                return
            headlines = [Headline(one.title, one.publisher) for one in reading.articles]
            found = found_in(goal.own_spec.niche, headlines, goal.spec.video_intent.language)
            await self._ideas.let_go(goal.goal_id, self._clock() - NEWS_IS_OLD_AFTER)
            await self._keep(goal, "news", [(one, None) for one in found])
        except Exception as error:
            logger.error("Looking for topics in what research read failed: %s", kind_and_place(error))

    async def _look_at_questions(self, goal: Goal) -> None:
        if self._talk is None or goal.spec.video_intent is None:
            return
        about, language = goal.own_spec.niche, goal.spec.video_intent.language
        asked: list[tuple[Found, str | None]] = []
        try:
            # Under a post of another field that the channel had before, people ask about that one.
            plans = await self._records.plans(goal.goal_id)
            of_this_field = {one.cycle_id for one in plans if one.plan.about == about}
            for one in await self._talk.talked():
                is_ours = one.post.cycle_id in of_this_field and one.heard.set_aside_by is None
                if not is_ours or self._clock() - one.heard.seen_at > _QUESTIONS_FROM:
                    continue
                topic = asked_in(about, one.heard.comment.text, language)
                if topic is None:
                    continue
                words = about_words(topic.topic, about)
                same = next((at for at, (is_there, _) in enumerate(asked) if is_told(words, [about_words(is_there.topic, about)])), None)
                if same is None:
                    asked.append((topic, one.heard.heard_id))
                else:
                    asked[same] = replace(asked[same][0], seen=asked[same][0].seen + 1), asked[same][1]
            await self._keep(goal, "question", asked)
        except Exception as error:
            logger.error("Looking for topics in what people asked failed: %s", kind_and_place(error))

    async def _keep(self, goal: Goal, source: Source, found: Sequence[tuple[Found, str | None]]) -> None:
        """Add what is new. What was used, dropped or let go of does not come back, since somebody or time decided that."""
        about = goal.own_spec.niche
        there = await self._ideas.all(goal_id=goal.goal_id, most=_IDEAS_LOOKED_AT)
        if source == "question":  # a question stays there for a month, however much news came since
            there += await self._ideas.all(goal_id=goal.goal_id, source=source)
        known = [(about_words(idea.text, about), idea) for idea in there]
        for one, heard_id in found:
            words = about_words(one.topic, about)
            same = next((idea for its, idea in known if is_told(words, [its])), None)
            if same is None:
                idea = await self._ideas.add(
                    one.topic, note="", heard_id=heard_id, who=FOUND_BY, goal_id=goal.goal_id, source=source, seen=one.seen
                )
                known.append((words, idea))
            elif same.state == "open" and one.seen > same.seen:
                await self._ideas.seen_by(same.idea_id, one.seen)


def _chosen(
    goal: Goal, ideas: Sequence[Idea], history: Sequence[KeptPlan], number: int, now: datetime, tried: Sequence[str]
) -> Planned:
    channel = goal.spec.channel
    assert channel is not None
    candidates = [Candidate(one.idea_id, one.text, one.source, one.seen, one.added_at) for one in ideas]
    told = [Told(one.plan.topic, one.standing) for one in history]
    pick = choose(goal.spec.niche, candidates, told, number=number, now=now)
    if pick.topic in tried:
        raise NoOtherTopic
    idea = next((one for one in ideas if one.idea_id == pick.idea_id), None)
    form, why_form = next_turn("form", channel.forms, _turns("form", history), number=number)
    at, why_time = next_turn("time", channel.times, _turns("time", history), number=number) if channel.times else (None, "")
    return Planned(
        about=goal.spec.niche,
        topic=pick.topic,
        # An agent may have copied its idea from anywhere, so only the owner's own words may be shown.
        is_owners=pick.is_owners and (idea is None or not is_agent(idea.added_by)),
        idea_id=pick.idea_id,
        form=form,
        send_at=at,
        time_zone=channel.time_zone if at is not None else None,
        why=" ".join(filter(None, [pick.why, why_form, why_time])),
    )


def _turns(kind: Kind, history: Sequence[KeptPlan]) -> list[Turn]:
    """Each has had its turn, but a result counts only for what it became: a thread for which there was one fact is a
    post, and one that went out at noon says nothing about the evening."""
    turns = []
    for one in history:
        choice = one.plan.form if kind == "form" else one.plan.send_at
        counts = one.made in (None, one.plan.form) if kind == "form" else one.on_time
        if choice is not None:
            standing, known_at = (one.standing, one.standing_at) if counts else (None, None)
            turns.append(Turn(choice, standing, one.made_at, known_at))
    return turns


def lessons(spec: GoalSpec, history: Sequence[KeptPlan]) -> list[Lesson]:
    """What a channel's results say about its forms and times of day so far."""
    if spec.channel is None:
        return []
    kinds: list[tuple[Kind, Sequence[str]]] = [("form", spec.channel.forms), ("time", spec.channel.times)]
    return [lesson_of(kind, choices, _turns(kind, history)) for kind, choices in kinds if choices]


def plan_sentence(kept: KeptPlan) -> str:
    """The timeline's line about what was chosen."""
    forms: dict[Form, str] = {"video": "A video", "post": "A post", "thread": "A thread"}
    when = f", to go out at {kept.plan.send_at}" if kept.plan.send_at is not None else ""
    return f"{forms[kept.plan.form]} about “{kept.plan.topic}”{when}. {kept.plan.why}"


def cycle_plan(kept: KeptPlan) -> CyclePlan:
    """What the cycle itself remembers of it."""
    plan = kept.plan
    return CyclePlan(
        about=plan.about, topic=plan.topic, is_owners=plan.is_owners, form=plan.form, at=plan.send_at,
        time_zone=plan.time_zone,
    )
