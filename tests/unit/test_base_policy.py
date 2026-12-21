import pytest
from pydantic import ValidationError

from salience.base.contracts import Actor, GoalSpec, PublishTarget, subject_digest
from salience.base.policy import approver_for, last_stage, publish_block_reason

WS = "00000000-0000-4000-8000-000000000001"
PROG = "00000000-0000-4000-8000-000000000002"
BUDGET = "00000000-0000-4000-8000-000000000003"
ACCT = "00000000-0000-4000-8000-000000000004"
BASE = {"workspace_id": WS, "content_program_id": PROG, "niche": "cats"}
TARGET = PublishTarget(publisher_account_id=ACCT, budget_id=BUDGET)

TABLE = {
    "research_only": (None, None, None),
    "draft": ("auto", "auto", None),
    "approval": ("person", "person", "person"),
    "sandbox_publish": ("auto", "auto", "auto"),
    "autonomous": ("auto", "auto", "auto"),
}


@pytest.mark.parametrize("mode", list(TABLE))
@pytest.mark.parametrize("index,gate", [(0, "evidence"), (1, "create"), (2, "publish")])
def test_approver_table(mode, index, gate):
    assert approver_for(mode, gate, {}) == TABLE[mode][index]


@pytest.mark.parametrize(
    "mode,stage",
    [
        ("research_only", "research"),
        ("draft", "creative"),
        ("approval", "publication"),
        ("sandbox_publish", "publication"),
        ("autonomous", "publication"),
    ],
)
def test_last_stage(mode, stage):
    assert last_stage(mode) == stage


def test_override_tightens_only_that_gate():
    overrides = {"create": "person"}
    assert approver_for("autonomous", "create", overrides) == "person"
    assert approver_for("autonomous", "evidence", overrides) == "auto"


def test_override_cannot_loosen():
    with pytest.raises(ValidationError):
        GoalSpec(**BASE, overrides={"create": "auto"})


def test_spend_requires_budget():
    with pytest.raises(ValidationError):
        GoalSpec(**BASE, max_cycle_spend_micros=1)
    assert GoalSpec(**BASE, max_cycle_spend_micros=1, creative_budget_id=BUDGET).creative_budget_id == BUDGET


@pytest.mark.parametrize(
    "bad",
    [
        {"workspace_id": "w"},
        {"content_program_id": "opp-1"},
        {"max_cycle_spend_micros": 1, "creative_budget_id": "b"},
    ],
)
def test_goal_ids_must_be_uuid_strings(bad):
    with pytest.raises(ValidationError):
        GoalSpec(**{**BASE, **bad})
    with pytest.raises(ValidationError):
        PublishTarget(publisher_account_id="a", budget_id=BUDGET)
    with pytest.raises(ValidationError):
        PublishTarget(publisher_account_id=ACCT, budget_id="b")
    assert isinstance(GoalSpec(**BASE).workspace_id, str)


def test_default_mode_is_draft():
    assert GoalSpec(**BASE).mode == "draft"


def test_subject_digest_ignores_key_order():
    assert subject_digest({"a": 1, "b": 2}) == subject_digest({"b": 2, "a": 1})
    assert subject_digest({"a": 1}) != subject_digest({"a": 2})


def test_publish_block_reasons():
    assert publish_block_reason(GoalSpec(**BASE, mode="autonomous")) == "No publishing account is set on this goal."
    assert publish_block_reason(GoalSpec(**BASE, mode="draft", publish=TARGET)) == "This goal's mode does not publish."
    assert publish_block_reason(GoalSpec(**BASE, mode="research_only", publish=TARGET)) == "This goal's mode does not publish."
    live = PublishTarget(publisher_account_id=ACCT, budget_id=BUDGET, sandbox=False)
    assert (
        publish_block_reason(GoalSpec(**BASE, mode="sandbox_publish", publish=live))
        == "Sandbox mode only publishes to a sandbox account."
    )
    assert publish_block_reason(GoalSpec(**BASE, mode="sandbox_publish", publish=TARGET)) is None
    assert publish_block_reason(GoalSpec(**BASE, mode="approval", publish=TARGET)) is None


def test_actor_labels():
    assert Actor("reviewer", "ana").label == "reviewer:ana"
    assert Actor("owner").label == "owner"
    assert Actor("rule", "r").label == "rule:r"
    assert Actor("ai", "m").label == "ai:m"
    assert Actor("owner").is_person and Actor("reviewer", "a").is_person
    assert not Actor("rule", "r").is_person


def test_goal_ids_are_stored_in_canonical_form():
    spec = GoalSpec(**{**BASE, "workspace_id": WS.upper()})
    assert spec.workspace_id == WS
    assert PublishTarget(publisher_account_id=ACCT.replace("-", ""), budget_id=BUDGET).publisher_account_id == ACCT
