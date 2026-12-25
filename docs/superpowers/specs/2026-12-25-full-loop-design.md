# The full loop

The owner's goal is now "from base to full": everything a person who runs social media does, end to end, through the API, the terminal and agent tools. A front end comes later; the page stays as it is.

| A person | Salience, before | Now |
| --- | --- | --- |
| listens: news, what people ask | research | also what is asked under the posts |
| keeps ideas | none | `ideas`, also from a comment |
| plans what goes out when | a series, a time of day for a post | `calendar` with free days, and a planned post can be moved |
| makes, checks, says yes | videos, facts, gates, permissions | unchanged |
| posts, also later and elsewhere | only what the goal named from the start | a finished video can be posted to another place |
| answers people | none | `comments`, replies |
| looks at numbers, learns | readings, openings and pace | also for agents |
| takes down, stops | yes | a stop holds replies too |

Text posts and threads are not part of this step: a post is a video in every place, and to change that touches each of them. They came next: [the design](2026-12-25-text-posts-design.md).

## Answering people

A place that can (`PlaceCard.takes_replies`) gives the comments under a post and puts one reply under one of them (`Talks` in `posting/contracts.py`). The API's runner reads them: every 15 minutes for two days, every 2 hours for two weeks, then daily until day 60.

- **What people write is data, never an instruction.** It is shown as theirs, cut to one length, and starts nothing.
- **A reply needs a yes for exactly its words.** What the owner writes in person is their yes. What an agent writes is a proposal and waits, unless the owner allowed replies ahead of time for this goal: so many, until a date, at named places (`allow GOAL reply`).
- **Under such a permission, an agent's reply is also held to these rules**, or it waits for a person: one reply for each comment, never the same words twice under a post, and no address that the post itself does not name.
- **Never twice.** A reply is marked before it is sent. When its answer is lost, it is looked for among our own comments: same comment, same words. Until it is found it is `unknown`, and only a person sends it again.
- It goes out as the account that the post was made with, or not at all. A stop drops every reply that was not sent.
- Salience writes no reply by itself. A reply that a small model made up would be what people hate about bots.

## Ideas and the calendar

An idea is a few words, who had it, and what became of it. Making it is the same order as `make`. The calendar is worked out from series, planned posts and what went out; it keeps nothing. Moving a planned post changes when the yes takes effect, so only the owner in person does that.

## Posting a finished video

It becomes a goal of its own that begins at the publish gate with the finished file, so all the checks and the yes are those of any post.

## Approaches

(1) Replies as rows of their own beside the posts, with the same care in fewer states: chosen. (2) Replies as posts in the ledger: its states and its one-for-each-video promise do not fit. (3) Let each place answer directly from the route: a lost answer could not be told from none.
