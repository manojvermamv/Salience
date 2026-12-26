# Your yes, your limits, and the stop button

This guide shows what Salience asks you, how to answer, how to set limits and how to stop everything.

First [start Salience and sign in](install.md). The [web page](agents.md) can answer requests and stop things too.

## What it asks, and when

- **Posting outside your computer:** always, unless you allowed it ahead.
- **Spending money:** always, at the price, unless you allowed it ahead.
- **Your own words** (`post-text`): always.
- **Posting to your own page:** always for what you order with `--to`, `--post-to` or a channel.
- **Facts and plans:** when you use `--ask-first`, or when the automatic check cannot say yes.

## Answer a question

1. List what waits.

```bash
content base approvals --status pending
```

2. Read one. You see exactly what would be made or posted.

```bash
content base approval show APPROVAL_ID
```

3. Say yes, with your reason.

```bash
content base approval decide APPROVAL_ID --approve --reason "Checked the sources"
```

Or say no:

```bash
content base approval decide APPROVAL_ID --reject --reason "Wrong topic"
```

To turn down one fact, add `--reject-claim CLAIM_ID`.

A question does not wait forever. When its time runs out, nothing is made or posted.

## Modes of a goal

A goal is a standing order, such as a channel. Its mode says who answers.

| Mode | How far it goes | Who says yes |
| --- | --- | --- |
| `research_only` | only research | nobody is asked |
| `draft` | makes it, never posts | an automatic check |
| `approval` | makes and posts | you, at every step |
| `sandbox_publish` | posts only to test targets or your computer | an automatic check |
| `autonomous` | makes and posts | an automatic check, but you for money and for posts that leave your computer |

```bash
content base goal mode GOAL_ID approval
```

The automatic check says yes only when real checks passed. When it cannot, you are asked.

## Allow some steps ahead of time

You can say yes in advance for one goal, with limits: how often, for how long, and where.

Allow posting:

```bash
content base allow GOAL_ID publish --place PLACE --times 10 --days 30
```

Allow replies that an AI agent writes:

```bash
content base allow GOAL_ID reply --place PLACE --times 20 --days 30
```

Allow making videos that cost money. `--most-micros` is the most for one video, in millionths of a dollar (`600000` is $0.60).

```bash
content base allow GOAL_ID create --most-micros 600000 --times 10 --days 30
```

See what is allowed, or take it back:

```bash
content base allowed GOAL_ID
```

```bash
content base take-back PERMISSION_ID
```

It also ends when it is used up, when its time is over, and when the goal is changed or stopped. Facts cannot be allowed ahead.

## Spending limits

- **One order:** add `--spend DOLLARS` to `make` or `story`. Without it, a video uses only free tools.
- **One goal, each month:** replace `1d` with how often it runs. The limit is in millionths of a dollar.

```bash
content base goal every GOAL_ID 1d --month-limit-micros 20000000
```

- **All video AIs and voices, each day:** `content artist limit 5`. See [connect-ai.md](connect-ai.md).

## What no mode can switch off

- Nothing is paid and no post leaves your computer without your yes, given then or ahead.
- A yes covers exactly what you saw. If it changed, you are asked again.
- A question that runs out is never a yes.
- An AI agent's answer is only advice to you.

## Stop everything

```bash
content base stop-all
```

This stops all goals and work, drops what is not yet posted and ends what you allowed ahead. Posts that are already out stay. To take one down (find its id in `content base report`):

```bash
content base post take-down POST_ID
```

## Start again

Nothing restarts by itself. Find the goals in `content base status`, then start each one that you want:

```bash
content base goal start GOAL_ID
```

Work that was stopped stays stopped.

## Let somebody else answer

This invites a person who can only read and answer. The token is shown once.

```bash
content base reviewer add robin
```

Their yes does not allow money or public posts, unless you add `--may-spend` or `--may-publish`. Remove them with `content base reviewer remove robin`.

## If it does not work

- **A decision is refused:** the thing changed since you read it. Read it again with `approval show`.
- **Stop-all lists work that goes on:** run `content base status` again after a while.
- **More help:** [troubleshooting.md](troubleshooting.md).
