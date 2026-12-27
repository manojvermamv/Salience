"""Durable, source-grounded Phase 5 intelligence orchestration.

The workflow owns retries and checkpoints; activities own all I/O and canonical
PostgreSQL writes.  Activities only return IDs and compact normalized data, so
replay never depends on an SDK, provider object, or in-memory research result.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from temporalio import activity, workflow
from temporalio.api.enums.v1 import PendingActivityState
from temporalio.common import RetryPolicy
from temporalio.exceptions import (
    ActivityError,
    ApplicationError,
    ApplicationErrorCategory,
    is_cancelled_exception,
)
from temporalio.exceptions import TimeoutError as StageTimeoutError, TimeoutType
from temporalio.worker import ActivityInboundInterceptor, ExecuteActivityInput, Interceptor, Worker

from salience.agents.execution import AgentInvocation, AgentService
from salience.intelligence.contracts import FetchInput, OpportunityInput, SignalInput, SourceInput
from salience.intelligence.claims import (
    ClaimEvidence,
    ClaimVerification,
    ClaimVerifier,
    not_checked_claims,
    not_checked_proof,
    propose_excerpt_claims,
    proven_claims,
)
from salience.intelligence.briefs import ContentBriefAssembler
from salience.intelligence.contracts import ClaimInput, PackageEvaluationInput, PackageInput
from salience.intelligence.packages import PackageEvaluator, StrategicPackageGenerator, about_the_goal
from salience.intelligence.repository import IntelligenceRepository
from salience.intelligence.scoring import OpportunityRanker
from salience.intelligence.video_intent import VideoIntent
from salience.intelligence.signals import CanonicalSignal, SignalDeduplicator, SignalSupport, normalize_fetched_source
from salience.research.claim_words import words_of
from salience.research.contracts import FetchedSource, feed_failure_code
from salience.told import Refused, chain, kind_and_place, ours, stopped
from salience.workflows.persistence import CanonicalJobStore, CanonicalRun

with workflow.unsafe.imports_passed_through():
    # Only activities use these. They ask for pages and run programs, so they are not loaded again for every workflow.
    from salience.research.articles import Article
    from salience.research.blame import names_a_wrong
    from salience.research.claim_judge import ClaimJudge
    from salience.research.proving import FoundSource, KnownArticle, Proven, ReadsArticles, prove
    from salience.research.relevance import RelevanceTopic


INTELLIGENCE_WORKFLOW_TYPE = "IntelligenceLoopWorkflow"
MAX_INTELLIGENCE_ATTEMPTS = 3
# Runs started before this patch end a failed stage by failing the workflow, and replay that way.
FAILURE_RECORDED_PATCH = "intelligence-failure-recorded-v1"
# Standard runs that older code took past a fetch with nothing on topic went on, and replay that way.
RELEVANCE_REFUSAL_PATCH = "research-relevance-refusal-v1"
# Runs started before this patch let the stage in progress finish when they are asked to stop, and replay that way.
RESEARCH_STOP_PATCH = "research-stop-v1"
# Runs started before this patch take their claims from the feed's own excerpts, and replay that way.
PROVEN_CLAIMS_PATCH = "research-proven-claims-v1"
# Fetching reads the sources and has them judged, which takes a while; the heartbeats show it is still going, so a
# worker that died is noticed long before the time is up.
FETCH_TIMEOUT_SECONDS = 270
FETCH_HEARTBEAT_TIMEOUT_SECONDS = 10
FETCH_HEARTBEAT_SECONDS = 3
# A stop reaches a fetch in the answer to a heartbeat, so a worker sends each one instead of saving them up.
HEARTBEAT_THROTTLE = timedelta(seconds=FETCH_HEARTBEAT_SECONDS)
# Reading the articles and comparing what they say ends by itself before this.
PROVE_TIMEOUT_SECONDS = 360
logger = logging.getLogger(__name__)

TOOK_TOO_LONG = "it took too long"
STOPPED_RESPONDING = "its worker stopped responding"


@dataclass(frozen=True)
class IntelligenceLoopRequest:
    workspace_id: str
    content_program_id: str
    niche: str
    idempotency_key: str
    dry_run: bool = True
    selected_opportunity_id: str | None = None
    contract_version: str = "IntelligenceRunRequest@v1"
    video_intent: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if self.contract_version != "IntelligenceRunRequest@v1":
            raise ValueError("unsupported intelligence request contract")
        if not self.workspace_id or not self.content_program_id or not self.niche.strip():
            raise ValueError("workspace, content program, and niche are required")
        if not self.idempotency_key:
            raise ValueError("idempotency_key is required")


@dataclass(frozen=True)
class IntelligenceLoopResult:
    state: str
    job_id: str
    trace_id: str
    lead_agent_run_id: str | None = None
    research_agent_run_id: str | None = None
    strategy_agent_run_id: str | None = None
    strategy_version_id: str | None = None
    opportunity_ids: tuple[str, ...] = ()
    queue_entry_id: str | None = None
    selected_package_id: str | None = None
    content_brief_id: str | None = None
    denial_reason: str | None = None
    claim_ids: tuple[str, ...] = ()
    # A video run's research plan status (`topic_only`, `no_findings` or `findings_unreviewed`); None otherwise.
    research_plan_status: str | None = None
    # Which sources were about the topic, as the research agent recorded it; None when none was judged.
    research_relevance: dict[str, Any] | None = None
    # What was read of those sources and what came of it; None for a run whose sources nobody judged.
    research_reading: dict[str, Any] | None = None


@dataclass
class IntelligenceWorkflowState:
    store: CanonicalJobStore
    repository: IntelligenceRepository
    agents: AgentService
    crash_at: str | None = None
    crash_reached: asyncio.Event = field(default_factory=asyncio.Event)
    crashed: bool = False
    # Without a judge, claims are the feed's own excerpts and say that nobody compared them.
    claim_judge: ClaimJudge | None = None
    # Without a reader, no page is asked for: only what the feeds hold counts.
    article_reader: ReadsArticles | None = None


class IntelligenceActivities:
    def __init__(self, state: IntelligenceWorkflowState) -> None:
        self._state = state

    async def _run(self) -> CanonicalRun:
        return await self._state.store.run_for_workflow(_workflow_id(activity.info()))

    async def _checkpoint(self, checkpoint: str) -> None:
        await self._state.store.checkpoint(await self._run(), checkpoint)

    @activity.defn(name="salience.intelligence.fetch")
    async def fetch(self, request: IntelligenceLoopRequest) -> dict[str, Any]:
        """Call the native Research specialist then persist one idempotent source chain."""

        with _heartbeating():
            return await self._fetch(request)

    async def _fetch(self, request: IntelligenceLoopRequest) -> dict[str, Any]:
        run = await self._run()
        lead_run = await self._state.agents.invoke(
            AgentInvocation(agent_id="lead_content_agent", input={"niche": request.niche})
        )
        research_input: dict[str, Any] = {
            "niche": request.niche,
            "program_name": await self._state.repository.program_name(request.content_program_id),
        }
        if request.video_intent is not None:
            research_input["video_intent"] = request.video_intent
        research_run = await self._state.agents.invoke_from_parent(
            "lead_content_agent",
            AgentInvocation(agent_id="research_agent", input=research_input),
        )
        await _end_if_asked_to_stop()
        lead_id = _stage_run_id(run, "lead")
        research_id = _stage_run_id(run, "research")
        await self._state.repository.record_agent_run(
            run_id=lead_id,
            workspace_id=request.workspace_id,
            program_id=request.content_program_id,
            job_id=str(run.job_id),
            manifest=self._state.agents.describe_agent("lead_content_agent"),
            input_payload={"niche": request.niche},
            output_payload=lead_run.output,
            trace_id=run.trace_context.trace_id,
            span_id=run.trace_context.span_id,
        )
        await self._state.repository.record_agent_run(
            run_id=research_id,
            workspace_id=request.workspace_id,
            program_id=request.content_program_id,
            job_id=str(run.job_id),
            manifest=self._state.agents.describe_agent("research_agent"),
            input_payload=research_input,
            output_payload=research_run.output,
            trace_id=run.trace_context.trace_id,
            span_id=run.trace_context.span_id,
            parent_run_id=lead_id,
        )
        await self._state.repository.record_delegation(
            parent_run_id=lead_id,
            child_run_id=research_id,
            trace_id=run.trace_context.trace_id,
        )

        observations: list[dict[str, Any]] = []
        for finding in research_run.output["findings"]:
            source = _source_from_finding(finding, request.niche)
            source_id = await self._state.repository.record_source(
                workspace_id=request.workspace_id,
                program_id=request.content_program_id,
                source=SourceInput(
                    source_key=source.source_id,
                    version=source.source_version,
                    connector=source.source_type,
                    trust_level="untrusted_external",
                    configuration={"effect_classification": "read_only"},
                    network_scope=[],
                    protocol_metadata={"agent_run_id": research_id, **source.provenance},
                ),
                trace_id=run.trace_context.trace_id,
            )
            raw_hash = source.raw_hash
            fetch_id = await self._state.repository.record_fetch(
                workspace_id=request.workspace_id,
                program_id=request.content_program_id,
                fetch=FetchInput(
                    source_id=source_id,
                    resource_identity=source.resource_identity,
                    window_key=source.fetched_at.date().isoformat(),
                    request_fingerprint=_hash({"url": source.canonical_url, "niche": request.niche}),
                    canonical_url=source.canonical_url,
                    raw_hash=raw_hash,
                    provenance={
                        "agent_run_id": research_id,
                        "source_identity": source.resource_identity,
                        "trust_level": "untrusted_external",
                    },
                ),
                trace_id=run.trace_context.trace_id,
            )
            evidence_identity = source.resource_identity
            if request.video_intent is not None or source.provenance.get("source_kind") != "fixture":
                evidence_identity = _hash({
                    "source_id": source_id,
                    "resource_identity": source.resource_identity,
                    "canonical_url": source.canonical_url,
                    "content_hash": raw_hash,
                })
            evidence_id = await self._state.repository.record_evidence(
                workspace_id=request.workspace_id,
                program_id=request.content_program_id,
                source_id=source_id,
                fetch_id=fetch_id,
                source_uri=source.canonical_url,
                source_identity=source.resource_identity,
                fetched_at=source.fetched_at,
                content=source.content,
                content_hash=raw_hash,
                idempotency_key=f"{run.job_id}:evidence:{evidence_identity}",
                trace_id=run.trace_context.trace_id,
            )
            observations.append(
                {
                    "source_id": source_id,
                    "fetch_id": fetch_id,
                    "evidence_id": evidence_id,
                    "resource_identity": source.resource_identity,
                    "canonical_url": source.canonical_url,
                    "raw_hash": raw_hash,
                    "title": source.title,
                    "content": source.content,
                    "features": source.features,
                    **({"published_at": source.published_at.isoformat()} if source.published_at else {}),
                }
            )
        await self._checkpoint("research.fetch.persisted")
        if self._state.crash_at == "research.fetch.persisted" and not self._state.crashed:
            self._state.crashed = True
            self._state.crash_reached.set()
            await asyncio.Event().wait()
        result: dict[str, Any] = {
            "niche": request.niche,
            "selected_opportunity_id": request.selected_opportunity_id,
            "lead_agent_run_id": lead_id,
            "research_agent_run_id": research_id,
            "observations": observations,
        }
        if request.video_intent is not None:
            result["video_intent"] = request.video_intent
            result["research_plan"] = research_run.output.get("research_plan")
        relevance = research_run.output.get("relevance")
        if isinstance(relevance, dict):
            result["research_relevance"] = relevance
        return result

    @activity.defn(name="salience.intelligence.normalize")
    async def normalize(self, payload: dict[str, Any]) -> dict[str, Any]:
        run = await self._run()
        signals = []
        observations_by_support: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for observation in payload["observations"]:
            signal = normalize_fetched_source(_source_from_observation(observation))
            signals.append(signal)
            key = (signal.canonical_url, observation["source_id"], observation["resource_identity"])
            observations_by_support.setdefault(key, []).append(observation)
        merged = SignalDeduplicator().merge(signals)
        persisted: list[dict[str, Any]] = []
        for signal in merged:
            signal_id = await self._state.repository.record_signal(
                workspace_id=str(run.workspace_id),
                program_id=str(run.content_program_id),
                signal=SignalInput(
                    fingerprint=signal.fingerprint,
                    topic=signal.topic,
                    features=signal.features,
                    availability=signal.feature_availability,
                    provenance={"canonical_url": signal.canonical_url},
                ),
                trace_id=run.trace_context.trace_id,
            )
            for support in signal.supports:
                key = (signal.canonical_url, support.source_id, support.resource_identity)
                for matching in observations_by_support[key]:
                    await self._state.repository.link_signal_support(
                        signal_id=signal_id,
                        evidence_id=matching["evidence_id"],
                        fetch_id=matching["fetch_id"],
                        source_id=matching["source_id"],
                        trace_id=run.trace_context.trace_id,
                    )
            persisted.append(
                {
                    "id": signal_id,
                    "fingerprint": signal.fingerprint,
                    "topic": signal.topic,
                    "features": signal.features,
                    "availability": signal.feature_availability,
                }
            )
        await self._checkpoint("signals.normalized")
        return {**payload, "signals": persisted}

    @activity.defn(name="salience.intelligence.rank")
    async def rank(self, payload: dict[str, Any]) -> dict[str, Any]:
        run = await self._run()
        opportunities = OpportunityRanker().rank(
            [
                CanonicalSignal(
                    fingerprint=signal["fingerprint"],
                    topic=signal["topic"],
                    canonical_url="",
                    features=signal["features"],
                    feature_availability=signal["availability"],
                    supports=[SignalSupport(source_id="canonical", resource_identity=signal["id"])],
                )
                for signal in payload["signals"]
            ],
            model_judgements=[],
        )
        signal_ids = {signal["fingerprint"]: signal["id"] for signal in payload["signals"]}
        persisted: list[dict[str, Any]] = []
        for opportunity in opportunities:
            opportunity_id = await self._state.repository.record_opportunity(
                workspace_id=str(run.workspace_id),
                program_id=str(run.content_program_id),
                opportunity=OpportunityInput(
                    fingerprint=opportunity.fingerprint,
                    topic=opportunity.topic,
                    score=opportunity.score,
                    base_score=opportunity.base_score,
                    semantic_adjustment=opportunity.semantic_adjustment,
                    signal_ids=[signal_ids[fingerprint] for fingerprint in opportunity.signal_ids],
                    explanation=opportunity.explanation,
                    risks=opportunity.risks,
                    availability=opportunity.feature_availability,
                    provenance={"ranker": "deterministic-v1"},
                ),
                trace_id=run.trace_context.trace_id,
            )
            persisted.append({"id": opportunity_id, "topic": opportunity.topic, "score": opportunity.score})
            if "video_intent" in payload:
                persisted[-1]["signal_ids"] = [signal_ids[fingerprint] for fingerprint in opportunity.signal_ids]
        await self._checkpoint("opportunities.ranked")
        return {**payload, "opportunities": persisted}

    @activity.defn(name="salience.intelligence.strategy")
    async def strategy(self, payload: dict[str, Any]) -> dict[str, Any]:
        run = await self._run()
        strategy_input = {"niche": payload["niche"]}
        if "video_intent" in payload:
            strategy_input["video_intent"] = payload["video_intent"]
        strategy_run = await self._state.agents.invoke_from_parent(
            "lead_content_agent",
            AgentInvocation(
                agent_id="strategy_agent",
                input=strategy_input,
            ),
        )
        strategy_id = _stage_run_id(run, "strategy")
        await self._state.repository.record_agent_run(
            run_id=strategy_id,
            workspace_id=str(run.workspace_id),
            program_id=str(run.content_program_id),
            job_id=str(run.job_id),
            manifest=self._state.agents.describe_agent("strategy_agent"),
            input_payload=strategy_input,
            output_payload=strategy_run.output,
            trace_id=run.trace_context.trace_id,
            span_id=run.trace_context.span_id,
            parent_run_id=payload["lead_agent_run_id"],
        )
        await self._state.repository.record_delegation(
            parent_run_id=payload["lead_agent_run_id"],
            child_run_id=strategy_id,
            trace_id=run.trace_context.trace_id,
        )
        strategy_version_id = await self._state.repository.record_strategy(
            workspace_id=str(run.workspace_id),
            program_id=str(run.content_program_id),
            strategy=strategy_run.output,
            evidence_ids=[observation["evidence_id"] for observation in payload["observations"]],
            idempotency_key=f"{run.job_id}:strategy",
            trace_id=run.trace_context.trace_id,
        )
        await self._checkpoint("strategy.proposed")
        return {
            **payload,
            "strategy_agent_run_id": strategy_id,
            "strategy_version_id": strategy_version_id,
        }

    @activity.defn(name="salience.intelligence.queue")
    async def queue(self, payload: dict[str, Any]) -> dict[str, Any]:
        run = await self._run()
        if not payload["opportunities"]:
            if "video_intent" in payload:
                return {**payload, "denial_reason": "video_research_no_opportunities"}
            raise Refused("Nothing that the research found is fit to make something of.")
        selected = await self._selected_opportunity(run, payload)
        queue_id = await self._state.repository.record_queue_entry(
            workspace_id=str(run.workspace_id),
            program_id=str(run.content_program_id),
            opportunity_id=selected["id"],
            strategy_version_id=payload["strategy_version_id"],
            priority=1,
            trace_id=run.trace_context.trace_id,
        )
        await self._checkpoint("content_queue.updated")
        return {**payload, "queue_entry_id": queue_id, "selected_opportunity": selected}

    async def _video_observations(
        self, run: CanonicalRun, signal_ids: list[str], observations: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        evidence_ids = await self._state.repository.evidence_ids_for_signals(
            workspace_id=str(run.workspace_id), program_id=str(run.content_program_id), signal_ids=signal_ids,
        )
        return [observation for observation in observations if observation["evidence_id"] in evidence_ids]

    async def _selected_opportunity(self, run: CanonicalRun, payload: dict[str, Any]) -> dict[str, Any]:
        selected: dict[str, Any] = next(
            (
                item
                for item in payload["opportunities"]
                if item["id"] == payload.get("selected_opportunity_id")
            ),
            payload["opportunities"][0],
        )
        if payload.get("selected_opportunity_id") and selected["id"] != payload["selected_opportunity_id"]:
            selected = await self._state.repository.opportunity_details(
                opportunity_id=payload["selected_opportunity_id"],
                program_id=str(run.content_program_id),
            )
        return selected

    @activity.defn(name="salience.intelligence.packages")
    async def packages(self, payload: dict[str, Any]) -> dict[str, Any]:
        run = await self._run()
        selected = payload.get("selected_opportunity")
        if selected is None:
            selected = await self._selected_opportunity(run, payload)
        opportunity = OpportunityInput(
            fingerprint=selected.get("fingerprint", _hash({"opportunity_id": selected["id"]})),
            topic=_own_topic({**payload, "selected_opportunity": selected}),
            score=selected["score"],
            signal_ids=selected.get("signal_ids", [signal["id"] for signal in payload["signals"]]),
            explanation="Selected from the deterministic source-grounded opportunity ranking.",
            risks=["untrusted_external_support"],
        )
        intent = _video_intent(payload)
        observations = payload["observations"]
        if intent is not None:
            # Older activity results did not include signal IDs in the ranked output.
            if "signal_ids" not in selected:
                details = await self._state.repository.opportunity_details(
                    opportunity_id=selected["id"], program_id=str(run.content_program_id),
                )
                selected["signal_ids"] = details["signal_ids"]
            observations = await self._video_observations(run, selected["signal_ids"], observations)
            if not observations:
                return {**payload, "denial_reason": "video_research_no_supporting_observations"}
        candidates = StrategicPackageGenerator().generate(
            opportunity,
            {"positioning": "evidence-grounded guidance"},
            count=3,
            video_intent=intent,
            observations=observations,
        )
        if payload.get("research_relevance"):
            candidates = [
                replace(one, content=about_the_goal(one.content, headline="", topic=opportunity.topic))
                for one in candidates
            ]
        evaluator = PackageEvaluator()
        evidence = [{"verification_status": "unverified"} for _ in payload["observations"]]
        evaluated: list[tuple[str, PackageEvaluationInput]] = []
        for candidate in candidates:
            package_id = await self._state.repository.record_package(
                workspace_id=str(run.workspace_id),
                program_id=str(run.content_program_id),
                opportunity_id=selected["id"],
                package=candidate,
                trace_id=run.trace_context.trace_id,
            )
            evaluation = evaluator.evaluate(
                candidate,
                evidence,
                {"positioning": "evidence-grounded guidance"},
            )
            await self._state.repository.record_evaluation(
                package_id=package_id,
                evaluation=evaluation,
                trace_id=run.trace_context.trace_id,
            )
            evaluated.append((package_id, evaluation))
        selection = evaluator.select(evaluated)
        await self._state.repository.select_package(
            package_id=selection.package_id,
            reason=selection.reason,
            trace_id=run.trace_context.trace_id,
        )
        selected_evaluation = next(
            evaluation for package_id, evaluation in evaluated if package_id == selection.package_id
        )
        await self._state.repository.record_evaluation(
            package_id=selection.package_id,
            evaluation=PackageEvaluationInput(
                evaluation_key="selection-v1",
                score=selected_evaluation.score,
                semantic_score=selected_evaluation.semantic_score,
                reason=selection.reason,
                status="selected",
                provenance={"selector": "deterministic-packages-v1"},
            ),
            trace_id=run.trace_context.trace_id,
        )
        selected_package = next(
            candidate
            for (package_id, _), candidate in zip(evaluated, candidates, strict=True)
            if package_id == selection.package_id
        )
        await self._checkpoint("strategic_packages.evaluated")
        return {
            **payload,
            "selected_opportunity": selected,
            "selected_package_id": selection.package_id,
            "selected_package": {
                "diversity_fingerprint": selected_package.diversity_fingerprint,
                "content": selected_package.content,
            },
            "package_selection_reason": selection.reason,
        }

    @activity.defn(name="salience.intelligence.claims")
    async def claims(self, payload: dict[str, Any]) -> dict[str, Any]:
        run = await self._run()
        if "video_intent" in payload:
            package = payload["selected_package"]["content"]
            evidence_ids = set(package.get("research_evidence_ids", []))
            proposals = propose_excerpt_claims(payload["observations"], evidence_ids)
            claims = [await self._persist_claim(run, proposal) for proposal in proposals]
            await self._checkpoint("claims.review_required")
            return {**payload, "claims": claims}
        record = await self._persist_claim(run, await self._topic_claim(run, payload))
        await self._checkpoint("claims.linked")
        return {**payload, "claims": [record]}

    async def _topic_claim(self, run: CanonicalRun, payload: dict[str, Any]) -> ClaimVerification:
        # An ordinary topic's claim is one row, which gathers the evidence of every run that proposes it.
        identity = {"topic": payload["selected_opportunity"]["topic"], "kind": "research"}
        if payload.get("research_relevance") and not await self._state.repository.claim_turned_down(
            program_id=str(run.content_program_id), fingerprint=_hash(identity)
        ):
            # A run whose sources were judged has a row of its own, so that none of its evidence, and no approval
            # resting on it, is from before sources were judged. A person's no does carry over: it is final.
            identity["sources"] = "judged"
        return ClaimVerifier().link(
            ClaimInput(
                fingerprint=_hash(identity),
                text=(
                    f"External evidence may support the selected topic "
                    f"{payload['selected_opportunity']['topic']}."
                ),
            ),
            [
                ClaimEvidence(
                    evidence_id=observation["evidence_id"],
                    relation="supporting",
                    verification_status="unverified",
                    source_trust="untrusted_external",
                )
                for observation in payload["observations"]
            ],
        )

    @activity.defn(name="salience.intelligence.prove")
    async def prove(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Take the claims of a run whose sources were judged from the articles themselves, and compare them."""

        with _heartbeating():
            return await self._prove(payload)

    async def _prove(self, payload: dict[str, Any]) -> dict[str, Any]:
        run = await self._run()
        texts = await self._state.repository.turned_down_texts(str(run.content_program_id))
        turned_down = frozenset(map(words_of, texts))
        to_compare: dict[str, list[KnownArticle]] = {}
        for text, articles in await self._state.repository.articles_to_compare(str(run.content_program_id)):
            to_compare.setdefault(words_of(text), []).extend(KnownArticle(**article) for article in articles)
        if self._state.claim_judge is None:
            proposals, reading = await self._not_checked(run, payload, turned_down)
        else:
            intent = _video_intent(payload)
            proven = await prove(
                RelevanceTopic(
                    payload["niche"], intent.objective if intent else "", intent.language if intent else "en"
                ),
                [_found_source(observation) for observation in payload["observations"]],
                judge=self._state.claim_judge,
                reader=self._state.article_reader,
                turned_down=turned_down,
                to_compare=to_compare,
                most_claims=_enough_claims(intent.duration_seconds if intent else None),
            )
            await _end_if_asked_to_stop()
            evidence_ids = {
                place: await self._record_article(run, article, await self._found_by(run, payload, proven.found[place]))
                for place, article in enumerate(proven.articles)
                if article.state == "read"
            }
            proposals = proven_claims(proven, evidence_ids)
            reading = _reading(proven, from_pages=self._state.article_reader is not None)
        claims = [await self._persist_claim(run, proposal) for proposal in proposals]
        labels = Counter(
            # A contradiction that an earlier run found still holds.
            "disputed" if claim["verification_status"] == "contradicted" else claim["provenance"]["proof"]["label"]
            for claim in claims
        )
        reading |= {label: labels[label] for label in ("confirmed", "one_source", "disputed", "not_checked")}
        usable = [claim for claim in claims if claim["verification_status"] != "contradicted"]
        reading["partly_compared"] = sum(bool(c["provenance"]["proof"].get("partly_compared")) for c in usable)
        await self._checkpoint("claims.proven")
        return {**payload, "claims": claims, "research_reading": reading}

    async def _found_by(self, run: CanonicalRun, payload: dict[str, Any], found: int | str) -> dict[str, Any]:
        """The observation that an article was read for. One read again by its address has that of the earlier run."""
        observations: list[dict[str, Any]] = payload["observations"]
        if isinstance(found, int):
            return observations[found]
        origin = await self._state.repository.article_origin(str(run.content_program_id), found)
        return origin or observations[0]

    async def _not_checked(
        self, run: CanonicalRun, payload: dict[str, Any], turned_down: frozenset[str]
    ) -> tuple[list[ClaimVerification], dict[str, Any]]:
        """The claims as they are without a judge. No page is read, since nobody could take a claim out of it."""
        if "video_intent" in payload:
            evidence_ids = set(payload["selected_package"]["content"].get("research_evidence_ids", []))
            language = payload["video_intent"].get("language", "en")
            proposals, already = not_checked_claims(payload["observations"], evidence_ids, turned_down, language)
        else:
            topic, already = await self._topic_claim(run, payload), 0
            # It quotes a source's headline.
            proof = {"proof": not_checked_proof(blames=names_a_wrong(topic.claim.text, "en"))}
            proposals = [replace(topic, claim=replace(topic.claim, provenance={**topic.claim.provenance, **proof}))]
        nothing_read = Proven((), (), 0, 0, 0, already, 0, ())
        return proposals, {**_reading(nothing_read, from_pages=False), "has_judge": False}

    async def _record_article(self, run: CanonicalRun, article: Article, observation: dict[str, Any]) -> str:
        """Store what was read, as the record that claims rest on; its id."""
        scope = {"workspace_id": str(run.workspace_id), "program_id": str(run.content_program_id)}
        trace_id = run.trace_context.trace_id
        # An address can be longer than an identity may be.
        identity = _hash({"article": article.address})
        now = datetime.now(UTC)
        fetch_id = await self._state.repository.record_fetch(
            **scope,
            fetch=FetchInput(
                source_id=observation["source_id"],
                resource_identity=identity,
                window_key=now.date().isoformat(),
                request_fingerprint=identity,
                canonical_url=article.address,
                raw_hash=article.sha256,
                provenance={"found_by": observation["fetch_id"], "trust_level": "untrusted_external"},
            ),
            trace_id=trace_id,
        )
        return await self._state.repository.record_evidence(
            **scope,
            source_id=observation["source_id"],
            fetch_id=fetch_id,
            source_uri=article.address,
            source_identity=article.address,
            fetched_at=now,
            published_at=article.published_at,
            content={"title": article.title, "publisher": article.publisher, "text": article.text},
            content_hash=article.sha256,
            idempotency_key=f"{run.job_id}:article:{_hash({'address': article.address, 'text': article.sha256})}",
            trace_id=trace_id,
        )

    async def _persist_claim(self, run: CanonicalRun, claim: ClaimVerification) -> dict[str, Any]:
        claim_id = await self._state.repository.record_claim(
            workspace_id=str(run.workspace_id),
            program_id=str(run.content_program_id),
            claim=claim.claim,
            trace_id=run.trace_context.trace_id,
        )
        for evidence_id, relation in claim.links:
            await self._state.repository.link_claim_evidence(
                claim_id=claim_id,
                evidence_id=evidence_id,
                relation=relation,
                trace_id=run.trace_context.trace_id,
            )
        verification_status, confidence = await reconcile_claim_status(
            self._state.repository, claim_id, claim.claim.verification_status, claim.claim.confidence
        )
        provenance = claim.claim.provenance
        if "proof" in provenance:
            # Another cycle may have stored something since, so the claim is what the two come to.
            verification_status, provenance = await self._state.repository.record_proof(
                claim_id, provenance, claim.compared_with
            )
            confidence = 0.0 if verification_status == "contradicted" else confidence
        return {
            "id": claim_id,
            "fingerprint": claim.claim.fingerprint,
            "text": claim.claim.text,
            "verification_status": verification_status,
            "confidence": confidence,
            **({"provenance": provenance} if "source_excerpts" in provenance or "proof" in provenance else {}),
        }

    @activity.defn(name="salience.intelligence.brief")
    async def brief(self, payload: dict[str, Any]) -> dict[str, Any]:
        run = await self._run()
        selected = payload["selected_opportunity"]
        opportunity = OpportunityInput(
            fingerprint=selected.get("fingerprint", _hash({"opportunity_id": selected["id"]})),
            topic=_own_topic(payload),
            score=selected["score"],
            signal_ids=selected.get("signal_ids", [signal["id"] for signal in payload["signals"]]),
            explanation="Selected from the deterministic source-grounded opportunity ranking.",
            risks=["untrusted_external_support"],
        )
        package = payload["selected_package"]
        content = package["content"]
        if payload.get("research_relevance"):
            # An older worker may have made the package from the headline.
            content = about_the_goal(content, headline=selected["topic"], topic=opportunity.topic)
        claims = [
            (
                item["id"],
                ClaimInput(
                    fingerprint=item["fingerprint"],
                    text=item["text"],
                    verification_status=item["verification_status"],
                    confidence=item["confidence"],
                    provenance=item.get("provenance", {}),
                ),
            )
            for item in payload["claims"]
        ]
        brief = ContentBriefAssembler().create(
            program_id=str(run.content_program_id),
            opportunity_id=selected["id"],
            opportunity=opportunity,
            package_id=payload["selected_package_id"],
            package=PackageInput(
                diversity_fingerprint=package["diversity_fingerprint"],
                content=content,
                status="selected",
            ),
            strategy_version_id=payload["strategy_version_id"],
            claims=claims,
            video_intent=_video_intent(payload),
            research_plan=payload.get("research_plan"),
        )
        brief_id = await self._state.repository.record_content_brief(
            workspace_id=str(run.workspace_id),
            program_id=str(run.content_program_id),
            brief=brief,
            trace_id=run.trace_context.trace_id,
        )
        await self._checkpoint("content_brief.created")
        return {**payload, "content_brief_id": brief_id}

    @activity.defn(name="salience.intelligence.complete")
    async def complete(self, payload: dict[str, Any]) -> IntelligenceLoopResult:
        run = await self._run()
        denial_reason = payload.get("denial_reason")
        result = IntelligenceLoopResult(
            state="denied" if denial_reason else "completed",
            denial_reason=denial_reason,
            job_id=str(run.job_id),
            trace_id=run.trace_context.trace_id,
            lead_agent_run_id=payload["lead_agent_run_id"],
            research_agent_run_id=payload["research_agent_run_id"],
            strategy_agent_run_id=payload.get("strategy_agent_run_id"),
            strategy_version_id=payload.get("strategy_version_id"),
            opportunity_ids=tuple(item["id"] for item in payload.get("opportunities", ())),
            queue_entry_id=payload.get("queue_entry_id"),
            selected_package_id=payload.get("selected_package_id"),
            content_brief_id=payload.get("content_brief_id"),
            claim_ids=tuple(item["id"] for item in payload.get("claims", ())),
            research_plan_status=_research_plan_status(payload),
            research_relevance=payload.get("research_relevance"),
            research_reading=payload.get("research_reading"),
        )
        await self._state.store.complete_with_output(
            run, status="denied" if denial_reason else "succeeded", output=_result_payload(result)
        )
        return result

    @activity.defn(name="salience.intelligence.cancel")
    async def cancel(self) -> IntelligenceLoopResult:
        run = await self._run()
        await self._checkpoint("intelligence.cancelled")
        await self._state.store.terminal(run, "cancelled")
        return IntelligenceLoopResult(
            state="cancelled", job_id=str(run.job_id), trace_id=run.trace_context.trace_id
        )

    @activity.defn(name="salience.intelligence.fail")
    async def fail(self, reason: str, code: str | None = None) -> IntelligenceLoopResult:
        """Record the run failed, with why, after a stage failed for good. `code` is there when it is known what kind of
        failure it was."""
        run = await self._run()
        output: dict[str, object] = {"denial_reason": reason, **({"failure_code": code} if code else {})}
        await self._state.store.complete_with_output(run, status="failed", output=output)
        return IntelligenceLoopResult(
            state="failed", job_id=str(run.job_id), trace_id=run.trace_context.trace_id, denial_reason=reason
        )


