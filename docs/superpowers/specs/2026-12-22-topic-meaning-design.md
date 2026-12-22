# Topic matching by meaning: design

Choices were delegated to Claude. This replaces Decision 2 (the word filter) of `2026-12-22-live-research-local-design.md`.

## Why

In the live Edge AI run, the only claim came from an article about job skills ("new hiring edge"). The filter compares words, so it kept that article and dropped "Middle East sees rising Edge AI deployments".

The owner's requirement:
- A source counts only if it is really about the goal's topic.
- Off-topic sources are dropped before any claim is drafted, and the timeline says why in plain words.
- It works in fixture mode with no paid calls.
- A real model can be swapped in later.

## What was measured (64 real headlines, 2026-12-22, macOS 27.3)

| Approach | Result |
|---|---|
| Built-in sentence embeddings | Rated the job-skills article closer to the topic than real edge AI news |
| On-device model, given only the niche label | Accepted the job-skills article |
| On-device model, given a definition it wrote from the goal, then asked whether each article informs that topic | No wrong yes on three topics (edge AI, jaguars, Python); 11 of 12 on-topic articles it judged were right |

It refuses some harmless articles as "sensitive" (6 of 29). It takes about 0.8 s per article, one at a time.

## Approaches

- **Better word rules (phrases, synonyms, sense lists).** Rejected. They still match words, and every new ambiguous word needs a new rule.
- **Embeddings.** Rejected on the measurement above.
- **A judge that reads for meaning, behind a small contract.** Picked. On this Mac the judge is the system's own on-device model: free, local, no account.

## Decisions

1. **Contract.** `salience.research.relevance.RelevanceJudge` takes a topic (label, objective, language) and source texts, and returns one verdict each: `about`, `not_about` or `unchecked`. It also returns what each source is about and the meaning it gave the topic.
2. **Swappable by setting.** `RELEVANCE_JUDGE_COMMAND` is the absolute path of a program that reads one JSON request on stdin and writes one JSON result on stdout. Any model can sit behind it. It runs without a shell, and it gets none of the worker's secrets.
3. **Fail closed.** Only `about` counts. With no judge, or a judge that fails, no source is used, and the person is told the check could not run. There is no fallback to words.
4. **Words only pick candidates.** `research_video` keeps an item that has any main word of the topic, to save judging. That is never the decision. At most 20 candidates are judged, those with the most main words first. The number not looked at is recorded.
5. **Every goal.** Goals without a video intent are checked too, against their niche. A finding without any text (the offline fixture source) is not judged; it cannot give a claim, and those runs behave as before.
6. **One record.** The job output carries `research_relevance`. The base builds its sentences from it, and the left-out sources go in the event's detail.
7. **Liveness.** Judging takes longer than today's fetch limit. The fetch activity sends heartbeats, so a dead worker is still noticed within 10 seconds while a live one gets 120.
8. **Local stack.** Live research needs a judge. `up` builds the on-device one when the setting is empty, and refuses with a plain reason if this Mac cannot run it.

### `research_relevance`

```json
{"outcome": "kept | none_about_topic | not_checked",
 "judge_id": "…", "topic_meaning": "…",
 "found": 12, "about": 5, "not_about": 5, "unchecked": 2, "not_considered": 0,
 "left_out": [{"title": "…", "source_uri": "…", "verdict": "not_about", "subject": "…"}]}
```

- `found` is the number of candidates judged.
- `kept`: at least one is `about`. `none_about_topic`: none is, and at least one is `not_about`. `not_checked`: no judge ran, or every candidate is `unchecked`.
- `left_out` holds at most 20 entries. Titles and subjects are cut to 200 characters. URLs lose user info, query and fragment.

### Sentences (verbatim)

| Case | Held or finished | Sentence |
|---|---|---|
| All kept | finished | `Research finished. All 5 sources were about the topic.` (one: `Research finished. The one source was about the topic.`) |
| Some left out | finished | `Research finished. 5 of 12 sources were about the topic; the other 7 were left out.` (one left out: `the other one was left out.`) |
| None about it | held at research | `Research found 11 sources, but none was about the topic, so there was nothing to draft claims from.` (one: `Research found one source, but it was not about the topic, so there was nothing to draft claims from.`) |
| Not checked | held at research | `Research could not check whether its sources are about the topic, so it used none of them.` |

"was"/"were" follow the number: `1 of 12 sources was about the topic; the other 11 were left out.`

If some sources could not be checked, the finished and none-about sentences are followed by ` 2 could not be checked.` (one: ` One could not be checked.`)

## Non-goals

Fact-checking (a source can be on topic and wrong); ranking by quality; paid models; the full rebuild asked for separately.
