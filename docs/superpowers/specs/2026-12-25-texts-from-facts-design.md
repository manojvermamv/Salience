# Texts from checked facts

**Asked for on 2026-12-25:** "Texts from checked facts", the step after text posts. Until now Salience made only videos by
itself, and every text had to be written by a person or an agent.

## What a person or an agent can do afterwards

- Say what a text should be about in a few words. Salience looks the facts up, checks them, and writes one post, or a thread
  of up to 10, that says no more than they do.
- Have it go out after their yes, to one or more places, at once or at a time of day.
- Have one written again and again, as a series.
- Change a line, answer for words, stop it, and take it down: all as for a video.

## Approaches

1. **A text is a production like a video, with posts instead of shots (chosen).** Its lines rest on claims, so everything
   that is there for a video's lines works at once: who says it and from when in front, the check that a line adds nothing,
   what is held back told in its own words, a person's changes, and the look at whether it may still be said, before and
   after it is posted. The worker needs no new kind of run.
2. A second, smaller pipeline for texts. Every rule above would be there twice, and one copy would fall behind.
3. Let an agent write from a video's facts. That exists already, and nothing checks what it writes.

## Decisions, and why

1. **The same road, with two steps fewer.** Research, the check of the facts, the brief, writing, the publish gate, posting.
   Nothing is paid and nothing is made, so there is no plan to allow and no making.
2. **Whose yes: as for a video.** Outside this computer only a person's, or what the owner allowed ahead of time. On the
   owner's own page the goal's mode decides. The stricter rule for ordered words stays theirs: nobody checked those.
3. **Each post of a thread can be read alone**, since each can be shared alone. So each says itself who says it and from
   when. What is only fair together, such as an accusation and its denial, is in one post or not told, each
   in its own words: a line about both could leave one out, and no check would see it.
4. **Its sources stand under it.** Under each post that tells something from them where there is room, otherwise in the
   thread's last post. What fits nowhere is left out, and the request says so. The post still names who says it.
5. **It is as long as its strictest place allows**, 500 characters if nothing else is said. All places get the same words.
6. **Always marked as made with AI.**
7. **A line is never cut.** One that is too long is shortened by the writer and checked again, or left out.
8. **Nothing twice.** A goal's next text leaves out what its last 60 told or were turned down with. With nothing new the
   cycle ends without a question.
9. **Results teach nothing yet.** Openings and pace are about videos.

## The contract

- `TextSettings`: `posts` (1 to 10, at most) and `characters` (of one post, 100 to 5,000). `GoalSpec.text` has them. It
  goes with a `video_intent`, which says what it is for, and not with `video`, a publishing account or money.
- `Production.text` has the same, narrowed to what the places take. Its lines name the post they are in (`post-1`, ...)
  where a video's name their shot. It has no shots and no music.
- The planning run gives a `TextPlan@v1`. The cycle then has `words`, as one with ordered words, and its `production_id`.
- A request for it has `production_id`, `language` and `facts`, and no `written_by`. That tells it from ordered words.

## How it is reached

`POST /v1/base/texts`, `content base write`, and the tool `start_text`. An idea becomes one with `as_text`.

## Not part of this

- No page for it. The page shows it and asks about it.
- No pictures, no hashtags, no replies written by itself.
- No removing or adding of lines by hand; a line can be changed, or the text turned down.
