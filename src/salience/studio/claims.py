"""The checked claims of a video's brief, as the maker may say them."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from salience.studio.bench import Held
from salience.studio.production import Production
from salience.studio.writing import ScriptClaim

_LONGEST = 600  # what a line can hold


class _Briefs(Protocol):
    """The two questions that are asked of the intelligence repository."""

    async def exact_content_brief(self, *, brief_id: str, workspace_id: str, program_id: str) -> dict[str, Any]: ...

    async def claims_by_ids(
        self, *, workspace_id: str, program_id: str, claim_ids: list[str]
    ) -> list[dict[str, Any]]: ...


class StoredClaims:
    """Reads them anew each time, so a claim that was turned down since is not said any more."""

    def __init__(self, briefs: _Briefs) -> None:
        self._briefs = briefs

    async def of(self, video: Production) -> tuple[ScriptClaim, ...]:
        where = {"workspace_id": video.workspace_id, "program_id": video.content_program_id}
        try:
            brief = await self._briefs.exact_content_brief(brief_id=video.brief_id, **where)
        except KeyError:
            raise Held("The brief of this video is not in its program any more.") from None
        claim_ids = [str(claim_id) for claim_id in brief["claim_ids"]]
        found = {claim["id"]: claim for claim in await self._briefs.claims_by_ids(claim_ids=claim_ids, **where)}
        return tuple(
            ScriptClaim(claim_id=claim_id, text=found[claim_id]["text"], said_by=_said_by(found[claim_id]))
            for claim_id in claim_ids
            if claim_id in found
            and found[claim_id]["verification_status"] == "verified"
            and 0 < len(found[claim_id]["text"].strip()) <= _LONGEST
        )


def _said_by(claim: Mapping[str, Any]) -> str:
    """Who a line has to name. Only a claim that independent sources confirm may be told without that."""
    provenance = claim.get("provenance")
    proof = provenance.get("proof") if isinstance(provenance, dict) else None
    if not isinstance(proof, dict) or proof.get("label") == "confirmed":
        return ""
    said_by = proof.get("said_by")
    return " ".join(said_by.split())[:200] if isinstance(said_by, str) else ""
