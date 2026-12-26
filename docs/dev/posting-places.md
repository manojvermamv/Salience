# Add a place to post

This guide shows how to teach Salience to post to one more network or page.

To connect a network that is already there, see [connect networks](../guide/connect-networks.md).

A place is one file in [posting/places/](../../src/salience/posting/places/). It only talks to its own service. When to send, what to try again, and whose yes is needed is decided elsewhere, so nothing else has to change.

## The steps

1. Read the official documents of the service: limits, how a post is made, and what happens when a request is sent twice.
2. Write a stand-in for the service in [tests/support/](../../tests/support/). See [prove it](#prove-it).
3. Write the place as a class with the calls of `Place` in [contracts.py](../../src/salience/posting/contracts.py).
4. Add it to `BUILT_IN` in [places/\_\_init\_\_.py](../../src/salience/posting/places/__init__.py). It is made from the API's environment.
5. Run the shared check until nothing is left out without a reason.
6. Name it in `POSTING_PLACES`, start the API again, and look whether it works:

   ```bash
   .venv/bin/content base places
   ```

7. Add it to [connect networks](../guide/connect-networks.md).

## The card

The card, `PlaceCard`, says what the place is and can do. The main fields:

| Field | Meaning |
| --- | --- |
| `place_id`, `name` | Its name in settings, and its name for people |
| `limits` | Its rules as numbers or allowed values, each with the page where you read it and the day |
| `same_key_seconds` | For how long after the first send the same key gives the first post back. 0 when the service promises nothing |
| `can_take_down`, `gives_numbers`, `has_ai_label`, `takes_picture` | What the service can do |
| `takes_video`, `takes_text`, `takes_threads`, `takes_slides`, `takes_replies` | What can be posted, and whether comments can be answered |
| `judged_by` | The number that says how well a post did, if there is a fair one |
| `price_micros` | What one post costs. It has to be 0: a place that costs money, or whose price is unknown (`None`), is not used |
| `outside` | `False` only for a place on the owner's own computer. Everything else needs a person's yes |
| `secrets`, `hosts` | The settings that hold its keys, and the servers that it talks to |

Rules that do not fit into `limits` go into `problems`, each as a sentence.

## What your answers do

`send` and `look` answer with a `Standing`:

| You say | What happens next |
| --- | --- |
| `delivered` | The place is asked again, more and more seldom, until the post is live |
| `delivered` with `waits_for_owner` | The owner is told once what they have to do there |
| `live` | Done. With a `reason`, the place is asked again whether what was missing is there now |
| `refused` with `again="later"` | It is sent again after a while, a few times |
| `refused` with `again="never"` | Done. Only the owner can send it once more |
| `unknown` | It is sent again only while the same key is safe. After that the owner is asked |
| `not_there` | It is sent again, or the post counts as gone |

When the service cannot be asked, raise `PlaceBroken`. With `may_have_sent=True` the place is looked at before anything is sent again. With `wait_seconds` it is left alone for that long. The waits are in [outcomes.py](../../src/salience/posting/outcomes.py).

## Rules

1. **`not_there` is a promise.** It can lead to a new send. Say it only when the service could answer and has no such post. For a refused key, an error page or a list that may be late, use `PlaceBroken` or `unknown`.
2. **Never take a similar post for yours.** The same title or length proves nothing. Answer `unknown`, with its address in `could_be`.
3. **Note first, then call.** Write down each number or address that the service gives before you make the next call. The program can end between any two lines.
4. **Ask `await notes.may_post()` right before the call that makes the post.** It raises `NotAllowedNow` after a stop, or when the yes no longer covers the post. Then make no post, give up what you uploaded where you can, and let the error through.
5. **Say `may_have_sent=True`** when the call that makes the post was made and its answer did not arrive.
6. **Let yourself be cancelled.** Each call has a time limit. Do not hold back `CancelledError`, do not block the event loop, and do not make the post in a thread.
7. **Name the account by something that stays the same,** such as its handle. The yes was given for that name.
8. **A number that the service does not give is `None`,** never 0.
9. **`shown` always gives the same answer for the same post.** The owner says yes to it word for word. Count lengths as the service does.
10. **Use a `reason` on `live` only for what is missing,** such as captions, and not for progress.
11. **No secret** in an answer, a note, an error or a log. Use `raise ... from None` when the first error holds an address with a key.

## Comments

Set `takes_replies`, name the limit `reply_characters`, and add the calls of `Talks`: `comments` and `reply`.

- An empty answer of `comments` promises that there are none. When you got only a part of them, raise `PlaceBroken`.
- Give the text as plain text, as the person wrote it.
- `reply` sends once and never tries again by itself.

## Words without a video

Set `takes_text`, name the limit `post_characters`, and add the calls of `Writes`.

- `shown_words` gives the words letter for letter. You may add only the label that AI made them, when the service has none of its own.
- For threads, set `takes_threads`, add `take_back_words`, and use `put_there` from [threads.py](../../src/salience/posting/places/threads.py). It notes each part, asks before each one, and takes the parts back after a refusal.
- A thread of which only a part is there is never `not_there`.

## Slides

Set `takes_slides`, name the limits `slides` and `slides_characters`, and add the calls of `Shows`.

- All pictures are there as one post, or none is. Refuse a deck that is too long, and never post a part of it.
- Note each upload, so that a send that goes on makes none twice.
- For a service that shows a document page by page, `document_of` in [slide_document.py](../../src/salience/posting/places/slide_document.py) makes one PDF of the pictures.

## Prove it

Never talk to the real service in a test. Write a stand-in: a small web server on your computer that is as strict as the official documents say. Start from `StandIn` in [place_services.py](../../tests/support/place_services.py); the same file has whole examples.

Then run the shared check from [place_contract.py](../../tests/support/place_contract.py):

```python
class MyCase(Case):
    """A fresh stand-in service, and what can be done to it."""


@pytest.mark.asyncio
async def test_my_place() -> None:
    left_out = await check_place(lambda case: MyPlace(case.url, case.key), MyCase)
    assert left_out == ()
```

- `Case` explains what to fill in. What your service cannot do raises `CannotStage`. The check then gives its name back, so that the test shows what was not tried.
- Use `check_words` for words and `check_slides` for slides from the same file, and `check_talk` from [talk_contract.py](../../tests/support/talk_contract.py) for comments.
- [places.py](../../tests/support/places.py) has complete small places to copy from: `PaperPlace`, `KeyedPaperPlace` and `WordPaperPlace`.

The check cannot see whether something slow stands between `may_post` and the call that posts. Look at that yourself.

How to run a test file is in [testing](testing.md#unit-tests).
