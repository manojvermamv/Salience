# Add a place to post

A place is one platform or page where a finished video is put, and in some of them a text. Each is one module that answers the calls in `src/salience/posting/contracts.py` (`Place`). Everything else is shared and needs no change:

- `rules.py` compares a post with the limits on the place's card; `checks.py` finds everything that stands in its way.
- `ledger.py` and `postgres.py` keep one row for each video and place.
- `sender.py` decides what to ask and when, `outcomes.py` what is written down, and `loans.py` keeps two workers apart.

## What the sender does with your answers

| Your place says | The sender does |
| --- | --- |
| `delivered` | Looks after 5, 15 and 60 seconds, then every 5 minutes, or when `wait_seconds` says |
| `delivered` with `waits_for_owner` | Tells the owner the `reason` once, looks as above and never calls it slow |
| `live` | Done |
| `live` with a `reason` | Looks after 5, 15 and 60 minutes, then every 6 hours, until the reason is gone or a day is over; then tells the owner |
| `refused`, `never` | Done; sent again only when the owner asks for it |
| `refused`, `later` | Sends again after 1, 2 and 4 hours, or after `wait_seconds`; then it is refused |
| `unknown` | Sends again with the same key and notes while `same_key_seconds` lasts; after that asks the owner |
| `not_there` | Sends again, or calls the post gone |
| `PlaceBroken` | Asks again later; after a `send` with `may_have_sent=True` it looks before anything else |
| Any other error | A fault of ours: only its type is logged. After three in a row the owner is told |

The text of an error decides nothing. `wait_seconds` on `PlaceBroken`, or beside a problem in `check`, keeps every call away from the place until then, for all posts.

## Rules for a place

1. **`not_there` is a promise.** It leads to a new send. Say it only when the service was asked, could answer and has no such post. A refused key, an error page, a list that may be late: `PlaceBroken` or `unknown`.
2. **Never adopt a look-alike**, also not after a send of yours was cut off. The same title or length proves nothing. Answer `unknown` with its address in `could_be`.
3. **Note first, then call.** Write down each address or number the service gives before the next call. Your program can end between any two lines.
4. **Ask `await notes.may_post()` right before the call that makes the post.** It raises `NotAllowedNow` after a stop, when the yes no longer covers the post, or when the video says what may not be said any more. Make no post then, give up what was uploaded where the service allows it, and let the error through. It also raises when the computer slept and another worker may be at it. `read` and `write` do not ask this, so the number of a post that was just made can always be noted.
5. **Say `may_have_sent=True`** whenever the call that makes the post was made and its answer did not arrive.
6. **`same_key_seconds` starts with the first send.** Name less than the service promises. Use 0 when it promises nothing.
7. **Let yourself be cancelled.** Each call has a time limit: 30 minutes for `send`, 1 minute for the others. Do not hold back `CancelledError`, do not block the event loop, and do not make the post in a thread, which goes on after the call was ended. `own-page` may, because its key can never make a second page.
8. **Name the account by something that stays the same**, such as its handle. The yes was for that name, and with another one nothing is sent or believed.
9. **Numbers the service does not give are `None`**, never 0.
10. **A `reason` on `live` or `delivered` is for what is missing**, such as captions that could not be added yet. `look` may mend it. Do not use it for progress. What mends it makes no post: Facebook's label for AI is set this way, because the video has to be processed first. When the place has the video and only the owner can publish it there, say so with `waits_for_owner`, as TikTok's inbox does.
11. **No secret** in an answer, note, error or log. Raise with `from None` when the first error holds an address with a key in it.

On the card, `tags` is how many tags are allowed. Put other rules, such as a limit on the length of all tags together, in `problems`. `shown` gives the lengths as the service counts them, credits and links included; the limits are compared with those.

## Comments

A place where comments can be read and answered says `takes_replies` on its card, names a `reply_characters` limit, and has the two calls of `Talks`: `comments` and `reply`. When, how often and whether something is sent is decided in `talk.py`.

- An empty answer of `comments` is a promise that there are none. When they cannot be read, or only in part, raise `PlaceBroken`.
- `text` is plain text as the person wrote it, and as we wrote it for our own: a lost reply is found by its words.
- `reply` sends once and tries nothing again. `may_have_sent` tells whether the reply could be there. It names nobody but the person who is answered.

