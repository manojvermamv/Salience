# The base: rules and API

This guide explains the rules that all work goes through, and how to call them from your own program.

The code is in [src/salience/base/](../../src/salience/base/). For everyday use, read [your yes](../guide/approvals.md), [make something](../guide/make.md) and [channels](../guide/channels.md) instead.

## Goals and cycles

- A **goal** says what to make, for whom, where it goes and what it may cost. Its fields are in `GoalSpec` in [contracts.py](../../src/salience/base/contracts.py).
- A **cycle** is one round of work for a goal, from research to posting. It has a stage, a state, and a timeline in plain sentences.
- A **run** is a piece of work in the worker that a step of the cycle started.

[orchestrator.py](../../src/salience/base/orchestrator.py) moves cycles forward, and [steps/](../../src/salience/base/steps/) has the steps. The API does this in the background. `BASE_RUNNER_ENABLED=false` turns that off.

## Modes and gates

A cycle stops at three gates:

| Gate | The question |
| --- | --- |
| `evidence` | May these claims be used? |
| `create` | May exactly this plan be made, at this price? |
| `publish` | May exactly these posts go out? |

The goal's mode says how far a cycle goes and who answers:

| Mode | Goes up to | Who answers |
| --- | --- | --- |
| `research_only` | research | nobody is asked |
| `draft` | the finished work; nothing is posted | the automated checks |
| `approval` | posting | a person, at every gate |
| `sandbox_publish` | posting, only on this computer or to a sandbox account | the automated checks |
| `autonomous` | posting | the automated checks |

- `overrides` in a goal puts a person at one gate, for example `{"evidence": "person"}`. It can only make a goal stricter.
- The automated checks are plain code that looks at what is on record. They ask no model. What they cannot answer goes to a person.
- For money, and for posts that leave this computer, a person is asked in every mode.

The rules are in [policy.py](../../src/salience/base/policy.py), [checks.py](../../src/salience/base/checks.py) and [steps/gates.py](../../src/salience/base/steps/gates.py).

## What no mode can switch off

- **Only a person allows spending,** now or ahead of time. [spending.py](../../src/salience/base/spending.py)
- **Only a person lets a post leave this computer,** now or ahead of time. This is asked again in the step that begins each send. [going_out.py](../../src/salience/base/going_out.py)
- **A yes covers exactly what was shown.** Each request has a hash, `subject_sha256`. If the content changed, the decision is refused.
- **Words of your own** need a person's yes wherever they go, since nothing has checked them.
- **A claim that a person turned down is never said.** This is asked again right before posting. `why_not_said` in [claims.py](../../src/salience/intelligence/claims.py)
- **No answer is never a yes.** A request that runs out holds the cycle.
- **A stop begins nothing new.** It cannot undo a post that is out, or a paid job that a service no longer stops. The status shows what still goes on. [panic.py](../../src/salience/base/panic.py)

## Spending

- Amounts are in micros: a million is one US dollar.
- `max_cycle_spend_micros` is the most for one cycle. Above zero, the goal also needs a `creative_budget_id`, which is the budget for the whole goal.
- Each cycle gets a budget of its own. What it did not use goes back to the goal when it ends. [budgets.py](../../src/salience/base/budgets.py)
- With zero, only free tools are used.
- The request at the `create` gate shows `most_micros`, the most that the plan can cost with every further try.

## When a step cannot go on

The cycle is then `held`, and `hold_cause` says why:

| Cause | What happens |
| --- | --- |
| `passing` | Something is down or busy. It is tried again by itself, a few times |
| `needs_setup` | Something has to be connected or set. The owner is told once, and it goes on when that works |
| `needs_owner` | Only the owner can settle it. They are asked once |
| `nothing_to_do` | There is nothing to work with. The cycle ends as `ended_empty` |

The owner can let a held cycle go on:

```bash
.venv/bin/content base cycle resume CYCLE_ID
```

Or end it:

```bash
.venv/bin/content base cycle end CYCLE_ID
```

Only research is begun anew by itself. At every other step, an automatic try only looks again, so nothing is paid or posted twice. A new reason counts as `needs_owner` until somebody adds it to [holds.py](../../src/salience/base/holds.py).

## Timetable

`every`, `at` and `time_zone` let a goal start cycles by itself. `month_limit_micros` limits what they cost in a month.

- A time that was missed is not caught up.
- A plain goal has one cycle at a time. A channel may have a few.
- After several starts in vain the timetable pauses and asks the owner.

The rules are in [timetable.py](../../src/salience/base/timetable.py) and [starts.py](../../src/salience/base/starts.py).

