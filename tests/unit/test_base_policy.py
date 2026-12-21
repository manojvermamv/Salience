import pytest
from pydantic import ValidationError

from salience.base.contracts import Actor, GoalSpec, PublishTarget, subject_digest
from salience.base.policy import approver_for, last_stage, publish_block_reason

BASE = {"workspace_id": "w", "content_program_id": "p", "niche": "cats"}
TARGET = PublishTarget(publisher_account_id="a", budget_id="b")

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
    assert GoalSpec(**BASE, max_cycle_spend_micros=1, creative_budget_id="c").creative_budget_id == "c"


def test_default_mode_is_draft():
    assert GoalSpec(**BASE).mode == "draft"


def test_subject_digest_ignores_key_order():
    assert subject_digest({"a": 1, "b": 2}) == subject_digest({"b": 2, "a": 1})
    assert subject_digest({"a": 1}) != subject_digest({"a": 2})


def test_publish_block_reasons():
    assert publish_block_reason(GoalSpec(**BASE, mode="autonomous")) == "No publishing account is set on this goal."
    assert publish_block_reason(GoalSpec(**BASE, mode="draft", publish=TARGET)) == "This goal's mode does not publish."
    assert publish_block_reason(GoalSpec(**BASE, mode="research_only", publish=TARGET)) == "This goal's mode does not publish."
    live = PublishTarget(publisher_account_id="a", budget_id="b", sandbox=False)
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
