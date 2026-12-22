# Posting to several places, and learning from what happened

## Why

A finished video ends at the publish gate. The publishing code that exists serves one platform and a formal qualification, and is frozen. The base needs its own simple way to put a video somewhere, know for certain whether it is there, take it down, and use the results for the next one.

It builds on ideas 2, 7, 9 and 10 of [what other projects do well and badly](../../research/2026-12-23-open-source-lessons.md).

## Goals

- One yes, or one unattended cycle, puts a video in each place the goal names, once.
- Adding a place is one new plug-in.
- Rule problems show up while they can still be fixed: when the video is planned, at the publish gate, and just before sending.
- The record never says "posted" when it is not, or "failed" when it may be live.
- Results are compared fairly, and "not enough results yet" is a normal answer.
- A full cycle can be proven for real without an account: the owner's own page on this machine is a real place.

## Not in this design

Paid promotion, replies and comments, several accounts on one platform for one goal, and buying followers or views in any form. Real posts to outside platforms need the owner's account and yes; until then those plug-ins are proven only against stand-in services, and the record says so.

## Never

- A second send while the outcome of the first is unknown.
- A placeholder number shown as a result.
- "Taken down" said about our record while the post is still live.
- A post without the label that says it was made with AI, where the platform has one and AI made the picture or the voice.

## Approaches

1. **Thaw the frozen publishing code.** It holds much that is good, but is shaped by one platform and by formal evidence. Rejected; it stays frozen.
2. **Use an outside scheduler's service.** One more account that can post, and their record instead of ours. Rejected.
3. **A small posting part with one contract for places.** Chosen, shaped like the studio's tools so that both are learned once.

## Parts

| Part | Job |
| --- | --- |
| `posting/contracts.py` | What a place is and the calls it answers |
| `posting/rules.py` | Each platform's limits as dated facts: value, source, day it was read |
| `posting/ledger.py` | One row for each video and place; what was sent, what came back |
| `posting/sender.py` | Checks, sends once, finds out what happened, takes down |
| `posting/places/` | `own-page` (real, on this machine), `youtube`, `mastodon` |
| `posting/results.py` | Numbers over time, fair comparison, what to try next |

### A place

`card` (name, rules, whether a post can be found again, taken down, and gives numbers; what secrets it needs; what a post costs), `check` (free: is the account usable, for whom, does it still have its permissions), `problems(post)` (free: what this place would refuse), `send(post, key, notes)`, `look(handle)`, `remove(handle)`, `numbers(handle)`.

`notes` is where a place writes down each number a platform gives, such as an upload address, before its next call, so a send can go on after a crash instead of starting again.

### A post's life

`planned` → `sending` → `delivered` (the platform has it and is working on it) → `live`; or `refused` with the reason; or `unknown`; later `removed`.

Before the first outside call the row is saved as `sending` with its key. If the answer is lost, the place is asked in the best way it offers: the same key again where that is safe; the upload's or job's own state; the account's latest posts, matched by the key's short mark or by title and length. If none can tell, the row is `unknown`, nothing is sent again by itself, and the owner is asked once: it is there (with its address), or it is not (then it may be sent again).

The yes at the publish gate covers the finished file, the title and text, the places, who can see it and when. Any change needs a new yes.

### When

At once, or at a time. An hour before a planned time everything is checked again, and a problem is told then. A time that passed while the system was off is not caught up silently: up to 2 hours late it is sent, later it is held and the owner is told.

### What the numbers are used for

Numbers are read by the post's age: at 1, 6, 24 and 72 hours, 7 and 28 days; a failed reading is tried again later and never shown as zero. Every reading is kept with its time.

Two things vary between videos, one at a time: how a video opens (a question, a fact, or straight into the scene) and its pace. After each post reaches 72 hours, its result is its views, or watched share where known, against the middle value of the goal's last 10 posts in the same place. A choice is called better only with at least 10 posts each and a clear difference that a rank test finds no more than 1 time in 20 by chance; until then the least tried comes next. After that, 1 video in 5 still tries another. Every choice is written down with the numbers behind it: "Opened with a question, because that has been tried least (3 of 10). Not enough results yet to say what works."

## In the base

- A goal's `places`: a list of place, who can see it, and an optional time.
- The publish gate's request holds the video's hash, title, text, label, places and problems found (none, or it is not opened). The publication step sends and waits for `live`.
- Status and stop: a stop before sending cancels; after sending it says what is live and offers to take it down, which is its own command. It never takes down by itself.
- New: list places and whether each works; show posts and numbers; take a post down; answer an unknown one; show what has been learned.
- Tables: `base_posts`, `base_post_numbers`, `base_choices`.

## Decisions made for the owner

- **`own-page`** is a folder with one page per video, a list page and a feed, served by the same API at `/watch` on this machine only. It counts plays that lasted 3 seconds. It is not reachable from outside unless the owner puts it there.
- **YouTube and Mastodon first**: one with uploads that can go on after a break, one where the same key is safe to repeat. Between them they need every part of the contract.
- **Nothing is public by default.** YouTube posts start as private; the goal must say otherwise.
- **Views in the first 72 hours** decide, because every place has them.

## Done when

1. An unattended goal ends with its video on `own-page`, playing in a browser, with its text, credits and AI label; a second run of the same step makes no second post.
2. Killing the worker at each point of sending ends in one post, or in `unknown` with one question.
3. Against stand-in YouTube and Mastodon services: a lost answer, a broken upload, a refused token, a rule problem, a removal, and numbers all end in the right state.
4. Taking a post down removes the page, and the record says so only after looking.
5. Learning says "not enough results yet" with few posts, finds a real difference in made-up numbers that have one, and finds none in numbers that have none.
