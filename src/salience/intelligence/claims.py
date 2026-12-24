"""Claim/evidence linkage that never promotes unverified external text to fact."""

from __future__ import annotations

from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
import hashlib
import json
from typing import TYPE_CHECKING, Any, Literal

from salience.intelligence.contracts import ClaimInput
from salience.research import relative_time
from salience.research.claim_words import release_on, words_of

if TYPE_CHECKING:
    from salience.research.proving import Proven


@dataclass(frozen=True)
class ClaimEvidence:
    evidence_id: str
    relation: str
    verification_status: str
    source_trust: str

    def __post_init__(self) -> None:
        if self.relation not in {"supporting", "contradicting"}:
            raise ValueError("claim evidence relation must be supporting or contradicting")


@dataclass(frozen=True)
class ClaimVerification:
    claim: ClaimInput
    links: tuple[tuple[str, str], ...]
    # The addresses of the articles that this run compared with the claim.
    compared_with: frozenset[str] = frozenset()


class ClaimVerifier:
    def link(self, claim: ClaimInput, evidence: list[ClaimEvidence]) -> ClaimVerification:
        has_contradiction = any(item.relation == "contradicting" for item in evidence)
        has_verified_support = any(
            item.relation == "supporting" and item.verification_status == "verified"
            for item in evidence
        )
        if has_contradiction:
            status = "contradicted"
            confidence = 0.0
        elif has_verified_support:
            status = "verified"
            confidence = 0.8
        else:
            status = "unverified"
            confidence = 0.5
        return ClaimVerification(
            claim=ClaimInput(
                fingerprint=claim.fingerprint,
                text=claim.text,
                verification_status=status,
                confidence=confidence,
                provenance={
                    **claim.provenance,
                    "evidence_relations": [
                        {"evidence_id": item.evidence_id, "relation": item.relation}
                        for item in evidence
                    ],
                },
            ),
            links=tuple((item.evidence_id, item.relation) for item in evidence),
        )


def propose_excerpt_claims(
    observations: list[dict[str, Any]], evidence_ids: set[str],
) -> list[ClaimVerification]:
    """Draft candidates from exact bounded excerpts of the selected evidence."""
    excerpts_by_text: dict[str, list[dict[str, str]]] = {}
    for observation in observations:
        evidence_id = observation["evidence_id"]
        if evidence_id not in evidence_ids:
            continue
        excerpt = observation["content"].get("summary")
        if not isinstance(excerpt, str) or len(excerpt) > 600:
            continue
        text = " ".join(excerpt.split())
        if not text:
            continue
        source = {"evidence_id": evidence_id, "field": "summary", "text": excerpt}
        excerpts = excerpts_by_text.setdefault(text, [])
        if source not in excerpts:
            excerpts.append(source)

    proposals = []
    for text, excerpts in excerpts_by_text.items():
        source_ids = sorted({excerpt["evidence_id"] for excerpt in excerpts})
        fingerprint = hashlib.sha256(
            json.dumps(["excerpt-claim-v1", text, source_ids]).encode()
        ).hexdigest()
        proposals.append(ClaimVerifier().link(
            ClaimInput(fingerprint=fingerprint, text=text, provenance={"source_excerpts": excerpts}),
            [ClaimEvidence(source_id, "supporting", "unverified", "untrusted_external") for source_id in source_ids],
        ))
    return proposals


def claim_fingerprint(text: str) -> str:
    """What makes a claim the same one in every run: its words only, whatever source they come from this time."""
    return hashlib.sha256(json.dumps(["proven-claim-v1", words_of(text)]).encode()).hexdigest()


def proven_claims(proven: Proven, evidence_ids: Mapping[int, str]) -> list[ClaimVerification]:
    """The claims with their proof, each linked to one record of every source that says something of it.

    `evidence_ids` are the stored records of the articles that were read, by their place in `proven.articles`.
    """
    relations = {"supports": "supporting", "contradicts": "contradicting"}
    claims = []
    for claim in proven.claims:
        said = proven.articles[claim.article]
        proof = {
            "label": claim.label,
            "quote": claim.quote,
            "said_by": claim.said_by,
            "is_release": claim.is_release,
            "language": claim.language,
            "published_at": said.published_at.isoformat() if said.published_at else None,
            "address": said.address,
            "sources": [
                {
                    "publisher": proven.articles[source.article].publisher,
                    "address": proven.articles[source.article].address,
                    "state": proven.articles[source.article].state,
                    "verdict": source.verdict,
                    **({"words": source.words} if source.words else {}),
                }
                for source in claim.sources
            ],
            "judge_id": claim.judge_id,
            "blames": claim.blames,
            "partly_compared": claim.partly_compared,
            "not_compared_with": [asdict(article) for article in claim.not_compared_with],
        }
        proof["said_when"] = _said_when(proof)
        own, *others = claim.sources
        if claim.label == "one_source":
            # That another source bears it out does not confirm such a claim, so it is not counted either.
            others = [source for source in others if source.verdict != "supports"]
        linked = ClaimVerifier().link(
            ClaimInput(fingerprint=claim_fingerprint(claim.text), text=claim.text, provenance={"proof": proof}),
            [
                ClaimEvidence(
                    evidence_ids[source.article], relations[source.verdict], "unverified", "untrusted_external"
                )
                for source in (own, *others)
                if source.verdict in relations
            ],
        )
        claims.append(replace(linked, compared_with=claim.compared_with))
    return claims


