# The brief uses the claims that were checked

Superseded in part: the evidence gate now checks only the claims of the cycle's own research run; see docs/dev/base-contract.md.

Branch: `feat/base-contract`. Third design. Follows the base-only entry work, whose final review found that the base's brief step re-runs research.

## Why

The base's core promise: nothing is written without checked claims, and a person's decision on a claim is final. Today the brief step breaks the link between "checked" and "written":

- The research stage runs an intelligence run (fetch → normalize → rank → strategy → queue → packages → claims → brief). It proposes claims and also writes a first brief, whose claims are still unchecked.
- The evidence gate checks the program's pending claims (person or automated reviewer).
- The brief stage then calls `ControlPlane.start_content_brief`, which starts a **second full intelligence run** for the chosen opportunity: it fetches sources again and proposes claims again.
- For an ordinary topic the proposed claim has a stable fingerprint (topic + kind), so it is the same row that was checked. For a video intent, each excerpt claim's fingerprint includes the evidence ids of that fetch, so the second run creates fresh, unchecked claims. The brief has no verified claims and the cycle holds — even with real sources. A strict xfail pins this (`tests/e2e/test_base_video_intent.py`).

Even for ordinary topics the second fetch is wasted work, slower, and can drift from what was checked if live sources change between the two runs.

## Goals

1. The brief a cycle writes is built from **the research run's own claims with their status as checked**: verified claims become required claims; rejected or unchecked claims become prohibited claims. No second fetch.
2. Video-intent cycles reach the creative step (fixture creative then refuses with `video_intent_production_unavailable` and returns its `production_plan`), turning the strict xfail into a passing test.
3. Behaviour is the same for every goal, not a video special case.
4. Re-running the brief step (after a lost save or a resume) gives the same brief.

## Non-goals

- Changing how research proposes or fingerprints claims.
- The P0 legacy brief path (it keeps its own dispatch; `ControlPlane.start_content_brief` stays for it and its tests).
- Real (non-dry-run) creative.

## Anti-goals

- A brief that claims something no one checked.
- A brief that drops a claim a person kept, or includes one they rejected as required.
- A second research fetch hidden inside the brief step.

## Approaches

**A. Re-issue the research run's brief with the claims as checked** (*Claude's pick*, owner delegated choices). Cheapest correct path: the research run already persisted the opportunity, the selected package, the strategy version and a first brief (with `video_intent` and `research_plan`); only the claim statuses changed since. Re-assemble with `ContentBriefAssembler` and record it.

**B. Make excerpt-claim fingerprints stable across runs** (rejected): still re-fetches; live sources can differ between runs (fresh unchecked claims, or checked ones missing); changes de-duplication globally, including the P0 path.

**C. Check claims after the brief** (rejected): writes the brief before anything is checked — breaks the base's promise.

## Design

### 1. The research run records its claim ids