@workflow.defn(name=INTELLIGENCE_WORKFLOW_TYPE)
class IntelligenceLoopWorkflow:
    def __init__(self) -> None:
        self._cancellation_requested = False
        self._stops_stage_in_progress = False
        self._stage: asyncio.Task[dict[str, Any]] | None = None

    @workflow.signal
    def request_cancellation(self) -> None:
        if self._cancellation_requested:
            return
        self._cancellation_requested = True
        if self._stops_stage_in_progress and self._stage is not None:
            self._stage.cancel()

    async def _run_stage(self, name: str, argument: Any, **timeouts: int) -> dict[str, Any]:
        """Run one stage. Raises _Stopped if it did not finish because the run was asked to stop."""
        # A stopped stage is waited for until it has really ended, so the run is not over while it still works.
        stage = asyncio.create_task(
            _execute_stage(name, argument, wait_until_cancelled=self._stops_stage_in_progress, **timeouts)
        )
        self._stage = stage
        try:
            return await stage
        except (ActivityError, asyncio.CancelledError) as error:
            if self._stops_stage_in_progress and self._cancellation_requested:
                raise _Stopped from error
            raise
        finally:
            self._stage = None

    @workflow.run
    async def run(self, request: IntelligenceLoopRequest) -> IntelligenceLoopResult:
        payload: dict[str, Any] = {"niche": request.niche}
        self._stops_stage_in_progress = workflow.patched(RESEARCH_STOP_PATCH)
        try:
            for activity_name, argument in (
                ("salience.intelligence.fetch", request),
                ("salience.intelligence.normalize", payload),
                ("salience.intelligence.rank", payload),
                ("salience.intelligence.strategy", payload),
                ("salience.intelligence.queue", payload),
                ("salience.intelligence.packages", payload),
                ("salience.intelligence.claims", payload),
                ("salience.intelligence.brief", payload),
            ):
                if self._cancellation_requested:
                    # Cancelled below, as when the last stage has run.
                    break
                if activity_name == "salience.intelligence.fetch":
                    if request.video_intent is not None:
                        # It chose a longer time for a video's fetch. Every fetch has that now, but earlier runs
                        # recorded this call, and replaying them needs it.
                        workflow.patched("structured-rss-fetch-time-budget-v1")
                    payload = await self._run_stage(
                        activity_name,
                        argument,
                        timeout_seconds=FETCH_TIMEOUT_SECONDS,
                        heartbeat_timeout_seconds=FETCH_HEARTBEAT_TIMEOUT_SECONDS,
                    )
                    if not payload["observations"] and not self._cancellation_requested:
                        denial_reason = _nothing_fetched_reason(request, payload)
                        # A video run left with no source was always refused, so only a standard run asks.
                        if denial_reason is not None and (
                            request.video_intent is not None or workflow.patched(RELEVANCE_REFUSAL_PATCH)
                        ):
                            payload["denial_reason"] = denial_reason
                            break
                elif (
                    activity_name == "salience.intelligence.claims"
                    and payload.get("research_relevance")
                    and workflow.patched(PROVEN_CLAIMS_PATCH)
                ):
                    payload = await self._run_stage(
                        "salience.intelligence.prove",
                        payload,
                        timeout_seconds=PROVE_TIMEOUT_SECONDS,
                        heartbeat_timeout_seconds=FETCH_HEARTBEAT_TIMEOUT_SECONDS,
                    )
                else:
                    payload = await self._run_stage(activity_name, payload)
                    if activity_name in {"salience.intelligence.queue", "salience.intelligence.packages"} and payload.get("denial_reason"):
                        break
        except _Stopped:
            pass  # Cancelled below, as when it is asked between two stages.
        except ActivityError as error:
            if is_cancelled_exception(error) or not workflow.patched(FAILURE_RECORDED_PATCH):
                raise
            # A stage failed for good: the run ends failed, saying why, instead of staying "running".
            try:
                failed: IntelligenceLoopResult = await workflow.execute_activity(
                    "salience.intelligence.fail",
                    args=[_failure_reason(error), _failure_code(error)],
                    start_to_close_timeout=timedelta(seconds=10),
                    # No job row: there is nothing to record on, however often it is tried.
                    retry_policy=RetryPolicy(non_retryable_error_types=["KeyError"]),
                )
                return failed
            except ActivityError:
                # The failure cannot be recorded (the legacy lane refuses; a run may have no job row), so the run
                # fails as it did before.
                raise error
        if self._cancellation_requested:
            cancelled: IntelligenceLoopResult = await workflow.execute_activity(
                "salience.intelligence.cancel",
                start_to_close_timeout=timedelta(seconds=5),
            )
            return cancelled
        completed: IntelligenceLoopResult = await workflow.execute_activity(
            "salience.intelligence.complete",
            payload,
            start_to_close_timeout=timedelta(seconds=10),
        )
        return completed