def _published(proof: Mapping[str, Any]) -> datetime | None:
    try:
        published = datetime.fromisoformat(proof.get("published_at") or "")
    except (TypeError, ValueError):
        return None
    return published if published.tzinfo else published.replace(tzinfo=UTC)


def _said_when(proof: Mapping[str, Any], language: str = "") -> str:
    """The month and year that have to be said with the claim, in this language or that of the goal that met it last.
    Worked out whenever it is used: what is confirmed can
    become older than a year while its cycle waits, or be one source's again."""
    return relative_time.month_to_say(
        str(proof.get("quote", "")),
        language or str(proof.get("language") or "en"),
        _published(proof),
        relative_time.utcnow(),
        is_confirmed=proof.get("label") == "confirmed",
    )


def joined_provenance(
    stored: Mapping[str, Any],
    found: Mapping[str, Any],
    compared_with: AbstractSet[str],
    addresses: Mapping[str, str],
) -> dict[str, Any]:
    """What this run found of a claim, with what the stored proof holds beside it: the articles that nobody compared
    with the claim, and those that contradict it. Another run may have noted them after this one began.

    An article that this run compared with the claim, by its address in `compared_with`, counts as this run says.
    `addresses` are those of the stored evidence that contradicts the claim, by its id.

    What holds a claim back stays when either proof has it: that it may blame somebody, and the articles that nobody
    compared with it until they are compared. When only the stored proof has a date, its source stays the one that is
    named: an undated copy must not take away what a person saw when keeping the claim.
    """
    before, proof = stored.get("proof"), found.get("proof")
    if not isinstance(before, dict) or not isinstance(proof, dict):
        return dict(found)
    proof, relations = dict(proof), list(found.get("evidence_relations", []))
    if _published(before) is not None and _published(proof) is None:
        together = ("said_by", "is_release", "address", "published_at", "quote")
        proof |= {key: before[key] for key in together if key in before}
        if proof.get("sources") and before.get("sources"):
            proof["sources"] = [before["sources"][0], *proof["sources"][1:]]
            relations[:1] = stored.get("evidence_relations", [])[:1] or relations[:1]
    proof["blames"] = bool(proof.get("blames") or before.get("blames"))
    if proof["label"] == "disputed":
        # Nothing can have been missed any more. All who contradict it are named.
        known = {source["address"] for source in proof["sources"] if source["verdict"] == "contradicts"}
        others = [
            source for source in before.get("sources", [])
            if source["verdict"] == "contradicts" and source["address"] not in known | compared_with
        ]
        proof["sources"] = [*proof["sources"], *others]
        named = {source["address"] for source in others}
        relations += [
            relation for relation in stored.get("evidence_relations", [])
            if addresses.get(relation["evidence_id"]) in named and relation["relation"] == "contradicting"
        ]
        return {**found, "proof": proof, "evidence_relations": relations}
    listed = proof.get("not_compared_with", [])
    known = {article["address"] for article in listed} | compared_with
    listed = [*listed, *(a for a in before.get("not_compared_with", []) if a["address"] not in known)]
    proof["not_compared_with"] = listed
    # A mark whose articles nobody noted cannot be cleared by comparing them.
    is_partly = bool(listed or (before.get("partly_compared") and not before.get("not_compared_with")))
    if (is_partly or proof["blames"]) and proof["label"] != "not_checked":
        proof |= {"label": "one_source", "partly_compared": is_partly}
        # As in `proven_claims`: the claim's own source stands first, and no other support is counted.
        relations = relations[:1] + [one for one in relations[1:] if one["relation"] != "supporting"]
    proof["said_when"] = _said_when(proof)
    return {**found, "proof": proof, **({"evidence_relations": relations} if relations else {})}


