"""The checked claims of a video's brief, as the maker may say them."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from salience.intelligence.claims import claim_source, is_disputed, why_not_said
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
        if video.is_story:
            return ()  # it has no brief
        claim_ids, found = await self._of_brief(video)
        return tuple(
            as_told(claim_id, found[claim_id], video.intent.language)
            for claim_id in claim_ids
            if claim_id in found
            and why_not_said(found[claim_id]["verification_status"], found[claim_id].get("provenance")) is None
            and 0 < len(found[claim_id]["text"].strip()) <= LONGEST_LINE
        )

    async def under(self, video: Production) -> dict[str, dict[str, Any]]:
        used = video.claim_ids
        if video.is_story:
            return {}
        return {claim_id: claim for claim_id, claim in (await self._of_brief(video))[1].items() if claim_id in used}

    async def _of_brief(self, video: Production) -> tuple[list[str], dict[str, dict[str, Any]]]:
        where = {"workspace_id": video.workspace_id, "program_id": video.content_program_id}
        try:
            brief = await self._briefs.exact_content_brief(brief_id=video.brief_id, **where)
        except KeyError:
            raise Held("The brief of this video is not in its program any more.") from None
        claim_ids = [str(claim_id) for claim_id in brief["claim_ids"]]
        found = await self._briefs.claims_by_ids(claim_ids=claim_ids, **where)
        return claim_ids, {claim["id"]: claim for claim in found}


def _is_compared(provenance: object) -> bool:
    proof = provenance.get("proof") if isinstance(provenance, dict) else None
    return not (isinstance(proof, dict) and proof.get("label") == "not_checked")


def as_told(claim_id: str, claim: Mapping[str, Any], language: str) -> BriefClaim:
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
        is_disputed=is_disputed(claim["verification_status"], label),
        blames=isinstance(proof, dict) and proof.get("blames") is True,
        is_compared=_is_compared(provenance),
    )