class _Stopped(Exception):
    """The run was asked to stop, and the stage in progress ended without a result."""


async def _execute_stage(
    name: str,
    argument: Any,
    *,
    timeout_seconds: int = 10,
    heartbeat_timeout_seconds: int | None = None,
    wait_until_cancelled: bool = False,
) -> dict[str, Any]:
    payload: dict[str, Any] = await workflow.execute_activity(
        name,
        argument,
        start_to_close_timeout=timedelta(seconds=timeout_seconds),
        heartbeat_timeout=(
            timedelta(seconds=heartbeat_timeout_seconds) if heartbeat_timeout_seconds is not None else None
        ),
        retry_policy=RetryPolicy(
            initial_interval=timedelta(milliseconds=100),
            maximum_interval=timedelta(seconds=1),
            maximum_attempts=MAX_INTELLIGENCE_ATTEMPTS,
        ),
        cancellation_type=(
            workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED
            if wait_until_cancelled
            else workflow.ActivityCancellationType.TRY_CANCEL
        ),
    )
    return payload


def _workflow_id(info: activity.Info) -> str:
    """The workflow that an activity works for. Every activity here is started by one."""
    if info.workflow_id is None:
        raise KeyError("This activity was not started by a workflow, so it has no job.")
    return info.workflow_id


