# Live research on the local stack — design

Short design. Choices were delegated to Claude; each is marked as such.

## Why

The Edge AI video test prompt must run on this machine through the stack's own research source and reach the creative step with a real production plan, with no injected data. It cannot today. A fresh run on 2026-12-22 held at the brief:

```
Research finished.
Research produced no new claims to check.
The brief has no verified claims, so nothing can be written.
```

Three causes, each confirmed:

1. **No source with text.** The local worker refuses research feeds (`scripts/dev_local_worker.py`: "must be empty (no live research feeds)"), so it falls back to the offline fixture source. That source returns one finding with `niche`, `audience` and `source` and no text. A video run drafts claims only from exact `summary` excerpts of its selected evidence (`propose_excerpt_claims`), so it drafts none.
2. **Topic filter too strict.** `ConfiguredRssResearchConnector.research_video` keeps an item only if every word of the topic appears in its title or summary. That includes connecting words. A real news search for "Edge AI and AI-Era Technology" returned 7 items with summaries of 140–204 characters, and the filter kept none. One item lacked only "and".
3. **The hold doesn't say why.** Both timeline lines are true, but neither says what went wrong or what to change. The base's own anti-goal says a stop must never be silent or opaque.

## Goals, non-goals, anti-goals

- Goals:
  - A person can turn on live, read-only research for the local stack.
  - The topic filter keeps items that mention every main word of the topic.
  - When research drafts no claims, the cycle says why.
- Non-goals:
  - Model-based relevance judging.
  - Changing the offline fixture source.
  - Changing the test prompt or its niche.
  - Any spend or publication.
- Anti-goals:
  - Invented excerpts or claims.
  - Special-casing a niche.
  - Live network access by default.
  - Loosening any fetch limit: HTTPS only, listed hosts only, public addresses only, no redirects (`salience.research.http`).

## Approaches

- **A. The offline source writes a summary from the topic.** Rejected. Invented text would become claims, and the run would look researched without being researched.
- **B. Serve a local feed from the stack.** Rejected. Feed settings accept HTTPS URLs only, and the feed's content would be text we wrote, which is injected data by another name.
- **C. Opt-in live research through the existing RSS source, plus the filter fix and the hold reasons.** Picked by Claude. Every claim then comes from a real published excerpt. The existing fetch limits stay as they are. The default stays offline.

## Decisions

### 1. Opt-in live research for the local worker (Claude's call)

`scripts/dev_local_worker.py` `check_environment` accepts feeds only under these rules:

- Feeds allowed:
  - `RESEARCH_RSS_FEED_URLS` and `RESEARCH_RSS_SEARCH_URLS` may be non-empty only when `SALIENCE_DEV_LIVE_RESEARCH` is `1`.
  - Without the flag, each non-empty setting gives: `<NAME> must be empty unless SALIENCE_DEV_LIVE_RESEARCH=1 (no live research feeds by default)`.
- Flag value: must be unset, `0` or `1`. Anything else gives: `SALIENCE_DEV_LIVE_RESEARCH must be unset, '0' or '1'`.
- Allowed hosts:
  - When the flag is `1` and any feed is set, `RESEARCH_ALLOWED_DOMAINS` must be non-empty. Otherwise: `RESEARCH_ALLOWED_DOMAINS must list the feed hosts when SALIENCE_DEV_LIVE_RESEARCH=1`.
  - Each feed or search URL's host must be listed. Otherwise: `<NAME> host <host> is not in RESEARCH_ALLOWED_DOMAINS`.
  - The worker then refuses at start, not at the first fetch.
- Unchanged: the database, Temporal, mock provider and object store must still be loopback.

Supporting changes:

- `scripts/dev-local-stack.sh up` prints `live research: on (<hosts>)` when the flag is `1`.
- `docs/dev/base-contract.md` (local stack section) explains how to turn it on, with an example search template. It also says what the setting does: read-only GET requests to the listed hosts, never by default.

### 2. Topic filter ignores connecting words (Claude's call)

Superseded: topic matching is now by meaning; see 2026-12-22-topic-meaning-design.md.

In `research_video`, the required terms are the topic's words minus this fixed set:

`a, an, and, or, the, of, for, in, on, to, with, at, by, from`

If removing them would leave nothing, every word stays required. The match is otherwise unchanged: casefolded word sets over title plus summary. The comment above it says that this is lexical relevance, and that a word like "edge" can match in another sense.

### 3. The no-claims hold names its cause (Claude's call)

Superseded in part: the findings_unreviewed sentence was reworded in the final fix wave.

- The research run's job output carries `research_plan_status` when the run had a video intent. Its value is the research plan's own status: `topic_only`, `no_findings` or `findings_unreviewed`.
- `salience.api.dependencies.research_plan_status(output) -> str | None` reads it. It returns None for anything that is not one of those three strings.
- When research proposed no claims, the evidence gate's sentence follows the status. It replaces "Research produced no new claims to check.":

| status | sentence |
|---|---|
| `topic_only` | This cycle's research source cannot search for a video's topic, so there was no text to draft claims from. |
| `no_findings` | Research found no source that mentions the topic's main words, so there were no claims to check. |
| `findings_unreviewed` | Research found sources, but none had a short excerpt to draft claims from. |
| absent or other | Research produced no new claims to check. |

- The brief's hold, "The brief has no verified claims, so nothing can be written.", is unchanged.
- `docs/dev/base-contract.md` lists the three new sentences.

## Left to the builder

- How the orchestrator passes the research run's output (or its status) from `_research_claims` to the sentence choice.
- Test layout.

## How it will be checked

Restart the stack with live research on:

```bash
SALIENCE_DEV_LIVE_RESEARCH=1 \
RESEARCH_RSS_SEARCH_URLS='https://www.bing.com/news/search?q={topic}&format=rss&setlang={language}' \
RESEARCH_ALLOWED_DOMAINS=www.bing.com MOCK_PORT=8091 scripts/dev-local-stack.sh up
```

Then run the Edge AI prompt fresh with its own runner. Report each stage as it happens. A run that still finds nothing is reported as that, with the new sentence.
