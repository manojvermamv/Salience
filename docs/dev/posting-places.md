# Add a place to post

A place is one platform or page where a finished video is put. Each is one module that answers the calls in `src/salience/posting/contracts.py` (`Place`). Everything else is shared and needs no change:

- `rules.py` compares a post with the limits on the place's card.
- `ledger.py` and `postgres.py` keep one row for each video and place.
- `sender.py` checks, sends, looks and takes down.

## What the sender does with your answers

| Your place says | The sender does |
| --- | --- |
| `delivered` | Looks after 5, 15 and 60 seconds, then every 5 minutes, or when `wait_seconds` says |
| `live` | Done |
| `refused`, `never` | Done; never sent again |
| `refused`, `later` | Sends again after 1, 2 and 4 hours, or after `wait_seconds`; then it is refused |
| `unknown` | Sends again with the same key and notes while `same_key_seconds` lasts; after that asks the owner |
| `not_there` | Sends again, or calls the post gone |
| `PlaceBroken` | Asks again later; after a `send` with `may_have_sent=True` it looks before anything else |
| Any other error | A fault of ours: only its type is logged, and the row is taken up again when its loan ends |

The text of an error decides nothing.

## Rules for a place

1. **`not_there` is a promise.** It leads to a new send. Say it only when the service was asked, could answer and has no such post. A refused key, an error page, a list that may be late: `PlaceBroken` or `unknown`.
2. **Never adopt a look-alike.** The same title or length proves nothing. Answer `unknown` with its address in `could_be`.
3. **Note first, then call.** Write down each address or number the service gives before the next call. Your program can end between any two lines.
4. **Say `may_have_sent=True`** whenever the call that makes the post was made and its answer did not arrive.
5. **`same_key_seconds` starts with the first send.** Name less than the service promises. Use 0 when it promises nothing.
6. **Let yourself be cancelled.** Each call has a time limit: 30 minutes for `send`, 1 minute for the others. Do not catch `CancelledError` and do not block the event loop, or a second worker could start while yours still runs.
7. **Name the account by something that stays the same**, such as its handle. The yes was for that name, and with another one nothing is sent or believed.
8. **Numbers the service does not give are `None`**, never 0.
9. **No secret** in an answer, note, error or log. Raise with `from None` when the first error holds an address with a key in it.

On the card, `tags` is how many tags are allowed. Put other rules, such as a limit on the length of all tags together, in `problems`. `shown` gives the lengths as the service counts them, credits and links included; the limits are compared with those.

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

`Case` says what to fill in. What your service cannot stage raises `CannotStage` and is returned by name, so a test shows what was not checked. `PaperPlace` and `KeyedPaperPlace` in `tests/support/places.py` are two complete examples: one goes on with a noted draft, the other relies on a key.

`ScriptedPlace` in the same file answers whatever a test tells it to, for tests of what comes after a place.