async def _end_if_asked_to_stop() -> None:
    """End this activity if its run was asked to stop.

    That reaches a working activity only with a later heartbeat, so one that is about to store something asks.
    Outside an activity there is nobody to ask.
    """
    if not activity.in_activity():
        return
    info = activity.info()
    run = activity.client().get_workflow_handle(_workflow_id(info), run_id=info.workflow_run_id)
    for pending in (await run.describe()).raw_description.pending_activities:
        if (
            pending.activity_id == info.activity_id
            and pending.state == PendingActivityState.PENDING_ACTIVITY_STATE_CANCEL_REQUESTED
        ):
            raise ApplicationError(
                "the run was asked to stop", non_retryable=True, category=ApplicationErrorCategory.BENIGN
            )


@contextmanager
def _heartbeating() -> Iterator[None]:
    """Tell Temporal every few seconds that this activity is still going, until the block ends in any way.

    The beats come from the worker's own event loop, so they stop with a worker that dies or hangs, and the
    activity is then retried on another. Outside an activity there is nobody to tell.
    """
    if not activity.in_activity():
        yield
        return

    async def beat() -> None:
        while True:
            activity.heartbeat()
            await asyncio.sleep(FETCH_HEARTBEAT_SECONDS)

    beating = asyncio.create_task(beat())
    try:
        yield
    finally:
        beating.cancel()


