# Text posts and threads

**Asked for on 2026-12-25:** "Build text posts". Until now everything that Salience posts is a video.

## What a person or an agent can do afterwards

- Write a post, or a thread of up to 25 posts, and name one or more places for it.
- Read exactly how it will read in each place, as whom and for whom, and say yes or no to that.
- Have it go out at once or at a time of day, see it in the calendar, read its numbers and comments, answer them, and take
  it down. All of this is the same as for a video.

## Decisions, and why

1. **Words are a second kind of post, not a video without a video.** `Words` stands beside `Post`. A place that takes
   text says so on its card and has four more methods (`Writes`), as a place with comments has two more (`Talks`).
   Places that only take videos are not touched, and an older yes to a video keeps its digest. The other way, a `Post`
   whose video may be missing, would have put a question into every place and every check.
2. **The same road.** A text post is a goal of its own that begins at the publish gate, as posting a finished video
   already is. So the yes, the ledger, the stop, the times, the numbers and the comments are the ones that exist.
3. **A person is always asked, also for the owner's own page.** The words come from outside the studio and nobody checked
   whether they are true. The request says so. What was allowed ahead of time does not cover words.
4. **What an agent writes is marked as made with AI**, and an agent cannot say otherwise. A person says it of their own
   words when it is so. A place without a label of its own shows it at the end of the first post.
5. **Never twice** goes by the words, as it goes by the file for a video: the same words are in one place once. The hash
   of the words stands in the column where the hash of the file stands, so there is no migration.
6. **A thread is whole or not there.** Each part is written down before the next is sent, and before each part it is asked
   whether it may still be sent. After a stop or a refusal in the middle, the parts that are there are taken down. When
   the program dies in the middle, it goes on with the next part while the place remembers the key, and otherwise the
   owner is told how much is there. They leave it so, or have it taken down and sent anew.
7. **A place without threads gets one post** with the parts as paragraphs. The request shows it like that, and says when
   it is too long. So one thread can go to several places with one order.

## The contract

`Words`: `parts` (1 to 25), `language`, `made_with_ai`, `who_can_see`. `title` is made from the first words and is only
used to speak of the post here. `Post` and `Words` both give `content_sha256` and `called` ("video" or "post").

`PlaceCard` gains `takes_text` and `takes_threads`, and the limit `post_characters`: the most in one text post, or in one
part of a thread. A place that takes text has to name it.

`Writes`: `shown_words(words) -> ShownWords` (each part as it will read, and how long the place counts it),
`words_problems(words)`, `send_words(words, key, notes)`, `look_words(words, key, notes, handle, since)`. `handle_at`,
`remove`, `numbers`, `comments` and `reply` stay as they are and work for both. A thread's handle names all of its parts,
and its address is that of the first one. A place with threads also has `take_back_words`.

## Which places

Text and threads: Mastodon, Bluesky. Text: Telegram, Discord, LinkedIn, Facebook and the owner's own page. The other six
(YouTube, Instagram, TikTok, PeerTube, Pinterest, Pixelfed) have no text posts, and say so in a sentence.

## How it is reached

`POST /v1/base/words`, `content base post-text`, and the tool `post_text` for agents. Each gives the cycle with its request.

## Not part of this

- No page for it: the page shows the request and the post, as it does for a video.
- No pictures in a text post, no polls.
- Salience does not write the words by itself from checked facts. An agent can read a video's checked lines and write from
  them, and a person says yes. A goal that makes texts instead of videos would be the next step.
- X and Threads stay out, for the reasons in `2026-12-25-networks-and-library-design.md`.
