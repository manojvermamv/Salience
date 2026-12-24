from collections.abc import Mapping

from salience.base.contracts import ApproverKind, Gate, GoalSpec, Mode, Stage


def last_stage(mode: Mode) -> Stage:
    if mode == "research_only":
        return "research"
    if mode == "draft":
        return "creative"
    return "publication"


def approver_for(mode: Mode, gate: Gate, overrides: Mapping[Gate, str]) -> ApproverKind | None:
    if mode == "research_only":
        return None
    if mode == "approval":
        return "person"
    if mode == "draft" and gate == "publish":
        return None
    return "person" if overrides.get(gate) == "person" else "auto"


def publish_block_reason(spec: GoalSpec) -> str | None:
    if spec.places and spec.mode not in ("research_only", "draft"):
        return None  # Whether each place is there and allowed is known where the places are.
    if spec.publish is None and not spec.places:
        return "No publishing account is set on this goal."
    if spec.mode in ("research_only", "draft"):
        return "This goal's mode does not publish."
    if spec.mode == "sandbox_publish" and spec.publish is not None and not spec.publish.sandbox:
        return "Sandbox mode only publishes to a sandbox account."
    return None
