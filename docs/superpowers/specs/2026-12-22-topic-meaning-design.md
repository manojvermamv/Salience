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

It declines some articles (6 of 29). The error text calls them "sensitive", but the model's own explanation is that it is unsure how to compare the two. It takes about 1 s per article, one at a time.

**Corrected after review, 2026-12-22.** The off-topic articles above used the other meaning of a word, or had nothing to do with the topic. An independent reviewer then tried another thing of the same kind, and the single question accepted 13 of 70 off-topic texts (BMW for Jaguar, Go for Rust). The judge now asks a second, stricter question about every source the first one accepts, and both must say yes.

## Approaches

- **Better word rules (phrases, synonyms, sense lists).** Rejected. They still match words, and every new ambiguous word needs a new rule.
- **Embeddings.** Rejected on the measurement above.
- **A judge that reads for meaning, behind a small contract.** Picked. On this Mac the judge is the system's own on-device model: free, local, no account.

## Decisions

1. **Contract.** `salience.research.relevance.RelevanceJudge` takes a topic (label, objective, language) and source texts, and returns one verdict each: `about`, `not_about` or `unchecked`. It also returns what each source is about and the meaning it gave the topic.
2. **Swappable by setting.** `RELEVANCE_JUDGE_COMMAND` is the absolute path of a program that reads one JSON request on stdin and writes one JSON result on stdout. Any model can sit behind it. It runs without a shell, and it gets none of the worker's secrets.
3. **Fail closed.** Only `about` counts. With no judge, or a judge that fails, no source is used, and the person is told which it was. There is no fallback to words.
4. **Words never decide.** At most 20 sources are judged. Words only decide which are judged first when there are more: those with the most main words of the topic. The rest are recorded as not looked at.
5. **Every goal.** Goals without a video intent are checked too, against their niche. The offline fixture source gives findings without text; they pass as before. An outside source without readable text cannot be checked, so it is never used.
6. **One record.** The job output carries `research_relevance`. The base builds its sentences from it, and the left-out sources go in the event's detail.
7. **Liveness.** Judging takes longer than today's fetch limit. The fetch activity sends heartbeats, so a dead worker is still noticed within 10 seconds while a live one gets 120.
8. **A stop stops research.** Stopping a goal, ending a cycle and stop-all ask a running research step to stop, as they do for creative work. The workflow cancels the reading in progress, which ends the judge program, and nothing from it is stored. Until the run has ended, the status lists it and is not quiet. When the request fails to go out, stopping again asks again.
9. **Old evidence does not count.** A claim from a judged run rests only on sources that were judged. It does not reuse a claim recorded before sources were judged, with one exception: a claim turned down then stays turned down, so nobody is asked again.
10. **A failed feed is not an empty one.** When nothing was found and any feed failed, the step ends with the feed's error. When other feeds gave sources, the failure is logged.
11. **Local stack.** Live research needs a judge. `up` builds the on-device one when the setting is empty, and refuses with a plain reason if this Mac cannot run it.

### `research_relevance`

```json
{"outcome": "kept | none_about_topic | undecided | no_judge | check_unavailable | no_text",
 "judge_id": "…", "topic_meaning": "…",
 "found": 60, "about": 5, "not_about": 13, "unchecked": 2, "not_considered": 40,
 "left_out": [{"title": "…", "source_uri": "…", "verdict": "not_about", "subject": "…"}]}
```

- `found` is every source that needed checking, and always equals `about + not_about + unchecked + not_considered`.
- `unchecked`: the judge could not tell, the check did not run, or an outside source had no readable text. `not_considered`: beyond the 20 judged.
- `outcome`, first match: `kept` when any is `about`; `none_about_topic` when any is `not_about`; `no_text` when no source had text; `no_judge` when none is set; `check_unavailable` when the judge failed; else `undecided`.
- `left_out` holds at most 20 entries, never the ones not looked at. Titles and subjects are cut to 200 characters. Addresses lose user info, query and fragment, and are cut to 500. None keeps control or direction-changing characters.
- The refusal code is `research_none_about_topic` for that outcome and `research_relevance_not_checked` for the last four.

### Sentences (verbatim)

"Reasons" joins the parts that are above zero, in this order, with commas and a final "and": `13 were about something else`, `2 could not be checked`, `40 were not looked at`. One is singular: `1 was about something else`, `1 could not be checked`, `1 was not looked at`.

| Case | Sentence | With one source found |
|---|---|---|
| All used | `Research finished. All 5 sources it found were about the topic.` | `Research finished. The one source it found was about the topic.` |
| Some used | `Research finished. It used 5 of the 60 sources it found: 13 were about something else, 2 could not be checked and 40 were not looked at.` | |
| `none_about_topic` | `Research found 11 sources but could use none of them: 8 were about something else and 3 could not be checked.` | `Research found one source but could not use it: it was about something else.` |
| `undecided` | `Research found 3 sources but could not tell whether any was about the topic, so it used none of them.` | `Research found one source but could not tell whether it was about the topic, so it was not used.` |
| `no_judge` | `Research found 12 sources, but no program is set to check that they are about the topic, so it used none of them.` | `Research found one source, but no program is set to check that it is about the topic, so it was not used.` |
| `check_unavailable` | `Research found 12 sources, but the check that they are about the topic failed, so it used none of them.` | `Research found one source, but the check that it is about the topic failed, so it was not used.` |
| `no_text` | `Research found 3 sources, but none had text to check, so it used none of them.` | `Research found one source, but it had no text to check, so it was not used.` |
| Nothing found (`no_findings`) | `Research found nothing for this topic, so there were no claims to check.` | |

The first two finish the step; the others hold the cycle at research. When `undecided` leaves some not looked at, add ` 40 were not looked at.`

The judge's time budget is 40 s: 60 s for feeds and 43 s for judging fit the agent's 110 s and the activity's 120 s.

## Non-goals

Fact-checking (a source can be on topic and wrong); ranking by quality; paid models; the full rebuild asked for separately.
