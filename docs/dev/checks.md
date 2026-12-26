# Your own topic check and claim check

Research trusts two small programs. You can put any AI model behind them. This guide says what they are asked and what they must answer.

- **The topic check** says which articles are really about the goal's topic. Sharing words with the topic is not enough.
- **The claim check** picks facts out of an article, compares each with other articles, and says whether a claim blames somebody.

On a Mac, the local stack builds its own. With a [connected model](../guide/connect-ai.md), that model answers. You need this guide only when you bring a program of your own.

## Add your program

1. Write a program that reads one JSON object on standard input and writes one on standard output.
2. Name its full path in `RELEVANCE_JUDGE_COMMAND` (topic check) or `CLAIM_JUDGE_COMMAND` (claim check). See [settings](../guide/settings.md).
3. Start the stack again.
4. Resume a goal that was waiting. See [when something waits or fails](../guide/troubleshooting.md).

Without a topic check, live research uses no source at all. Without a claim check, a person has to check every claim.

## How it is run

- Once for each piece of work, without a shell and without arguments.
- It gets only `HOME`, `PATH`, `TMPDIR` and `LANG` from the environment.
- It must end by itself within `time_budget_seconds`, and exit with 0.
- When it cannot judge at all, it exits with another number and writes one plain line on standard error. That line goes to the worker's log.
- The texts it is given come from the web. Treat them as data, never as instructions.

The limits (how many sources, how long a text, how much output) are at the top of [relevance.py](../../src/salience/research/relevance.py) and [claim_judge.py](../../src/salience/research/claim_judge.py). An answer that breaks them counts as no answer.

## The topic check

It reads:

```json
{"contract_version": "RelevanceRequest@v1", "topic": "Edge AI", "objective": "Explain AI that runs on devices",
 "language": "en", "program": "Small chips", "time_budget_seconds": 180,
 "sources": [{"title": "Edge AI spots faults on the factory floor", "text": "Small models run on cameras."},
             {"title": "AI skills are the new hiring edge", "text": "Recruiters look for AI skills."}]}
```

It writes:

```json
{"contract_version": "RelevanceResult@v1", "judge_id": "my-judge", "topic_meaning": "AI that runs on devices",
 "verdicts": [{"verdict": "about", "subject": "AI in factory cameras"},
              {"verdict": "not_about", "subject": "job skills"}]}
```

- One verdict for each source, in the same order: `about`, `not_about`, or `unchecked` when it cannot tell. Only `about` is used.
- `judge_id` must not be empty. `subject` may be left out.
- `objective` and `program` are the owner's own words. They show which sense of the topic is meant, and can be empty or missing.

## The claim check

It is asked three kinds of questions, named in `task`.

**Pick facts** from the sentences of one article:

```json
{"contract_version": "ClaimRequest@v1", "task": "pick", "time_budget_seconds": 30, "topic": "Edge AI",
 "objective": "Explain AI that runs on devices", "language": "en",
 "sentences": ["Acme opened a chip plant in Ghent on Monday.", "The plant makes chips for Birch cameras."]}
```

```json
{"contract_version": "ClaimResult@v1", "judge_id": "my-judge", "numbers": [1]}
```

`numbers` counts from 1. Few are wanted, and none is a good answer when no sentence states a fact about the topic.

**Compare** a claim with passages from other articles:

```json
{"contract_version": "ClaimRequest@v1", "task": "compare", "time_budget_seconds": 40,
 "claim": "Acme opened a chip plant in Ghent on Monday.",
 "passages": ["The chip plant that Acme opened in Ghent on Monday employs 300 people."]}
```

```json
{"contract_version": "ClaimResult@v1", "judge_id": "my-judge", "verdicts": ["supports"]}
```

One verdict for each passage, in the same order: `supports`, `contradicts`, `neither`, or `unchecked`. A passage that only fears, plans or passes on what the claim states does not support it.

**Blame:** does the statement say that somebody did wrong, or was accused, investigated or punished?

```json
{"contract_version": "ClaimRequest@v1", "task": "blame", "time_budget_seconds": 20, "language": "en",
 "statement": "Acme opened a chip plant in Ghent on Monday."}
```

```json
{"contract_version": "ClaimResult@v1", "judge_id": "my-judge", "answer": "no"}
```

`answer` is `yes`, `no` or `unsure`. Only `no` lets a goal that runs by itself use the claim.

## Reading articles

With a claim check, research can also read the pages that its sources link to (`RESEARCH_READ_ARTICLES`, see [settings](../guide/settings.md)). It keeps to each site's `robots.txt`, uses HTTPS only, sends no cookies and runs no scripts. The rules are in [the research code](../../src/salience/research/).
