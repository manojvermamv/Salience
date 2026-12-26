
from salience.intelligence.claims import ClaimEvidence, ClaimVerifier
from salience.intelligence.contracts import ClaimInput


def test_conflicting_external_evidence_is_prohibited_from_verified_brief_claims() -> None:
    result = ClaimVerifier().link(
        ClaimInput("conflict", "The external claim is true."),
        [
            ClaimEvidence("support", "supporting", "verified", "untrusted_external"),
            ClaimEvidence("conflict", "contradicting", "verified", "untrusted_external"),
        ],
    )

    assert result.claim.verification_status == "contradicted"