## Allowing ahead

The owner can allow `create`, `publish` or `reply` for one goal, with a limit on uses, days, cost and places. Claims cannot be allowed ahead.

Such a permission ends when it is used up or over, when it is taken back or replaced, when the goal's settings change, and when the goal is stopped. A change of the timetable does not end it. It is asked again at the moment of paying or sending. The rules are in [permissions.py](../../src/salience/base/permissions.py); how to use it is in [your yes](../guide/approvals.md).

## The record

Decisions, permissions, stops, and everything paid or posted are written into a record. Each entry holds the hash of the one before, so a changed or missing entry shows:

```bash
.venv/bin/content base record check --workspace-id WORKSPACE_ID
```

Somebody who can write to the whole database could write the whole record anew. To notice that, note the number and hash of an entry from the API's log, and give them with `--seq` and `--sha256`. The code is in [record.py](../../src/salience/shared/record.py).

## People and tokens

| Who | How they are known | What they may do |
| --- | --- | --- |
| Owner | `CONTROL_PLANE_TOKEN` | Everything |
| Reviewer | A token of their own, shown once when they are invited | Read, and answer requests. Their yes to spending or to posting outside counts only if they were invited for that |
| Agent | Somebody's token, and its own name in the header `X-Salience-Agent` | What that token may do, but it is no person: its answer to a request is only advice |

An agent also cannot allow anything ahead, invite people, or start a stopped goal again. A program that acts by itself should always send this header.

## The API

Every route of the base is under `/v1/base`. Send the token with each request:

```bash
export CONTROL_PLANE_TOKEN=$(cat ~/.local/share/salience/dev/token)
```

```bash
curl -s -H "Authorization: Bearer $CONTROL_PLANE_TOKEN" http://127.0.0.1:8000/v1/base/home
```

The web page signs in with a cookie instead; see [sessions.py](../../src/salience/api/sessions.py).

The running API lists every route with its fields:

```bash
curl -s http://127.0.0.1:8000/openapi.json
```

The main groups:

| Routes under `/v1/base` | What they are for |
| --- | --- |
| `/home`, `/status`, `/report`, `/calendar` | See what goes on |
| `/videos`, `/texts`, `/slides`, `/stories`, `/words` | Order something |
| `/channels`, `/ideas` | Channels and their topics |
| `/goals`, `/runs`, `/cycles` | Goals with all their settings, and their cycles |
| `/approvals`, `/permissions`, `/reviewers` | Who allows what |
| `/places`, `/posts`, `/comments`, `/replies` | Posting and answering |
| `/tools`, `/scenes`, `/library`, `/files` | What videos are made with |
| `/record/check`, `/notifications` | Look back |
| `/stop-all`, `/stop-everything` | Stop one workspace, or all of them |

The routes are in [api/routes/](../../src/salience/api/routes/). A few things to know:

- An order is answered before it is done. Ask for the cycle to see how it goes.
- Ids are UUIDs. An unknown one is a 404, a wrong field is a 422, and something that changed meanwhile is a 409.
- To decide a request, read it first and send its `subject_sha256` back.
- When the connection breaks, the order may have arrived. Look at `/home` before you send it again.

Outside `/v1/base` there is little: setting up a workspace and a program, reading what research found (`/v1/intelligence`), and a test job (`/v1/jobs`). Do not start new work there.

Set `BASE_NOTIFY_WEBHOOK_URL` to have notifications sent to an address of yours. What waits or could not be delivered is shown by:

```bash
.venv/bin/content base notifications
```

## From Python

[sdk/base.py](../../src/salience/sdk/base.py) has a typed client. Each method calls one route:

```python
import os

from salience.sdk.base import BaseClient

client = BaseClient("http://127.0.0.1:8000", os.environ["CONTROL_PLANE_TOKEN"], agent="my-program")
for request in client.list_approvals("pending"):
    print(request.summary)
```

Leave out `agent` only when a person decides what the program does.

## From the terminal

[base_cli.py](../../src/salience/base_cli.py) has the same as commands, and most of them print JSON:

```bash
.venv/bin/content base --help
```

`SALIENCE_CONTROL_URL` names the API when it is not at its usual address.

## Add a rule or a route

1. Write the rule in the file that already decides such things, and ask it from there everywhere.
2. Keep the stores in memory and in PostgreSQL alike. Shared test cases compare many of them.
3. For a new route, add a method to the client, a command to the CLI if people need it, and a tool to [base_server.py](../../src/salience/mcp/base_server.py) if agents need it.
