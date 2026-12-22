# Live Research on the Local Stack Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the local stack run a video goal on real research text, with three changes:
- live research becomes opt-in;
- the RSS topic filter ignores connecting words;
- the no-claims hold says why.

**Architecture:** Three independent changes.
- The dev worker's environment guard accepts research feeds only behind an explicit flag and a host list.
- `ConfiguredRssResearchConnector.research_video` drops a fixed set of connecting words from the required topic terms.
- The research job output carries the research plan's status. The base orchestrator uses that status to pick the evidence-gate sentence when research proposed no claims.

**Tech Stack:** Python 3.13, pytest, bash, Temporal workflow activities, FastAPI dependencies.

**Spec:** `docs/superpowers/specs/2026-12-22-live-research-local-design.md`

## Global Constraints

- No invented excerpts or claims. No niche-specific code.
- Live network stays off by default. The fetch limits in `salience.research.http` (HTTPS only, listed hosts only, public addresses only, no redirects) are not touched.
- Exact strings, copied verbatim from the spec:
  - `<NAME> must be empty unless SALIENCE_DEV_LIVE_RESEARCH=1 (no live research feeds by default)`
  - `SALIENCE_DEV_LIVE_RESEARCH must be unset, '0' or '1'`
  - `RESEARCH_ALLOWED_DOMAINS must list the feed hosts when SALIENCE_DEV_LIVE_RESEARCH=1`
  - `<NAME> host <host> is not in RESEARCH_ALLOWED_DOMAINS`
  - `live research: on (<hosts>)`
  - Connecting words: `a, an, and, or, the, of, for, in, on, to, with, at, by, from`
  - `topic_only` → "This cycle's research source cannot search for a video's topic, so there was no text to draft claims from."
  - `no_findings` → "Research found no source that mentions the topic's main words, so there were no claims to check."
  - `findings_unreviewed` → "Research found sources, but none had a short excerpt to draft claims from."
  - absent or other → "Research produced no new claims to check."
- mypy strict stays clean on the modules `tests/unit/test_base_typing.py` checks.
- Commit trailer: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Commit by path only. Never push.

## Review Focus

1. **Flag set but no host list.** Live research must refuse to start. The fetch layer must never be the only check.
2. **Feed URL whose host is not listed.** Refuse at start and name the setting and the host.
3. **A topic made only of connecting words** (e.g. "The And"). All words stay required, so the filter never keeps every item.
4. **A research run recorded before this change** (no `research_plan_status` in its output). Use the old sentence. Never crash.
5. **A standard, non-video run.** No status is recorded and the sentence is unchanged.

---

### Task 1: Topic filter ignores connecting words

**Files:**
- Modify: `src/salience/research/rss.py` (`research_video`)
- Test: `tests/unit/test_research_connectors.py`

**Interfaces:**
- Produces: module constant `CONNECTING_WORDS: frozenset[str]` in `salience.research.rss`.

- [ ] **Step 1: Write the failing tests**
  - `test_video_research_ignores_connecting_words`: a feed item titled "Skill stacking becomes new hiring edge in the AI era" with a summary that contains "technology". It is kept for the topic "Edge AI and AI-Era Technology".
  - `test_video_research_still_requires_every_main_word`: an item missing "era" is dropped for the same topic.
  - `test_video_research_topic_of_only_connecting_words_requires_them`: for the topic "The And", an item whose text lacks "the" is dropped.
  - Use the existing feed fixtures and `client_factory` pattern in that file.
- [ ] **Step 2: Run them and see the first one fail.**

  Run: `.venv/bin/python -m pytest -q tests/unit/test_research_connectors.py`.
- [ ] **Step 3: Implement.** Required terms are the topic words minus `CONNECTING_WORDS`, or all topic words if that leaves none. Update the comment above the match. It is lexical relevance, so a word can match in another sense.
- [ ] **Step 4: Run the file again. Everything passes.**
- [ ] **Step 5: Commit** `src/salience/research/rss.py` and `tests/unit/test_research_connectors.py`.

### Task 2: Opt-in live research for the local worker

**Files:**
- Modify: `scripts/dev_local_worker.py` (`check_environment`)
- Modify: `scripts/dev-local-stack.sh` (`up` prints the live research line)
- Modify: `docs/dev/base-contract.md` (local stack section)
- Create: `tests/unit/test_dev_local_worker.py`. Load the script with `importlib.util.spec_from_file_location`.

**Interfaces:**
- Consumes: `check_environment(environ: Mapping[str, str]) -> list[str]` (existing).