def not_checked_claims(
    observations: list[dict[str, Any]], evidence_ids: set[str], turned_down: AbstractSet[str], language: str,
) -> tuple[list[ClaimVerification], int]:
    """The excerpt claims of a run without a claim judge, which say that nobody compared them with other sources, and
    how many were left out because a person turned the same words down."""
    # Not above: workflows load this module, and must not load what asks for pages.
    from salience.research.articles import article_date, publisher_address
    from salience.research.blame import names_a_wrong
    from salience.research.site_name import accuses, plain_address, site_address

    claims = []
    already = 0
    addresses = {observation["evidence_id"]: observation["canonical_url"] for observation in observations}
    dates = {observation["evidence_id"]: observation.get("published_at") for observation in observations}
    for proposal in propose_excerpt_claims(observations, evidence_ids):
        if words_of(proposal.claim.text) in turned_down:
            already += 1
            continue
        excerpt = proposal.claim.provenance["source_excerpts"][0]
        address = plain_address(publisher_address(addresses[excerpt["evidence_id"]]) or "")
        said_by = site_address(address)
        given = _published({"published_at": dates[excerpt["evidence_id"]]})
        published = article_date((given,), address, relative_time.utcnow())
        claims.append(replace(proposal, claim=replace(
            proposal.claim,
            fingerprint=claim_fingerprint(proposal.claim.text),
            provenance={
                **proposal.claim.provenance,
                "proof": not_checked_proof(
                    quote=excerpt["text"],
                    said_by=said_by,
                    address=address,
                    published_at=published.isoformat() if published else None,
                    language=language,
                    # Without a judge nobody can be asked. A person has to check the claim whatever this says.
                    blames=names_a_wrong(proposal.claim.text, language) or accuses(said_by),
                ),
            },
        )))
    return claims, already


def not_checked_proof(
    *,
    quote: str = "",
    said_by: str = "",
    address: str = "",
    published_at: str | None = None,
    language: str = "en",
    blames: bool = False,
) -> dict[str, Any]:
    """What is stored of a claim that nobody compared with other sources."""
    proof: dict[str, Any] = {
        "label": "not_checked",
        "quote": quote,
        "said_by": said_by,
        "is_release": False,
        "language": language,
        "published_at": published_at,
        "address": address,
        "sources": [],
        "judge_id": "",
        "blames": blames,
        "partly_compared": False,
        "not_compared_with": [],
    }
    return {**proof, "said_when": _said_when(proof)}


def checked_by_person(reviewed_by: str | None) -> bool:
    return reviewed_by is not None and reviewed_by.startswith(("owner", "reviewer:"))


WhyNot = Literal["turned_down", "disputed", "unchecked"]


TURNED_DOWN, CONTRADICTED, DISPUTED = "rejected", "contradicted", "disputed"  # the third is a label, not a status


def has_fallen(status: str, label: object) -> bool:
    """Whether somebody turned the claim down or a source contradicts it."""
    return status == TURNED_DOWN or is_disputed(status, label)


def is_disputed(status: str, label: object) -> bool:
    """Whether a source contradicts the claim."""
    return status == CONTRADICTED or label == DISPUTED


def why_not_said(status: str, provenance: object, *, told_as_disputed: bool | None = None) -> WhyNot | None:
    """The one answer to "may this claim still be said?", from what is stored of it now. None: it may.

    `turned_down`: a person said no, and that is final. `disputed`: a source contradicts it. It may be said all the same
    where the words say so: `told_as_disputed` is whether they do, and None that there are no words yet, so that it will
    be told as it is. `unchecked`: nobody compared it with other sources, or a later cycle found an article close to it
    that nobody could compare with it, or no date for its own; and no person kept it.
    """
    known = provenance if isinstance(provenance, dict) else {}
    proof = known.get("proof")
    label = proof.get("label") if isinstance(proof, dict) else None
    if status == TURNED_DOWN:
        return "turned_down"
    if is_disputed(status, label):
        return None if told_as_disputed or (told_as_disputed is None and status == "verified") else "disputed"
    if status != "verified":
        return "unchecked"
    if checked_by_person(known.get("reviewed_by")) or not isinstance(proof, dict):
        return None
    is_marked = (
        label == "not_checked"
        or proof.get("partly_compared") is True
        or (label in ("one_source", "confirmed") and "published_at" in proof and not _published(proof))
    )
    return "unchecked" if is_marked else None


def claim_source(provenance: Mapping[str, Any], language: str = "") -> dict[str, str]:
    """Who has to be named when the claim is used, how well it is supported, and where its words are. `language` is that
    of the goal that uses it; another goal of the program may have met the claim last.

    `said_when` is the month and year that have to be said with the claim, such as "March 2025": always for what one
    source says, and for a confirmed claim when it can go out of date. It is empty when nobody knows the date.

    `said_by` is empty when independent sources confirm the claim: then it can be said as a fact. For a claim that was
    not checked it can also be empty because nobody knows who said it. Nothing at all is given for a claim without a
    proof, from before claims had one.
    """
    proof = provenance.get("proof")
    if not isinstance(proof, dict):
        return {}
    label, said_by = str(proof.get("label", "")), str(proof.get("said_by", ""))
    if proof.get("is_release") and proof.get("sources") and language:
        # The claim's own source stands first.
        said_by = release_on(str(proof["sources"][0]["publisher"]), language)
    return {
        "said_by": "" if label == "confirmed" else said_by,
        "said_when": _said_when(proof, language),
        "label": label,
        "address": str(proof.get("address", "")),
    }
