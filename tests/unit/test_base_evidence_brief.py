import hashlib

import pytest

from salience.intelligence.briefs import ContentBriefAssembler
from salience.intelligence.contracts import ClaimInput, OpportunityInput, PackageInput
from salience.workflows.intelligence_sources import merge_claim_status

PACKAGE = PackageInput(
    diversity_fingerprint="fp",
    content={
        "target_audience": "gardeners",
        "audience_problem_or_desire": "plan the season",
        "promise": "a checklist",
        "format": "live_action_style",
        "opening_visual_concept": "hands in soil",
        "risk_notes": [],
    },
)
OPPORTUNITY = OpportunityInput(
    fingerprint="o", topic="Garden trends", score=70, signal_ids=[], explanation="test"
)


def _create(claims):
    return ContentBriefAssembler().create(
        program_id="prog",
        opportunity_id="opp",
        opportunity=OPPORTUNITY,
        package_id="pkg",
        package=PACKAGE,
        strategy_version_id=None,
        claims=claims,
    )


def _claim(status):
    return ClaimInput(fingerprint="f", text="a claim", verification_status=status)


def _sha(text):
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def test_brief_key_without_verified_claims_is_unchanged():
    brief = _create([("c1", _claim("unverified"))])
    assert brief.brief_key == _sha("prog:opp:pkg")
    assert "supersedes_brief_key" not in brief.provenance


def test_brief_key_with_verified_claims_differs_and_supersedes():
    base = _sha("prog:opp:pkg")
    brief = _create([("c2", _claim("verified")), ("c1", _claim("verified"))])
    assert brief.brief_key == _sha("prog:opp:pkg:c1,c2")
    assert brief.brief_key != base
    assert len(brief.brief_key) == 32
    assert brief.provenance["supersedes_brief_key"] == base


def test_brief_key_ignores_claim_order():
    a = _create([("c1", _claim("verified")), ("c2", _claim("verified"))])
    b = _create([("c2", _claim("verified")), ("c1", _claim("verified"))])
    assert a.brief_key == b.brief_key


@pytest.mark.parametrize(
    "stored,computed,merged",
    [
        ("verified", "contradicted", "contradicted"),
        ("unverified", "contradicted", "contradicted"),
        ("contradicted", "contradicted", "contradicted"),
        ("verified", "unverified", "verified"),
        ("unverified", "verified", "verified"),
        ("verified", "verified", "verified"),
        ("contradicted", "verified", "contradicted"),
        ("unverified", "unverified", "unverified"),
        ("contradicted", "unverified", "contradicted"),
    ],
)
def test_merge_claim_status(stored, computed, merged):
    assert merge_claim_status(stored, computed) == merged