- [ ] **Step 1: Write the failing tests.** Start each from a loopback-valid base environment: fixture mode, loopback `DATABASE_URL`, `TEMPORAL_TARGET` and `MOCK_EFFECT_PROVIDER_URL`.
  - Feeds set, flag unset: the problem list contains the exact "must be empty unless" string for each non-empty setting.
  - Flag `yes`: contains `SALIENCE_DEV_LIVE_RESEARCH must be unset, '0' or '1'`.
  - Flag `1`, a search URL set, no domains: contains the `RESEARCH_ALLOWED_DOMAINS must list the feed hosts…` string.
  - Flag `1`, search URL host `www.bing.com`, domains `news.example.com`: contains `RESEARCH_RSS_SEARCH_URLS host www.bing.com is not in RESEARCH_ALLOWED_DOMAINS`.
  - Flag `1`, search URL host listed: no problems.
  - Flag `0`, no feeds: no problems.
  - The search template keeps its `{topic}` placeholder; parse the host with `urlsplit`.
- [ ] **Step 2: Run them and see them fail.**

  Run: `.venv/bin/python -m pytest -q tests/unit/test_dev_local_worker.py`.
- [ ] **Step 3: Implement the guard rules exactly as the spec's Decision 1 states.** Update the module docstring.
- [ ] **Step 4: Update `dev-local-stack.sh up`.** When `SALIENCE_DEV_LIVE_RESEARCH=1`, print `live research: on (<RESEARCH_ALLOWED_DOMAINS>)`. Nothing else changes, and the worker still inherits the caller's research variables.
- [ ] **Step 5: Update `docs/dev/base-contract.md`.**
  - In the guard list, replace the line "`RESEARCH_RSS_FEED_URLS` and `RESEARCH_RSS_SEARCH_URLS` are empty." with the opt-in rule.
  - Add the example from the spec's "How it will be checked" section.
  - Add one sentence on what the setting does: read-only GET requests to the listed hosts, off by default.
- [ ] **Step 6: Run the tests. They pass. Then run `bash -n scripts/dev-local-stack.sh`.**
- [ ] **Step 7: Commit** the four files.

### Task 3: The no-claims hold names its cause

**Files:**
- Modify: `src/salience/workflows/intelligence.py`. Add `IntelligenceLoopResult.research_plan_status: str | None = None`. Set it from `payload.get("research_plan")`'s `status` where the result is built. `_result_payload` includes `"research_plan_status"` only when it is not None.
- Modify: `src/salience/api/dependencies.py`. Add `research_plan_status(output: Mapping[str, object]) -> str | None` next to `research_claim_ids`. It returns the value only when it is one of `topic_only`, `no_findings`, `findings_unreviewed`. In-memory `start_intelligence` output for a video intent carries `"research_plan_status": "no_findings"`, which matches its empty `claim_ids`.
- Modify: `src/salience/base/orchestrator.py`. When research proposed no claims, the evidence gate's `stage_finished` summary is the sentence for that status (table in Global Constraints). Keep `NO_NEW_CLAIMS_SENTENCE` as the fallback. Add named constants for the three new sentences.
- Modify: `docs/dev/base-contract.md`. List the three sentences where the base's hold sentences are described.
- Test: `tests/unit/test_base_orchestrator.py`, `tests/unit/test_base_control_plane.py`, and the intelligence result-payload test that pins `_result_payload` (find it with `grep -rn "_result_payload\|claim_ids" tests/`).

**Interfaces:**
- Consumes: `research_claim_ids(output)` (existing), `ControlPlane.get_intelligence(job_id)` (existing).
- Produces: `research_plan_status(output: Mapping[str, object]) -> str | None`.

- [ ] **Step 1: Write the failing tests.**
  - `research_plan_status` returns each of the three values. It returns None for absent, `"other"`, `3` and `None`.
  - The orchestrator, given a research run with `claim_ids: []` and each status, records the matching sentence. With no status it records "Research produced no new claims to check."
  - `_result_payload` includes `research_plan_status` for a video run and omits it for a standard run.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the base set and its companions.** Everything passes. Run:

  ```bash
  .venv/bin/python -m pytest -q tests/unit/test_base_*.py tests/unit/test_sdk_base.py tests/unit/test_research_connectors.py tests/unit/test_dev_local_worker.py
  ```

  Also run the intelligence result-payload tests found in Step 1.
- [ ] **Step 5: Commit** the changed files.