- `IntelligenceLoopResult` gains `claim_ids: tuple[str, ...] = ()`; the `complete` activity fills it from `payload["claims"]` ids (in proposal order). Stored in the job output like the other fields, **always written, even as `[]`** (*Claude's call*): only a missing key means a run from before this change; an empty list (e.g. offline fixture video research that proposed no claims) leads to the ordinary "no verified claims" hold. This is activity and result-shape code only; the workflow's step order is unchanged, so recorded histories replay.

### 2. A checked brief from a research run

- New function in the intelligence package (module `src/salience/intelligence/checked_brief.py`): `async def issue_checked_brief(repository: IntelligenceRepository, *, research_brief_id: str, claim_ids: Sequence[str]) -> str` returning the brief id.
  - Loads the research run's first brief (`content_brief_versions` row: opportunity id, package id, strategy version id, `content` with `video_intent` and `research_plan`).
  - Loads the opportunity (topic, score, fingerprint, supporting signal ids) and the selected package (diversity fingerprint, content) by id.
  - Loads the claims by id with their **current** `verification_status`, confidence, text and provenance.
  - Calls `ContentBriefAssembler().create(...)` with the same inputs the research run used (opportunity explanation and risks as in `workflows/intelligence.py` `brief`; *Claude's call*: `topic` and `signal_ids` (→ `source_references`) are copied from the first brief's content, and the opportunity fingerprint is derived as the research run did, because the opportunity row's `supporting_signal_ids`/fingerprint differ from what the research brief used), and `record_content_brief`. The assembler already keys the brief by the sorted verified claim ids, so the same inputs give the same `brief_key` and the insert is idempotent. When the verified set is unchanged since research, the result is the research brief's own row — `brief_id` may equal `research_brief_id`; docs must not promise a separate row.
  - Raises a typed error (e.g. `CheckedBriefUnavailable`) when the first brief, opportunity or package is missing, or a claim id belongs to another program.
- Repository gets the read methods it needs (claims by ids for a program; package by id), following the existing `_brief_details` / `_opportunity_details` pattern.

### 3. Control plane

- `ControlPlane.issue_checked_brief(*, research_job_id: str) -> ControlContentBrief`:
  - Reads the research run (`get_intelligence(research_job_id)`), takes `output.content_brief_id` and `output.claim_ids`.
  - A research run with no `claim_ids` in its output (recorded before this change) raises `ValueError("This cycle's research ran before an update; end the cycle and start a new one.")`.
  - Temporal plane: calls `issue_checked_brief` with its intelligence repository, then returns `get_content_brief(...)`. In-memory plane and `FakePipeline`: an equivalent built from their in-memory runs and evidence (the fake marks which claims it proposed and reads their status from `InMemoryEvidence`).
- `start_content_brief` stays on the protocol (P0 tests reference it); the base no longer calls it.

### 4. Base brief step

- `Orchestrator._brief` calls `issue_checked_brief(research_job_id=data["research_job_id"])` synchronously — no job, no polling, nothing to cancel. Errors map to holds the same way start errors do today (`_StartFailed`-style): `ValueError` → hold with its sentence; missing records → "A record it needs was not found."
- A brief with no verified claim id holds with the existing "The brief has no verified claims, so nothing can be written."
- Cycle data stores `brief_id`; `brief_job_id` is no longer written (cycle `outputs` simply omit it; `research_brief_id` remains).
- Timeline: "The brief is written from the checked claims." (replaces "The brief is written.").
- *Claude's call:* always use the new path. `"brief"` leaves `JOB_KEYS`; every lookup of `JOB_KEYS` (`_beyond_mode`, `resume`, `_earlier_run`, `panic.py`) must handle a stage with no job (use `.get`). A cycle that was mid-brief on the old path has a research run without `claim_ids`, so it holds with the pre-update sentence, which is the right answer for it.

### 5. Tests and docs

- Unit: `issue_checked_brief` with verified, rejected and unverified claims (required vs prohibited; rejected never required); idempotent (same id twice); missing records raise; foreign claim id raises. Orchestrator: brief stage never calls `start_content_brief`; uses the research run's claims; holds for a pre-update research run; lost-save re-run gives the same brief.
- Postgres integration for `issue_checked_brief` and the repository reads.
- E2E: `tests/e2e/test_base_video_intent.py` loses its xfail and passes; a non-video e2e shows an ordinary cycle still completes with exactly one research run (count intelligence jobs for the program — `research_fetches` rows are upserted per day, so they can't count runs).
- Tests that read `outputs["brief_job_id"]` move to `brief_id`: `tests/e2e/test_base_video_intent.py` (`test_brief_stage_run_carries_the_video_intent`), `tests/integration/test_base_api.py`, `tests/integration/test_base_sdk_contract.py`, `tests/unit/test_base_orchestrator.py`.
- Docs: `docs/dev/base-contract.md` (brief step), `docs/dev/creative-projects.md` §10 and `examples/README.md` (video path now reaches the creative step's production plan with configured sources; offline fixtures still propose no claims for a video intent), `docs/remaining-work.md` (remove the brief re-research gap).

## Constraints

- `mypy --strict` stays clean on the base, routes, SDK and CLI modules; add `salience.intelligence.checked_brief` to the strict override.
- No migration. Frozen publication code, governance and P0 untouched. Workflow step order unchanged.
- Base regression set, SDK/CLI/route tests, the two workflow e2e files and the P0/legacy set stay green (P0 known failures: 2).
- Live drive: a video-intent one-off run with the RSS fixture reaches the creative step and shows a production plan; an ordinary approval cycle completes; one research fetch per cycle.

## Left to the builder

- Exact repository method names and SQL.
- How the in-memory plane models "claims proposed by a research run".
- Whether to keep the old-run branch in §4.
