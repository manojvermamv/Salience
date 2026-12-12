"""Deterministic native creative-specialist runtimes for Phase 7-8."""

from __future__ import annotations

from typing import Any

from salience.agents.execution import AgentExecutionContext, AgentInvocation, AgentRuntime
from salience.creative.contracts import CREATIVE_CAPABILITIES


class WriterAgentRuntime:
    async def invoke(
        self, invocation: AgentInvocation, context: AgentExecutionContext
    ) -> dict[str, Any]:
        brief_id = invocation.input["brief_id"]
        duration = invocation.input["target_duration_seconds"]
        hook_duration = max(1, duration // 4)
        cta_duration = max(1, duration // 4)
        body_duration = duration - hook_duration - cta_duration
        topic = _topic(invocation.input)
        claims = invocation.input.get("supported_claims")
        if claims:
            statements = list(dict.fromkeys(claim["text"].strip() for claim in claims if claim["text"].strip()))
            hook = f"What should you know about {topic}?"
            body = " ".join(statements)
            cta = f"Save this {topic} guide for later."
        else:
            hook = "Start with the evidence-linked practical question."
            body = "Explain the approved claim with its linked evidence."
            cta = "Save the evidence-linked checklist for later."
        return {
            "contract_version": "ScriptVersion@v1",
            "brief_id": brief_id,
            "content_program_id": invocation.input["content_program_id"],
            "status": "draft",
            "target_format": invocation.input["target_format"],
            "target_duration_seconds": duration,
            "claim_ids": ([claim["id"] for claim in claims] if claims is not None
                          else list(invocation.input["claim_ids"])),
            "evidence_ids": (sorted({item for claim in claims for item in claim["evidence_ids"]})
                             if claims is not None else list(invocation.input["evidence_ids"])),
            "sections": [
                {
                    "kind": "hook",
                    "text": hook,
                    "duration_seconds": hook_duration,
                },
                {
                    "kind": "body",
                    "text": body,
                    "duration_seconds": body_duration,
                },
                {
                    "kind": "cta",
                    "text": cta,
                    "duration_seconds": cta_duration,
                },
            ],
        }


class CreativeDirectorAgentRuntime:
    async def invoke(
        self, invocation: AgentInvocation, context: AgentExecutionContext
    ) -> dict[str, Any]:
        shots = []
        start = 0
        topic = _topic(invocation.input)
        for index, section in enumerate(invocation.input.get("sections", ()), start=1):
            end = start + section["duration_seconds"]
            visual, camera = {
                "hook": ("Introduce the subject in its everyday setting", "Slow push-in from a medium shot"),
                "body": ("Show a close-up demonstration of the evidence-linked detail", "Track across the detail"),
                "cta": ("Return to the full subject and hold for the recap", "Pull back to a steady wide shot"),
            }[section["kind"]]
            shots.append({
                "sequence_no": index, "narration_reference": f"script.section.{index}",
                "narration": section["text"], "start_seconds": start, "end_seconds": end,
                "visual_direction": f"{topic}. {visual}.", "camera_direction": camera,
            })
            start = end
        return {
            "contract_version": "CreativePlan@v1",
            "brief_id": invocation.input["brief_id"],
            "script_id": invocation.input["script_id"],
            "provider_id": None,
            "shots": shots or [
                {
                    "sequence_no": 1,
                    "narration_reference": "script.section.1",
                    "visual_direction": "clear illustrative visual",
                    "camera_direction": "steady medium shot",
                }
            ],
            "capability_requests": [
                {
                    "capability": "text_to_video",
                    "expected_modality": "video",
                    "selection_criteria": ["policy", "rights", "budget", "technical_validation"],
                }
            ],
        }


def _topic(data: dict[str, Any]) -> str:
    content = data.get("brief_content", {})
    for key in ("topic", "niche", "title"):
        value = content.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:160]
    return "this topic"


class ProductionAgentRuntime:
    _maximum_variants = 3

    async def invoke(
        self, invocation: AgentInvocation, context: AgentExecutionContext
    ) -> dict[str, Any]:
        capability = invocation.input["capability"]
        if capability not in CREATIVE_CAPABILITIES:
            raise ValueError(f"unsupported creative capability: {capability}")
        requested_variants = min(invocation.input["max_variants"], self._maximum_variants)
        return {
            "contract_version": "ProductionPlan@v1",
            "brief_id": invocation.input["brief_id"],
            "script_id": invocation.input["script_id"],
            "capability": capability,
            "requested_variants": requested_variants,
            "selection_criteria": [
                "rights_authorized",
                "policy_authorized",
                "budget_reserved",
                "technical_validation",
            ],
            "external_effect": "workflow_activity_required",
        }


class VerifierAgentRuntime:
    async def invoke(
        self, invocation: AgentInvocation, context: AgentExecutionContext
    ) -> dict[str, Any]:
        return {
            "contract_version": "CreativeVerificationAdvisory@v1",
            "subject_id": invocation.input["subject_id"],
            "subject_type": invocation.input["subject_type"],
            "advisory_only": True,
            "findings": [],
            "deterministic_gate_required": True,
        }


def fixture_creative_runtimes() -> dict[str, AgentRuntime]:
    return {
        "writer_agent": WriterAgentRuntime(),
        "creative_director_agent": CreativeDirectorAgentRuntime(),
        "production_agent": ProductionAgentRuntime(),
        "verifier_agent": VerifierAgentRuntime(),
    }
