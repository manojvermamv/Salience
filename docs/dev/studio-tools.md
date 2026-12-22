# Writing a studio tool

A tool makes or judges one kind of thing, such as a shot or a voice. It is a Python class with the calls of `Tool`, or any program. Every field is in [contracts.py](../../src/salience/studio/contracts.py).

## The six calls

A program is run anew for each call, as `<command> <call>`. It reads one JSON object and prints one.

| Call | Is given | Prints |
| --- | --- | --- |
| `card` | | `ToolCard` |
| `check` | | `{"why_not": null}`, or a sentence |
| `plan` | `order`, `out_dir` | `Plan`: options with prices, or why not |
| `start` | `order`, `option`, `key`, `out_dir` | `Job` |
| `look` | `job_id`, `out_dir` | `Job` |
| `cancel` | `job_id` | `Cancelled` |

- Only `start` starts anything, and the same `key` gives the same job.
- Everything you started ends with your answer, background work too. Finish the work inside `start`, or hand it to a service: `start` answers `{"job_id": "<its number>", "state": "working"}`, and `look` asks the service and fetches the file.
- `start` and `look` have 3 minutes, the others one.
- In `plan`, refuse an order beyond your card, and name in `differs` what you would leave out. Free means a price of 0.
- Leave files only in `out_dir`, named by full path. Use a temporary name until a file is whole.
- If you cannot work, print a sentence on stderr and exit with 1. After such a `start` a job may exist; if none does, print a failed job.
- You get `HOME`, `PATH`, `TMPDIR`, `LANG` and the secrets on your card. Never print or store a secret.

## An example

```python
#!/usr/bin/env python3
"""One low note."""
import json, math, os, struct, sys, wave

CARD = {
    "tool_id": "drone", "version": "1", "name": "Drone", "ability": "music", "origin": "generated",
    "limits": {"max_seconds": 60}, "charge": {"kind": "free"}, "cancel": "never", "same_key_same_job": True,
}
call, asked = sys.argv[1], json.load(sys.stdin)
tune = os.path.join(asked.get("out_dir", ""), "drone.wav")


def job(job_id):
    if not os.path.exists(tune):
        return {"job_id": job_id, "state": "unknown"}
    return {"job_id": job_id, "state": "done", "files": [{"path": tune, "media_type": "audio/wav"}]}


def play(seconds):
    with wave.open(tune + ".part", "wb") as file:
        file.setparams((1, 2, 48000, 0, "NONE", ""))
        for n in range(int(seconds * 48000)):
            file.writeframesraw(struct.pack("<h", int(8000 * math.sin(n * 110 * math.tau / 48000))))
    os.rename(tune + ".part", tune)


if call == "card":
    answer = CARD
elif call == "check":
    answer = {"why_not": None}
elif call == "plan" and asked["order"]["seconds"] > 60:
    answer = {"why_not": "It plays for at most 60 seconds."}
elif call == "plan":
    answer = {"options": [{"settings": {"hertz": 110}, "price_micros": 0}]}
elif call == "start":
    if not os.path.exists(tune):
        play(asked["order"]["seconds"])
    answer = job(asked["key"])
elif call == "look":
    answer = job(asked["job_id"])
else:
    answer = {"result": "too_late"}
print(json.dumps(answer))
```

## Add it

Run `chmod +x` on it and put its full path in `STUDIO_TOOLS`. Goals use a free tool by default, a paid one only by name.

## Test it

Every tool must pass the shared suite. It starts real jobs, so use a stand-in service and made-up keys. As `tests/unit/test_drone.py`:

```python
from pathlib import Path

import pytest

from salience.studio.contracts import MusicOrder
from salience.studio.program import ProgramTool
from support.tool_contract import ToolCases, check_tool

COMMAND = Path("/full/path/to/drone")


@pytest.mark.asyncio
async def test_drone(tmp_path: Path) -> None:
    cases = ToolCases(
        order=MusicOrder(mood="calm", seconds=2),
        out_dir=tmp_path,
        started=lambda: len(list(tmp_path.rglob("*.wav"))),  # jobs really started
    )
    await check_tool(lambda: ProgramTool.open(COMMAND, environment={}), cases)
```

The settings keep pytest from starting Docker:

```bash
TEST_DATABASE_URL=none TEST_TEMPORAL_TARGET=none python -m pytest -q tests/unit/test_drone.py
```

It names the broken rule; "cases" means that your cases leave one untested. With a service, secrets or a queue you also need `troubles`, `secrets`, `run` and `finish`: see [tool_contract.py](../../tests/support/tool_contract.py).
