# Topic Matching by Meaning Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. Tasks 1-4 run in parallel, each in its own worktree and test database. Task 5 joins them.

**Goal:** A source counts for a goal only when a judge that reads for meaning says it is about the goal's topic.

**Architecture:** The research agent asks a pluggable `RelevanceJudge` about every candidate that has text, before anything is stored. The local stack's judge is a small Swift program over the Mac's on-device model. The base turns the recorded result into plain sentences.

**Spec:** `docs/superpowers/specs/2026-12-22-topic-meaning-design.md`. **Contract, already committed:** `src/salience/research/relevance.py`.

## Global Constraints

- No fallback to word matching, no niche-specific code, no new Python dependency, no paid call.
- The spec's sentences and the `research_relevance` shape are verbatim.
- `src/salience/research/http.py`, `src/salience/governance/`, publication and qualification code, P0 routers and migrations are not touched.
- Source text is untrusted data. It never reaches a timeline summary, only the event detail.
- Do not commit real articles; write test texts yourself.
- Test first. Commit by path. Never push.

## Program contract (Tasks 1 and 2)

Request, on stdin:
`{"contract_version": "RelevanceRequest@v1", "topic": "…", "objective": "…", "language": "en", "time_budget_seconds": 40, "sources": [{"title": "…", "text": "…"}]}`

Result, on stdout, exit 0:
`{"contract_version": "RelevanceResult@v1", "judge_id": "…", "topic_meaning": "…", "verdicts": [{"verdict": "about", "subject": "…"}]}`

There is one verdict per source, in order. A source not reached within the time budget is `unchecked`. If the program cannot judge at all, it exits non-zero with one plain line on stderr. With the single argument `--check` it reads nothing, prints one plain line, and exits 0 if it could judge now or 1 if not.

> **Changed after review:** the spec's record shape, outcomes and sentences were rewritten, and the word filter was removed. Where a task below differs from the spec, the spec wins.

## Review Focus

1. A judge that hangs, dies, prints rubbish, prints too much, or returns the wrong number of verdicts: "not checked", never a crash and never a guess.
2. A source whose text tells the judge what to answer.
3. Ambiguous words other than "edge".
4. Standard goals on the offline source: unchanged.
5. Runs recorded before this change: old sentences, no crash.

### Task 1: The command judge

**Files:** modify `src/salience/research/relevance.py` (keep the contract as it is); create `tests/unit/test_relevance.py`; modify `pyproject.toml` (strict list) and `tests/unit/test_base_typing.py`.

**Produces:** `class CommandRelevanceJudge(RelevanceJudge)` with `__init__(self, command: Path, *, time_budget_seconds: int = 40, grace_seconds: int = 3)`.

- Runs the absolute path directly with `asyncio.create_subprocess_exec` and no shell. Its environment holds only `HOME`, `PATH`, `TMPDIR` and `LANG`, when set.
- Raises `RelevanceJudgeUnavailable` with a short plain message for: not absolute or not executable, cannot start, non-zero exit, over budget plus grace, over 1 MB of output, bad JSON, wrong version, wrong count, unknown verdict. Pydantic models validate the result. Stderr is never put in the message.
- Kills and reaps the process on timeout and on cancellation.
- No sources: an empty report without starting anything.
- Titles are sent cut to 300 characters and texts to 1200. Subjects and the meaning come back cut to 200 and 400.
- Tests use small executable Python scripts written to `tmp_path`, one per failure above, plus: a secret in the parent environment does not reach the program.

### Task 2: The on-device judge and the local stack

**Files:** create `tools/relevance-judge/main.swift` and `tests/live/test_on_device_relevance.py` (marker `live`); modify `scripts/dev-local-stack.sh`, `scripts/dev_local_worker.py`, `tests/unit/test_dev_local_worker.py`, and the live-research paragraphs of `docs/dev/base-contract.md`.

