# Write a studio tool

This guide shows how to give the studio a new voice, picture source or other tool.

A tool makes or judges one kind of thing, such as a shot, a voice or music. It can be any program, or a Python class. The studio chooses the tool, watches the money and checks the result. Every field is explained in [contracts.py](../../src/salience/studio/contracts.py).

## The calls

The studio runs your program anew for each call, as `<command> <call>`. The program reads one JSON object and prints one.

| Call | It is given | It prints |
| --- | --- | --- |
| `card` | | `ToolCard`: what the tool is, can do and costs |
| `check` | | `{"why_not": null}`, or a sentence that says why it cannot be used |
| `plan` | `order`, `out_dir` | `Plan`: options with prices, or why not |
| `start` | `order`, `option`, `key`, `out_dir` | `Job` |
| `look` | `job_id`, `out_dir` | `Job` |
| `cancel` | `job_id` | `Cancelled` |

Rules:

- Only `start` starts anything. If the card says `same_key_same_job`, the same `key` gives the same job.
- Finish the work inside `start`, or hand it to a service. Then `start` answers with the state `working`, and `look` asks the service and fetches the file.
- Each call has a time limit, set in [program.py](../../src/salience/studio/program.py). Everything that you started ends with your answer.
- In `plan`, refuse an order that is beyond your card. Name in `differs` what you would leave out. A free tool has the price 0.
- Leave files only in `out_dir`, named by their full path. Use a temporary name until a file is whole.
- When you cannot work, print one sentence on stderr and exit with 1. After such a `start` the studio believes that a job may exist. If none does, print a failed job instead.
- You get only `HOME`, `PATH`, `TMPDIR`, `LANG` and the secrets named on your card. Never print or store a secret.

## 1. Write it

This whole tool plays one low note:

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

## 2. Make it a program

```bash
chmod +x /full/path/to/drone
```

## 3. Test it

Every tool must pass the shared check in [tool_contract.py](../../tests/support/tool_contract.py). The check starts real jobs, so use a stand-in service and made-up keys. Save this as `tests/unit/test_drone.py`, with the path of your program:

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

Run it:

```bash
TEST_DATABASE_URL=none TEST_TEMPORAL_TARGET=none .venv/bin/python -m pytest -q tests/unit/test_drone.py
```

When it fails, it names the broken rule. The rule `cases` means that your test leaves something untried. A tool with a service, secrets or a queue also needs `troubles`, `secrets`, `run` and `finish`. `ToolCases` in the same file explains them.

## 4. Add it

`STUDIO_TOOLS` is the list of tools, separated by commas: built-in tools by name, and programs by full path. It replaces the usual list, so name all the tools that you want. See [settings](../guide/settings.md).

Restart the stack, then look for your tool and whether it works:

```bash
.venv/bin/content base tools
```

Free tools are tried in the order of the list. A tool that costs money is used only when a goal allows it.

To build a tool into Salience instead, write a class with the calls of `Tool`, put it in [studio/tools/](../../src/salience/studio/tools/), and add a line to `BUILT_IN` there.

## Lettering that moves

A tool with the ability `motion` gives back one see-through clip with lettering. The studio asks for one with the captions, and for one with the headline. Its order is `MotionOrder`:

```json
{"ability": "motion", "role": "caption", "look": "lit", "width": 1080, "height": 1920, "seconds": 30.0, "fps": 30,
 "texts": [{"text": "A small camera\nsees every crack", "start_ms": 300, "end_ms": 2100, "place": null,
            "words": [{"text": "A", "start_ms": 300, "end_ms": 420}, {"text": "small", "start_ms": 420, "end_ms": 700}]}]}
```

`words` holds all words of the text; the example shows only two.

- The clip has exactly this `width`, `height` and length. It is see-through in a way that FFmpeg reads, such as PNG or ProRes 4444 in a `.mov`.
- `look` says how the text moves. The values are explained beside `MotionOrder`.
- In the middle of its time each text is whole, in its place, and still, except for the word that is lit. That is where the studio looks.
- When `place` is set, the text stands between its lines `top` and `bottom`. `size` says how large it can be there.

The built-in one is [moving_titles.py](../../src/salience/studio/tools/moving_titles.py). To use another program, put yours before it in `STUDIO_TOOLS`. Without such a tool, or when it fails, the lettering stands still and the video's notes say why.

## Scenes

A scene is a drawing in space, such as a number, a chart or an orbit. The built-in tool draws it with [three.js](https://threejs.org) in Chrome on your computer. See which scenes there are, each with an example:

```bash
.venv/bin/content base scenes
```

A scene is drawn only for a shot for which somebody chose it, and only when the words over the shot say plainly what it shows. [quoting.py](../../src/salience/studio/quoting.py) holds that rule.

To add a scene:

1. Write its model and its rule in [scenes.py](../../src/salience/studio/scenes.py), and add it to `SCENES`.
2. Draw it in [stage/scenes.js](../../src/salience/studio/stage/scenes.js), as a function of the moment. Use no clock and no chance, and show no number that the words do not have.
3. Look at pictures of it in 9:16 and in 16:9.

Your own tool can draw scenes too. Name them in `limits.scenes` on its card, give it an id that ends in `-scene`, and read `order.scene`.

## A tool for a service that needs a key

A program names its keys in `secrets` on its card, and the worker's environment has to hold them. A name that begins like one of the worker's own settings is refused; [program.py](../../src/salience/studio/program.py) has the list.

To let people connect a service with `content artist connect`, build it in:

1. Write the tool as one file in [studio/tools/](../../src/salience/studio/tools/), and add it to `BUILT_IN`.
2. Add the service to `SERVICES` in [services.py](../../src/salience/studio/services.py): where its key is made, its tools, and what each model does and costs.
3. Write a stand-in for the service from its official description, beside those in [studio_services.py](../../tests/support/studio_services.py). Run the shared check against it.

`connected-artists` in `STUDIO_TOOLS` then offers it as soon as its key is there. [connected_tool.py](../../src/salience/studio/connected_tool.py) takes up a new key or model without a restart, and keeps the limit of the day.

State the real price on the card, with the page where you read it and the day. When an answer is lost after `start`, raise `ToolBroken` with `may_have_started=True`, so that nothing is paid twice.
