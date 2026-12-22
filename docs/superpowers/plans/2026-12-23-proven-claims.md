# Proven Claims Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Claims are exact words from articles that were really read, labelled by how many independent sources support them, and never asked about twice.

**Architecture:** Small pure parts (`research/articles.py`, `research/copies.py`, `research/proof.py`) and a second pluggable judge (`research/claim_judge.py` with a program for this Mac). One new research step uses them after the topic check. Tasks 1 and 2 share no files; 3 joins them.

**Tech Stack:** Python 3.13 standard library HTML parser, httpx, Temporal, PostgreSQL, Swift with FoundationModels.

**Spec:** `docs/superpowers/specs/2026-12-23-proven-claims-design.md`

## Global Constraints

- No new dependency. No code copied from another project.
- New modules pass `mypy --strict` and are added to `tests/unit/test_base_typing.py` and `pyproject.toml` in Task 3.
- Text from a page is data. It is never logged, never shown to a person except as a claim's quote, a title or a publisher's name, and never read as an instruction.
- Text shown to a person is a full, plain sentence with no ids, codes or secrets.
- `src/salience/research/http.py` stays as it is.
- Never read any `.env*` file, `secrets/` or `credentials/`.
- Earlier recorded runs must still replay: any change to the order of workflow steps is behind a patch marker.
- No database change outside `base_*` tables; none is planned.
- Commit messages say what changed for the user, and end with `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`.

## Review Focus

- A page in another character set, with broken HTML, or whose text sits in one huge block or in a script: it is read right, or is `not_read`, never half a sentence passed off as whole.
- A cookie notice, "subscribe to read" or block page: never taken for the article.
- A name that resolves to a public address when checked and a private one when connected.
- Two different articles that share a long quotation: not copies. One release under two headlines: copies.
- Numbers, quotation marks, non-breaking spaces and soft hyphens inside the exact words.

---

### Task 1: Read articles and find copies

**Files:**
- Create: `src/salience/research/articles.py`, `src/salience/research/copies.py`, `src/salience/research/proof.py`
- Test: `tests/unit/test_articles.py`, `tests/unit/test_copies.py`, `tests/unit/test_proof.py`, with small pages written for the tests

**Interfaces:**
- Produces:
  - `articles.Article(address, title, publisher, published_at: datetime | None, state: Literal["read","headline_only","not_read"], text: str, sha256: str, reason: str, credit: str)`; `reason` is a sentence, empty when read; `credit` is the agency or company a release is credited to, when the page says so.
  - `articles.ArticleReader(*, resolve, connect_client, page_seconds=15, page_bytes=2_000_000, clock)`, `async read(address: str, *, title: str, feed_text: str) -> Article`. It never raises for a page's own faults. `resolve` and the transport can be replaced in tests; by default the name is resolved once, all addresses must be public, and the connection goes to the checked address with the right host name for TLS.
  - `articles.publisher_address(address) -> str | None`: the real address inside a news search's link (Bing News `url=`, and others by table), or the address itself; None for one that hides it.
  - `articles.main_text(html: bytes, content_type: str) -> tuple[str, str]` (text, credit): paragraphs of the article only, without menus, captions, lists of links, comments or notices; under 400 characters is not an article.
  - `copies.groups(articles: Sequence[Article]) -> tuple[int, ...]`: a group number per article. Copies: at least 60% of the smaller one's 5-word groups are in the other, or the same credit with at least 30%.
  - `proof.sentences(text) -> tuple[str, ...]`: exact pieces of the text; abbreviations, initials, decimals and quotations do not split one. `proof.stands_alone(sentence) -> bool`: 6 to 45 words, a verb, does not begin with a word that points back ("It", "This", "He", "But", "However").
  - `proof.find(quote, text) -> tuple[int, int] | None`: exact, after treating every kind of space as one and every kind of quotation mark and hyphen as its plain form.
  - `proof.closest(claim, text, *, count=3) -> tuple[str, ...]`: passages of up to 3 sentences that share the most main words with the claim.

- [ ] Steps: for each module, failing tests, run, implement, run, commit. `robots.txt`: unreachable by a 5xx or timeout means do not read; 404 means read; our name is `NewsReader`, never this project's name. Redirects: at most 3, each checked as a new address, `robots.txt` again for a new host.
- [ ] A small script in the report, not in the repository: read 10 real news articles from different publishers and list state, length, first and last 80 characters, and what was wrong. Fix general causes, not single sites.

