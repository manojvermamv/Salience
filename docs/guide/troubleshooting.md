# When something waits or fails

Find what you see, check it, and fix it.

## First look

1. Load your token.

```bash
export CONTROL_PLANE_TOKEN=$(cat ~/.local/share/salience/dev/token)
```

2. See what needs you. Each item says why, and gives its `cycle_id`. A cycle is one run of a goal.

```bash
content base status
```

3. Read what happened, step by step.

```bash
content base cycle show CYCLE_ID
```

4. A held cycle waits for you. Fix the cause, then let it go on. Each step can be resumed only a few times.

```bash
content base cycle resume CYCLE_ID
```

Or end it.

```bash
content base cycle end CYCLE_ID
```

The page has the same as "Go on" and "Stop" (`content base open`).

## Look up your problem

| What you see | Check | Do |
| --- | --- | --- |
| A goal "needs you" | Is it a question? `content base approvals --status pending` | Answer it ([your yes](approvals.md)) |
| A goal is "held" | `content base cycle show CYCLE_ID` | Fix the cause, then resume. A passing fault is tried again by itself |
| "Line ... was not heard as it is written" | The line and what was heard | Change the line: `content base video set-line VIDEO_ID NUMBER "new words"`. Or, after you listened, `content base video confirm-words VIDEO_ID` |
| A shot "could not be made" | The reason in the message | Change what it shows: `content base video set-shot VIDEO_ID NUMBER "what to show"` |
| The words do not fit the length | The message gives the seconds | Shorten a line, or order a longer video |
| Research finds nothing, or uses no source | `scripts/dev-local-stack.sh status` shows "live research" | Set up research ([settings](settings.md)), try a clearer topic, then resume or start again |
| No video is made | `content base tools`, and the "studio" line of `scripts/dev-local-stack.sh status` | Fix the reason shown: often FFmpeg is missing, or `SALIENCE_DEV_LIVE_STUDIO` is not `1`. Restart |
| A video is shorter than ordered | Its notes: `content base video show VIDEO_ID` | There were not enough checked facts that fit. Choose a broader topic, or a shorter length |
| A video has few facts, or facts beside the topic | `content model status`: is `work` set to `none`? | No brain answered, so this computer's own checks did the work. Sign in to an agent program or choose a model ([connect an AI](connect-ai.md)), then make it again |
| A research tool is not used | `content research status`, then `content research test` | Connect it and switch it on ([research tools](research-tools.md)). It is asked only while research uses the internet |
| A line or fact was left out | The plan: `content base approval show APPROVAL_ID` lists what is not told, and why | Change the topic or length, or change a line yourself |
| A place cannot be used | `content base places` | Set what `why_not` asks, then restart ([places](connect-networks.md)) |
| A connected model does not answer | `content model status`, then `content model test` | Check the key and the limit for a day. For an agent, keep `content model questions --wait 3600` running |
| A voice or video AI fails | `content artist status`, then `content artist test` | Check the key, the account and the limit for a day |

`VIDEO_ID` is the `production_id` that `content base status` and `content base cycle show` give.

## Salience does not run

1. Look at the parts.

```bash
scripts/dev-local-stack.sh status
```

2. With the service, look at it too.

```bash
scripts/service.sh status
```

3. Start what is missing.

```bash
scripts/dev-local-stack.sh up
```

4. Still not running? Read the newest lines of the logs in `~/.local/share/salience/dev/logs`, such as `api.log`, `worker.log` and `service.log`.

## A port is already used

Choose another port, then point the command line to it.

```bash
API_PORT=8001 scripts/dev-local-stack.sh up
```

```bash
export SALIENCE_CONTROL_URL=http://127.0.0.1:8001
```

For the other parts, use `PG_PORT` or `TEMPORAL_PORT`. With the service, save the new port and install again ([settings](settings.md)).

## "401" or "403"

- 401: the token is wrong or missing. Load it again (step 1 above). On the page, run `content base open`.
- 403: this token may not do that. Only the owner may, not an agent or a reviewer.

## Still stuck

Read [what works today](../../README.md#what-works-today). Something may not be proven yet.