`check_talk` in `tests/support/talk_contract.py` proves it.

## Words without a video

A place where a text can be posted says `takes_text` on its card, names a `post_characters` limit, and has the four calls of `Writes`: `shown_words`, `words_problems`, `send_words` and `look_words`. All rules above hold for them too. `handle_at`, `remove`, `numbers` and the comments work for both kinds. `kinds.py` picks the right call, so nothing else asks which kind a post is.

- `shown_words` gives the words letter for letter. Add nothing but the label that AI made them, at the end of the first part, when the service has no label of its own.
- With `takes_threads`, use `put_there` from [threads.py](../../src/salience/posting/places/threads.py). It asks `may_post` before each part, notes each part, goes on after the last one that is there, and takes them back after a no or a refusal. You bring how one part is made with a key and how one is taken back. When a part takes long to get ready, do that in `ready`, which comes before the question.
- The handle of a thread names all of its posts, its address is that of the first. A `look_words` with the short handle that `handle_at` gives finds the others.
- A thread of which only a part is there is `unknown` when the notes tell of it (`partly` in the same module), and never `not_there`. With a handle, the owner knows that it is there: then it is `live`, `missing` gives the `reason`, and the handle names every part that is known, so that all of them can be taken down.
- `take_back_words` takes down what is there of a thread that was cut off. The sender asks for it after a stop, and before a thread that its owner says is not there is sent anew.
- A thread's own posts are not comments.

`check_words` in the shared suite proves it. `WordPaperPlace` in `tests/support/places.py` is a complete example.

## Slides

A place where several pictures can be one post says `takes_slides` on its card, and has the four calls of `Shows`: `shown_slides`, `slides_problems`, `send_slides` and `look_slides`. All rules above hold for them too. `Slides` in `contracts.py` has JPEG files, each with the words that stand on it, and one text beside them.

- Name the limits `slides` (how many pictures) and `slides_characters` (of the text beside them). `slide_words` is how long the words for whoever cannot see a picture may be, and `slide_bytes` how large its file. A deck is planned for the place with the fewest, so none is ever left out: refuse, and never post a part.
- The pictures are there together or not at all. Note each upload, so that a send that goes on makes none twice.

- A place that shows a document page by page can use `document_of` in [slide_document.py](../../src/salience/posting/places/slide_document.py), which makes one PDF of the pictures.

`check_slides` in the shared suite proves it, with the case's `slides`.

## Connect it

Add the place to `BUILT_IN` in [places/\_\_init\_\_.py](../../src/salience/posting/places/__init__.py). `POSTING_PLACES` turns it on by that name, and it is made from the API's environment. Then a goal can name it under `places` ([posting](base-contract.md#posting)).

- `outside=False` lets it post without a person's yes in automated modes. It is only for a place on the owner's own machine.
- The publish request shows `shown(post)` word for word. Give the same answer each time for the same post, or the yes no longer fits and it is asked again.
- A text that is too long is shortened by leaving out sources, as long as `problems` or a limit on the card says that something is wrong.
- `judged_by` lets the place decide what a goal learns from, when it is the first of the goal's places that has one.

## Prove it

Write a stand-in for the service from its official documents, and never talk to the real one in a test. Then run the shared suite in `tests/support/place_contract.py`:

```python
class MyCase(Case):
    """A fresh stand-in service, and what can be done to it."""

@pytest.mark.asyncio
async def test_my_place() -> None:
    left_out = await check_place(lambda case: MyPlace(case.url, case.key), MyCase)
    assert left_out == ()
```

`Case` says what to fill in. What your service cannot stage raises `CannotStage` and is returned by name, so a test shows what was not checked. `pass_time` has to add up and to forget keys and uploads when the real service would; the time on your card is held against it. The suite checks that a place asks, and makes nothing after a no. It cannot check that nothing slow lies between the question and the call, nor threads.

`PaperPlace` and `KeyedPaperPlace` in `tests/support/places.py` are two complete examples: one goes on with a noted draft, the other relies on a key.

`ScriptedPlace` in the same file answers whatever a test tells it to, for tests of what comes after a place.