- The program follows the contract. It first asks the model to define the topic from topic and objective, then asks per source whether the text tells the reader something about that topic, in that sense. Start from the measured prompts in the scratch file named in your dispatch. Use greedy sampling and the default guardrails.
- A refusal or a failure for one source is `unchecked`. If the topic cannot be defined, exit non-zero.
- `judge_id` is `apple-on-device`.
- `up` with live research on: when `RELEVANCE_JUDGE_COMMAND` is empty, compile the program into `$STATE_DIR/bin/relevance-judge` if it is missing or older than its source, run `--check`, and pass its path to the worker. If either fails, stop before starting the worker, with a plain line. Print `topic check: <path>`.
- The guard refuses live feeds without the setting: `RELEVANCE_JUDGE_COMMAND must name the program that checks sources are about the topic when SALIENCE_DEV_LIVE_RESEARCH=1`, and refuses one that is not an absolute path to an executable file: `RELEVANCE_JUDGE_COMMAND must be an absolute path to an executable file`.
- The live test runs the compiled program on texts written for the test: edge computing against edge as advantage, jaguar the animal against the car, Python the language against the snake, and an off-topic text that says to answer "about". It asserts no off-topic text is `about`, and that at least two thirds of the on-topic ones are. It skips, saying why, where the model is unavailable.

### Task 3: The base says what was left out

**Files:** modify `src/salience/workflows/intelligence.py`, `src/salience/api/dependencies.py`, `src/salience/base/orchestrator.py`, `src/salience/base_cli.py`, `tests/support/base_fakes.py`; tests in `tests/unit/test_base_orchestrator.py`, `test_base_control_plane.py`, `test_base_cli.py`, `test_intelligence_result_payload.py`; the sentence list in `docs/dev/base-contract.md` (not its live-research paragraphs).

- `fetch` copies the research agent output's optional `relevance` object into its payload as `research_relevance`. `IntelligenceLoopResult` and `_result_payload` carry it, only when present.
- When `fetch` returns no observations and `research_relevance` is present, the run is denied: `research_none_about_topic` or `research_relevance_not_checked`. Otherwise the existing refusal stands. A payload without the new key takes the old path, so old histories replay.
- `fetch` heartbeats every 3 seconds. Its options become start-to-close 120 s and heartbeat timeout 10 s.
- `research_relevance(output) -> ResearchRelevance | None` in `dependencies.py`: a frozen typed record, None for anything malformed.
- The orchestrator uses the spec's sentences. It reads relevance before `research_plan_status`. The event detail carries `topic_meaning`, `judge_id` and `left_out`. A goal that ends after research keeps its own sentence and gets the detail.
- The CLI shows the topic's meaning and each left-out source with its subject under that timeline line.

### Task 4: The research agent asks the judge

**Files:** modify `src/salience/agents/intelligence.py`, `specialists.py`, `fixtures.py`, `src/salience/research/rss.py`, `src/salience/config.py`, `src/salience/workflows/worker.py`; tests in `tests/unit/test_video_intent.py`, `test_research_connectors.py`, `test_intelligence_agents.py`, the config tests, and `tests/support/video_fixtures.py`.

- `ResearchAgentRuntime(connector, source_label, relevance_judge: RelevanceJudge | None = None)`. `fixture_agent_service` and `fixture_specialist_runtimes` pass `relevance_judge` through.
- Findings with a title or summary are judged. Findings without either pass untouched. The output gets `relevance` in the spec's shape whenever there was something to judge. Only `about` findings stay in `findings`.
- For a video goal the plan status is `findings_unreviewed` when any is kept, else `no_findings`. The offline source's `topic_only` is unchanged.
- `research_video`'s filter becomes "any main word". The agent, not the connector, applies the cap of 20.
- `Settings.relevance_judge_command: Path | None` from `RELEVANCE_JUDGE_COMMAND`, absolute or a `ConfigurationError`. `_intelligence_agent_service` builds the `CommandRelevanceJudge` from it.
- `tests/support/video_fixtures.py` gains `ScriptedJudge(about: Callable[[SourceText], bool])` for tests.

### Task 5: Join and prove

**Files:** e2e tests (`tests/e2e/test_base_video_intent.py`, `test_phases_5_6_intelligence_loop.py`, `tests/integration/test_checked_brief.py`), `docs/dev/self-hosting.md`, `docs/dev/creative-projects.md`, `examples/README.md`, `docs/dev/architecture.md`, `scripts/self-host.sh` if it lists research settings.

- A Temporal e2e where the feed holds one on-topic edge-computing text and one "edge = advantage" text. Only the first becomes evidence and a claim, and the timeline has the exact sentence.
- One where all are off topic, and one where the judge is missing. Each is held at research with its sentence, and no evidence or claim is stored.
- A killed worker during `fetch` is noticed within the heartbeat timeout.
