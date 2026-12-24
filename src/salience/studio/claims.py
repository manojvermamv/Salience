"""The checked claims of a video's brief, as the maker may say them."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from salience.intelligence.claims import checked_by_person, claim_source, usable_status
from salience.studio.bench import Held
from salience.studio.own_words import LONGEST_LINE, BriefClaim, brief_claim
from salience.studio.production import Production
from salience.studio.sites import as_said


class _Briefs(Protocol):
    """The two questions that are asked of the intelligence repository."""

    async def exact_content_brief(self, *, brief_id: str, workspace_id: str, program_id: str) -> dict[str, Any]: ...

    async def claims_by_ids(
        self, *, workspace_id: str, program_id: str, claim_ids: list[str]
    ) -> list[dict[str, Any]]: ...


class StoredClaims:
    """Reads them anew each time, so a claim is not said any more that was turned down since, or that a later cycle
    could not fully check and no person kept."""

    def __init__(self, briefs: _Briefs) -> None:
        self._briefs = briefs

    async def of(self, video: Production) -> tuple[BriefClaim, ...]:
        where = {"workspace_id": video.workspace_id, "program_id": video.content_program_id}
        try:
            brief = await self._briefs.exact_content_brief(brief_id=video.brief_id, **where)
        except KeyError:
            raise Held("The brief of this video is not in its program any more.") from None
        claim_ids = [str(claim_id) for claim_id in brief["claim_ids"]]
        found = {claim["id"]: claim for claim in await self._briefs.claims_by_ids(claim_ids=claim_ids, **where)}
        return tuple(
            _told(claim_id, found[claim_id], video.intent.language)
            for claim_id in claim_ids
            if claim_id in found
            and _may_be_told(found[claim_id])
            and 0 < len(found[claim_id]["text"].strip()) <= LONGEST_LINE
        )


def _may_be_told(claim: Mapping[str, Any]) -> bool:
    """By the rule for briefs, and what nobody compared with other sources only when a person kept it."""
    provenance = claim.get("provenance")
    if usable_status(claim["verification_status"], provenance) != "verified":
        return False
    return _is_compared(provenance) or (
        isinstance(provenance, dict) and checked_by_person(provenance.get("reviewed_by"))
    )


def _is_compared(provenance: object) -> bool:
    proof = provenance.get("proof") if isinstance(provenance, dict) else None
    return not (isinstance(proof, dict) and proof.get("label") == "not_checked")


def _told(claim_id: str, claim: Mapping[str, Any], language: str) -> BriefClaim:
    """A claim that independent sources confirm is told without a source, and so is one whose proof names nobody or
    cannot be read: a person let those through. One that sources disagree about is told as such."""
    provenance = claim.get("provenance")
    proof = provenance.get("proof") if isinstance(provenance, dict) else None
    label, said_by = (proof.get("label"), proof.get("said_by")) if isinstance(proof, dict) else (None, None)
    # Worked out now and in this language: what was noted when the claim was found can be out of date.
    told = claim_source(provenance, language) if isinstance(provenance, dict) else {}
    is_named = isinstance(said_by, str)  # `None` is nobody's name
    name = " ".join(told.get("said_by", "").split())[:200] if is_named else ""
    spoken = as_said(name, language)
    return brief_claim(
        claim_id,
        claim["text"],
        language,
        said_by=spoken,
        said_at=name if name != spoken else "",
        said_when=told.get("said_when", "")[:60],
        is_disputed=label == "disputed",
        blames=isinstance(proof, dict) and proof.get("blames") is True,
        is_compared=_is_compared(provenance),
    )