def build_intelligence_worker(
    client: Any, *, task_queue: str, state: IntelligenceWorkflowState
) -> Worker:
    activities = IntelligenceActivities(state)
    return Worker(
        client,
        task_queue=task_queue,
        max_heartbeat_throttle_interval=HEARTBEAT_THROTTLE,
        interceptors=[PlainFailures()],
        workflows=[IntelligenceLoopWorkflow],
        activities=[
            activities.fetch,
            activities.normalize,
            activities.rank,
            activities.strategy,
            activities.queue,
            activities.complete,
            activities.cancel,
            activities.fail,
            activities.packages,
            activities.claims,
            activities.prove,
            activities.brief,
        ],
    )


def merge_claim_status(stored: str, computed: str) -> str:
    """A person's rejection is final; then a contradiction from either side wins; otherwise a
    verification from either side holds."""
    if "rejected" in (stored, computed):
        return "rejected"
    if "contradicted" in (stored, computed):
        return "contradicted"
    if "verified" in (stored, computed):
        return "verified"
    return "unverified"


async def reconcile_claim_status(
    repository: IntelligenceRepository, claim_id: str, computed: str, computed_confidence: float
) -> tuple[str, float]:
    """Merge a freshly computed claim status into the stored row (see merge_claim_status)."""
    stored, confidence = await repository.claim_status(claim_id)
    merged = merge_claim_status(stored, computed)
    if merged == "rejected":
        # Only a person's decision stores a rejection. Recomputation never writes over one.
        return "rejected", confidence
    if merged == "contradicted":
        if (stored, confidence) != ("contradicted", 0.0):
            await repository.update_claim_status(claim_id, "contradicted", 0.0)
        return "contradicted", 0.0
    if merged == "verified" and computed == "verified" and stored == "unverified":
        await repository.update_claim_status(claim_id, "verified", computed_confidence)
        return "verified", computed_confidence
    return merged, confidence


