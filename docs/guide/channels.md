# A channel that runs itself

A channel makes one post after another about your field, chooses the topics itself and asks you before each post goes out.

First [start Salience and sign in](install.md). To keep a channel going, [keep Salience running](always-on.md).

## Start one

1. Start it, with a field and a place (`content base places` lists them).

```bash
content base channel start "Beekeeping" --to own-page
```

The answer holds its `goal_id`. Later you find it in `content base status`.

2. Say yes or no to each post. See [approvals.md](approvals.md).

```bash
content base approvals --status pending
```

Useful options when you start:

- `--every 1d`: how often one is made. `--at 07:00`: the time it is begun.
- `--form video`, `--form post`, `--form thread`: give it more than once for more kinds.
- `--post-at 18:00`: a time of day to try. Give up to four.
- `--time-zone Europe/Berlin`: the zone of these times.
- `--ask-first`: you also check the facts and video plans.

## How it picks topics

1. Your ideas come first.
2. Then topics from the articles it reads, and questions people ask under your posts.
3. Without any, it looks for one itself, and does not repeat its recent ones.

See the waiting topics:

```bash
content base ideas --channel GOAL_ID
```

Add one:

```bash
content base idea add "Solar roofs on schools" --channel GOAL_ID
```

Remove one, or make one right now (add `--as-text` for a post):

```bash
content base idea drop IDEA_ID
```

```bash
content base idea make IDEA_ID
```

## Timetable

Change how often it runs:

```bash
content base goal every GOAL_ID 2d --at 09:00 --time-zone Europe/Berlin
```

A time that was missed, for example while the computer slept, is not made up. When several posts wait for your yes, it makes no new ones until you answer.

Change its field, forms or times. This ends what you [allowed ahead](approvals.md#allow-some-steps-ahead-of-time).

```bash
content base channel change GOAL_ID --about "Urban beekeeping"
```

## Pause and stop

Pause the timetable. Work that has started goes on.

```bash
content base goal pause GOAL_ID
```

```bash
content base goal unpause GOAL_ID
```

Stop the channel and its unfinished work:

```bash
content base goal stop GOAL_ID
```

Start it again:

```bash
content base goal start GOAL_ID
```

## See how it goes

The report says what went out, how it does, what is planned and what needs you:

```bash
content base report --days 7
```

The calendar shows past and coming posts, and empty days:

```bash
content base calendar
```

See what it has learned. It tries different forms and times, and needs many posts before it can name a winner.

```bash
content base learned GOAL_ID
```

## Comments and replies

Salience reads comments by itself where the place allows it. It writes no reply by itself.

See the new ones:

```bash
content base comments
```

Answer one. What you write here is sent as it is.

```bash
content base comment reply COMMENT_ID "Thank you!"
```

A comment that needs no answer:

```bash
content base comment set-aside COMMENT_ID
```

A reply that an [AI agent](agents.md) wrote waits for you. List these, then send or drop it:

```bash
content base comments --waiting
```

```bash
content base reply yes REPLY_ID
```

```bash
content base reply drop REPLY_ID
```

## If it does not work

- **No new post:** run `content base status`. It may wait for your yes, or be paused.
- **A place shows no comments:** not every place can read them. See `not_read` in the output of `content base comments`.
- **More help:** [troubleshooting.md](troubleshooting.md).
