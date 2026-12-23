# Goals that keep going by themselves, and stay in hand

## Why

An unattended goal still needs a person today. A feed that is down for a minute holds a cycle until someone resumes it. Every cycle is started by hand. The automated reviewer is a stand-in that always says yes. And the record of who decided what could be changed by anyone who can write to the database without it showing.

It builds on ideas 7 and 8 of [what other projects do well and badly](../../research/2026-12-23-open-source-lessons.md).

## Goals

- A passing problem fixes itself. A lasting one asks one clear question, once.
- A goal can run on a timetable, within a monthly limit, without piling up.
- The automated yes is earned: it rests on checks that really ran.
- A person who trusts a kind of step can allow it ahead of time, within limits, and take that back at any moment.
- It is always clear who or what decided, and the record shows it if it was changed.

## Not in this design

Several owners or roles, spending across workspaces, and a user interface.

## Never

- A paid step repeated because of an automatic retry.
- The same question asked again while its first is open, or after it was answered.
- A stopped goal starting again by itself.
- An automated decision recorded as a person's.
- "Finished" said about something that gave up.

## Approaches

For passing problems: retry everything the same way (simple, but repeats what will never work and hides what is wrong); ask a model what to do (cannot be predicted, costs); or **sort by cause in code, with a fixed next step for each** (chosen).

For the automated reviewer: a model alone (can be talked into a yes); rules alone (cannot judge meaning); or **rules over results that the meaning checks have already produced** (chosen). The judges for topic, claims and pictures say what they saw, and plain code decides.

## How it works

### When a step cannot go on

Every hold gets a cause, and the cause decides what happens next:

| Cause | Examples | Next |
| --- | --- | --- |
| `passing` | a feed or service is down or busy, a worker restarted | tried again by itself after 1, 10 and 60 minutes, or when the service said; then it becomes `needs_owner` |
| `needs_setup` | no judge, no tool, a refused key | told once; tried again by itself when the check for that part passes |
| `needs_owner` | an unknown charge or post, no clip found after all tries, a request that ran out | asked once, with what was tried and the possible answers |
| `nothing_to_do` | no source about the topic, every claim turned down | the cycle ends as `ended_empty`, with why. On a timetable the next one starts at its time |

Trying again never repeats finished or paid work; steps go on from what is kept. Automatic tries are counted apart from the owner's own resumes. The older creative step for goals without a video intent is never tried again by itself, because each try there is a new paid run. Posting does its own trying again; the base does not add to it. The timeline says "Trying again at 14:20 (2 of 3)." instead of nothing. Status shows held cycles by cause, so what needs the owner is not lost among what does not.

### Timetable

A goal can have `every` (hours or days, at least 1 hour), an optional time of day with its time zone, and `month_limit_micros`. At its time a new cycle starts if the goal is not stopped, none of its cycles is unfinished, and the month's limit still covers one cycle. If not, that time is skipped and the reason noted; missed times are never caught up. Three starts in a row that were skipped or whose cycles ended without a result pause the timetable and ask the owner, so one unanswered hold is never a silent standstill. Reaching the month's limit is no such failure: the owner is told once, those starts do not count towards the three, and the timetable goes on by itself in the new month. Holding, stopping and pausing are different words everywhere: `paused` concerns only the timetable.

### The automated reviewer

It looks only at results in the record and says yes or gives its reason:

- **Evidence:** each claim has its proof. `disputed` claims are dropped. No claim judge means it asks a person.
- **Create:** the plan passed its checks, uses only allowed tools, and one take of everything fits the cycle's limit.
- **Publish:** every required check of the finished file passed, the file is the one that was checked, rights are complete, and no place has a problem.

A no caused by a failed check holds the cycle with its cause, so a finished video is kept when, say, a key has run out; only a person's no ends it. Disputed claims are taken out before the request is made, so one of them does not sink the others.

It is recorded as `checks`, not as a person or a model. The stand-in that always says yes stays only for the fixture without judges, and its name says what it is.

### Allowing ahead of time

At the create or publish gate a person can answer "yes, and from now on for this goal", with limits: at most this price for each cycle, at most this many times, until this date (90 days at most), and for publishing only these places. It is used only when the automated reviewer would also say yes, is recorded as `allowed ahead by owner`, and ends when used up, expired, taken back, or when the goal's settings change.

### The record

Each decision, start of a paid or public action, its outcome, and each stop is written as an entry that holds the hash of the entry before it. `content base record check` walks the chain and names the first entry that does not fit. The latest hash is also written to the log and into each notification, so that a rewritten chain can be noticed from outside the database.

### Stop, proven

Stop-all's answer lists for each piece of work: stopped, cannot be stopped (with what it may still cost), or already out (a live post, with how to take it down). `all_quiet` is true only when each worker has confirmed. A stop is final for its cycles; starting a goal again starts new ones.

## In the base

- `GoalFields`: `every`, `at`, `time_zone`, `month_limit_micros`.
- Tables: `base_permissions`, `base_record`; columns `next_start_at`, `timetable_paused_reason` on goals and `retry_at`, `hold_cause` on cycles.
- New: `content base goal every|pause|unpause`, `content base allow|allowed|take-back`, `content base record check`.

## Decisions made for the owner

- Three tries over about 70 minutes: long enough for most outages, short enough to matter the same day.
- One unfinished cycle at a time for a goal on a timetable, so work and requests never pile up.
- Allowing ahead always has an end date.
- No reminder more than once: one notification when asked, one at half its time, one when it ran out.

## Done when

1. A feed that is down for 5 minutes delays a cycle and nobody is asked. One that stays down asks once.
2. A goal on an hourly timetable, with the clock moved ahead, runs 3 cycles unattended, skips one that would overlap, and stops at its month's limit.
3. Restarting everything in the middle of a wait keeps the time of the next try.
4. With real judges, an automated yes names the checks it rests on, and one failed check gives a no with its reason.
5. A permission is used within its limits and refused just past each of them, after its date, and after a change of the goal.
6. Changing one entry in the database is found by the record check.
7. Stop-all during a video with a paid stand-in job lists what could not be stopped, and later what it cost.