def _enough_claims(seconds: int | None) -> int:
    """A video tells about one claim in 10 seconds, and some of them will not do. Without a length the most there can be."""
    return 12 if seconds is None else min(12, 3 + -(-seconds // 10))


def _video_intent(payload: dict[str, Any]) -> VideoIntent | None:
    intent = payload.get("video_intent")
    return VideoIntent.model_validate(intent) if intent is not None else None


def _own_topic(payload: dict[str, Any]) -> str:
    """What the brief is about. The opportunity is named after a source's headline, which nobody checked, so a run on
    judged sources takes the goal's own topic. The offline source has no headlines."""
    return str(payload["niche"] if payload.get("research_relevance") else payload["selected_opportunity"]["topic"])


def _found_source(observation: dict[str, Any]) -> FoundSource:
    """A source about the topic as the feed gave it, to read its article."""
    summary, published_at = observation["content"].get("summary"), observation.get("published_at")
    return FoundSource(
        address=observation["canonical_url"],
        title=observation.get("title") or "",
        feed_text=summary if isinstance(summary, str) else "",
        published_at=datetime.fromisoformat(published_at) if published_at else None,
    )


def _reading(proven: Proven, *, from_pages: bool) -> dict[str, Any]:
    """What was read of the articles about the topic, and what was not and why, for a person to look at."""
    states = Counter(article.state for article in proven.articles)
    return {
        "has_judge": True,
        "from_pages": from_pages,
        **{state: states[state] for state in ("read", "headline_only", "not_read")},
        "reasons": dict(Counter(article.reason for article in proven.articles if article.reason)),
        "articles": [
            {
                "title": article.title,
                "publisher": article.publisher,
                "address": article.address,
                "state": article.state,
                "reason": article.reason,
            }
            for article in proven.articles
        ],
        "copies": proven.copies,
        "not_considered": proven.not_considered,
        "not_judged": proven.not_judged,
        "already_turned_down": proven.already_turned_down,
        "not_compared": proven.not_compared,
        "partly_compared": sum(claim.partly_compared for claim in proven.claims),
    }


def _source_from_finding(finding: dict[str, Any], niche: str) -> FetchedSource:
    content = dict(finding["content"])
    source_uri = str(finding["source_uri"])
    provenance = dict(finding.get("provenance", {}))
    published_at = provenance.pop("published_at", None)
    raw_payload = json.dumps(content, sort_keys=True).encode()
    features = {
        name: value for name, value in dict(content.get("features", {})).items()
        if isinstance(value, int | float) and not isinstance(value, bool)
    }
    if provenance.get("source_kind") == "fixture":
        features = {
            "freshness": 0.8, "velocity": 0.4, "niche_relevance": 0.8,
            "audience_relevance": 0.7, "saturation": 0.2, "novelty": 0.4,
            "confidence": 0.6, "risk": 0.1, **features,
        }
    return FetchedSource(
        source_id=str(provenance.get("source_id", "fixture_research")),
        source_version=str(provenance.get("source_version", "1.0.0")),
        source_type=str(provenance.get("connector", "fixture")),
        resource_identity=str(finding.get("source_identity") or source_uri),
        canonical_url=source_uri,
        raw_identity=str(finding.get("source_identity") or source_uri),
        raw_hash=hashlib.sha256(raw_payload).hexdigest(),
        fetched_at=datetime.fromisoformat(finding["fetched_at"]) if finding.get("fetched_at") else datetime.now(UTC),
        published_at=datetime.fromisoformat(published_at) if published_at else None,
        title=str(content.get("title") or f"{niche} audience research"),
        content=content,
        raw_payload=raw_payload,
        features=features,
        rate_limit={},
        trust_level="untrusted_external",
        provenance={
            "source_uri": source_uri,
            "agent_result": "ResearchResult@v1",
            **provenance,
        },
    )


def _source_from_observation(observation: dict[str, Any]) -> FetchedSource:
    raw_payload = json.dumps(observation["content"], sort_keys=True).encode()
    return FetchedSource(
        source_id=observation["source_id"],
        source_version="1.0.0",
        source_type="canonical",
        resource_identity=observation["resource_identity"],
        canonical_url=observation["canonical_url"],
        raw_identity=observation["resource_identity"],
        raw_hash=observation["raw_hash"],
        fetched_at=datetime.now(UTC),
        published_at=None,
        title=observation.get("title"),
        content=observation["content"],
        raw_payload=raw_payload,
        features=observation["features"],
        rate_limit={},
        trust_level="untrusted_external",
        provenance={},
    )


def _stage_run_id(run: CanonicalRun, stage: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"salience:intelligence:{run.job_id}:{stage}"))


def _hash(value: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _result_payload(result: IntelligenceLoopResult) -> dict[str, object]:
    return {
        "state": result.state,
        **({"denial_reason": result.denial_reason} if result.denial_reason else {}),
        "lead_agent_run_id": result.lead_agent_run_id,
        "research_agent_run_id": result.research_agent_run_id,
        "strategy_agent_run_id": result.strategy_agent_run_id,
        "strategy_version_id": result.strategy_version_id,
        "opportunity_ids": list(result.opportunity_ids),
        "queue_entry_id": result.queue_entry_id,
        "selected_package_id": result.selected_package_id,
        "content_brief_id": result.content_brief_id,
        "claim_ids": list(result.claim_ids),
        **(
            {"research_plan_status": result.research_plan_status}
            if result.research_plan_status is not None
            else {}
        ),
        **({"research_relevance": result.research_relevance} if result.research_relevance is not None else {}),
        **({"research_reading": result.research_reading} if result.research_reading is not None else {}),
    }


def _failure_reason(error: BaseException) -> str:
    """Why a stage failed, for a person. A stage Temporal gave up waiting for took too long, unless it was the heartbeats
    that stopped: then its worker is gone or stuck, however little time had passed.

    Otherwise it is what `PlainFailures` made of what the stage raised. A failure that came past it, as from an older
    worker, says nothing of its own."""
    cause: BaseException | None = error
    raised: list[str | None] = []
    while cause is not None:
        if isinstance(cause, StageTimeoutError):
            return STOPPED_RESPONDING if cause.type == TimeoutType.HEARTBEAT else TOOK_TOO_LONG
        if isinstance(cause, ApplicationError):
            if tuple(cause.details) == (_TOLD,):
                return cause.message
            raised.append(cause.type)
        cause = cause.__cause__
    return TOOK_TOO_LONG if "TimeoutError" in raised else "The research step stopped with an error. It is in the worker's log."


_TOLD = "written for a person"


class PlainFailures(Interceptor):
    """Every failure of a research step leaves the worker as words for a person. The kind stays, since what is not tried
    again goes by it. What the error said itself goes nowhere, not even into Temporal's history or the log."""

    def intercept_activity(self, next: ActivityInboundInterceptor) -> ActivityInboundInterceptor:
        return _PlainFailure(next)


class _PlainFailure(ActivityInboundInterceptor):
    async def execute_activity(self, input: ExecuteActivityInput) -> Any:
        try:
            return await self.next.execute_activity(input)
        except ApplicationError:
            raise
        except Exception as error:
            _, _, name = activity.info().activity_type.partition("salience.intelligence.")
            if not name:
                raise
            told = _as_told(error, name)
        raise told


def _as_told(error: Exception, name: str) -> ApplicationError:
    written = ours(error)
    if written is not None:
        logger.warning("%s ended: %s", name, kind_and_place(error))
        return ApplicationError(str(written), _TOLD, type=type(written).__name__)
    says = stopped("research step", error, logger.getChild(name))
    if any(isinstance(one, TimeoutError) for one in chain(error)):
        says = TOOK_TOO_LONG
    return ApplicationError(says, _TOLD, type=type(error).__name__)


def _failure_code(error: BaseException) -> str | None:
    """What kind of failure it was, when the step raised one that says so."""
    raised: list[str] = []
    cause: BaseException | None = error
    while cause is not None:
        if isinstance(cause, ApplicationError) and cause.type:
            raised.append(cause.type)
        cause = cause.__cause__
    return feed_failure_code(raised)


def _research_plan_status(payload: dict[str, Any]) -> str | None:
    """The status of the research plan a video run's fetch recorded; None for a standard run."""
    plan = payload.get("research_plan")
    status = plan.get("status") if isinstance(plan, dict) else None
    return status if isinstance(status, str) else None


def _nothing_fetched_reason(request: IntelligenceLoopRequest, payload: dict[str, Any]) -> str | None:
    """Why a run whose fetch kept no source is refused; None when a standard run goes on as it always has.

    A payload recorded before sources were checked has no `research_relevance`, and gets the reason it had then.
    """
    relevance = payload.get("research_relevance")
    if relevance is None:
        return "video_research_no_findings" if request.video_intent is not None else None
    return relevance_refusal(relevance.get("outcome"))


def relevance_refusal(outcome: object) -> str:
    """The code a run left with no source is refused with, by the outcome of checking them. An outcome that cannot
    be read shows no source was checked."""
    return "research_none_about_topic" if outcome == "none_about_topic" else "research_relevance_not_checked"