### Task 2: The claim judge

**Files:**
- Create: `src/salience/research/claim_judge.py`, `tools/claim-judge/main.swift`
- Test: `tests/unit/test_claim_judge.py`, `tests/live/test_on_device_claims.py` (marked `live`)

**Interfaces:**
- Produces:
  - `ClaimJudge` protocol: `async pick(topic: RelevanceTopic, sentences: Sequence[str]) -> Picked(judge_id, numbers: tuple[int, ...])` (from 1, at most 3); `async compare(claim: str, passages: Sequence[str]) -> Compared(judge_id, verdicts: tuple[Literal["supports","contradicts","neither","unchecked"], ...])`. Both raise `ClaimJudgeUnavailable`.
  - `CommandClaimJudge(command: Path, *, pick_seconds=30, compare_seconds=40)`: JSON on stdin and stdout, `ClaimRequest@v1` with `task`, `ClaimResult@v1`; run as `CommandRelevanceJudge` runs its program, with only `HOME PATH TMPDIR LANG`. The runner is in `salience.programs` once the studio's Task 1 is merged; until then use `CommandRelevanceJudge`'s way through one small helper that can be swapped.
  - The Mac program, with `--check`. It shows the model at most 40 sentences at a time, takes answer-shaped text out as `tools/relevance-judge/main.swift` does, and asks for what a passage says before asking for the verdict. A number that differs is a contradiction only when both speak of the same thing.
- [ ] Step 1: Before writing any prompt, write 40 pairs of claim and passage (12 support, 10 contradict, 12 neither but close, 6 with instructions in the passage) to a file in the scratch folder given in the brief, seal it with its hash in the report, and run it once at the very end. Tune only on other pairs.
- [ ] Steps: adapter with stand-in programs, then the program, then its live test, then the sealed run. Report the numbers as they are; do not tune after it.

### Task 3: Research uses them

**Files:**
- Modify: `src/salience/workflows/intelligence.py`, `src/salience/intelligence/claims.py`, `src/salience/intelligence/repository.py`, `src/salience/config.py`, `src/salience/workflows/worker.py`, `src/salience/api/dependencies.py`, `src/salience/base/payloads.py`, `base/postgres.py`, `base/orchestrator.py`, `base/approvals.py`; `scripts/dev-local-stack.sh`, `scripts/dev_local_worker.py`, `compose.yaml`, `scripts/self-host.sh`; `docs/dev/base-contract.md`, `self-hosting.md`, `remaining-work.md`
- Test: `tests/unit/test_proven_claims.py`, `tests/integration/test_proven_claims_run.py`, the existing base and intelligence tests

**Interfaces:**
- Consumes: Tasks 1 and 2.
- Produces:
  - A new step `salience.intelligence.prove`, in place of `salience.intelligence.claims` for a run whose sources were judged, behind the patch marker `research-proven-claims-v1`; heartbeats, stops within a few seconds, 6 minutes at most.
  - Each article read is one evidence record with its text, address, title, publisher, time and hash. One record for each group of copies is linked to a claim, so the counts a person sees are independent sources.
  - Claim provenance `proof: {label, quote, said_by, published_at, address, sources: [{publisher, address, state, verdict}], judge_id}`; `ClaimView` and `ClaimRecord` gain `label`, `quote`, `said_by`, `published`, `address`. The claim's fingerprint is its words only (`proven-claim-v1`).
  - Run output `research_reading: {read, headline_only, not_read, reasons, copies, already_turned_down}`, and timeline sentences such as "Read 5 of the 7 articles about the topic; 2 did not allow it. Two of the 5 were copies of the same release."
  - Rules at the evidence gate: `disputed` is never offered as usable; an automated goal without a claim judge asks a person.
  - Settings `RESEARCH_READ_ARTICLES`, `CLAIM_JUDGE_COMMAND`; the stack builds and checks the Mac's judge as it does the topic check's.
- [ ] Steps: provenance and counts, no asking twice (test: turn one down in cycle 1, run cycle 2 on the same article), the step itself, gate and sentences, settings and stack, docs. For each: failing tests, implement, run, commit.
- [ ] Offline fixture research and runs recorded earlier behave exactly as before; a replay test covers one recorded history.
- [ ] Live: the Edge AI goal; put every claim with its label, quote and address in the report.
