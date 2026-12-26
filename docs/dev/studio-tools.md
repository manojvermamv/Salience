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

## Lettering that moves

A tool with the ability `motion` gives back one see-through clip. The studio asks for two: one with all captions, and one with the headline. Its order, `MotionOrder` in [contracts.py](../../src/salience/studio/contracts.py):

```json
{"ability": "motion", "role": "caption", "look": "lit", "width": 1080, "height": 1920, "seconds": 30.0, "fps": 30,
 "texts": [{"text": "A small camera\nsees every crack", "start_ms": 300, "end_ms": 2100, "place": null,
            "words": [{"text": "A", "start_ms": 300, "end_ms": 420}, {"text": "small", "start_ms": 420, "end_ms": 700}]}]}
```

(`words` has all words of the text; two are enough to show how.)

- **Captions** have the look `lit`: the text stays where it is, and the word that is spoken now is lit. **Headlines** come and leave in the way that `look` names: `rise`, `slide` or `grow`.
- The clip has exactly `width` by `height`, lasts `seconds`, and is see-through in a way that FFmpeg reads, such as PNG or QuickTime Animation in a `.mov`, or ProRes 4444. A picture stays until the next one comes, so pictures that change nothing can be left out.
- In the middle of its time a text stands still, whole and in its place. That is where the studio looks: at the clip before it is used, and at the finished file.
- With `place` a text has to stand between two lines of the picture, `top` and `bottom`, since a picture that is shown whole is beside it. `size` is how large it can be there, as a share of what is usual. A clip that puts it elsewhere is not used.

`moving-titles` is the built-in one. It draws with the browser, like the scenes below, only the pictures that differ, and each depends on its number alone. For a video of 30 seconds in 1080x1920 it takes about 10 seconds on an M1 with 8 GB. The local stack has it wherever Google Chrome is found. **To use another program** such as Remotion in its place, wrap it as a tool with the ability `motion`, and name it in `STUDIO_TOOLS` before or without `moving-titles`. Look at its licence first.

**Without such a tool,** or when it fails, the captions are lit as a whole and the headline stands still, drawn by the tool for `titles`, which is needed anyway. The video's notes say so and why. Whoever wants that from the start sets `captions` to `lines` and `titles` to `still`.

## Scenes in space

`three-scene` is a built-in tool that draws a shot with [three.js](https://threejs.org) in the Chrome of this computer. It is free, needs no `node_modules` and loads nothing. It is asked only for shots that somebody chose a scene for:

```json
{"kind": "set_scene", "shot_id": "shot-2", "scene": {"scene": "number", "figure": "more than 60 million phones"}}
```

On the terminal and for an agent:

```bash
content base scenes                                                        # what there is, each with an example
content base video set-scene VIDEO 2 number "figure=more than 60 million phones"
content base video set-scene VIDEO 3 comparison "2024=20 million dollars" "2026=60 million dollars"
content base video set-scene VIDEO 3 chart "2022=20 million dollars" "2023=35 million dollars" "2024=60 million dollars"
content base video set-scene VIDEO 3 none
```

The agent's tools are `scenes` and `set_scene`; the API lists them at `GET /v1/base/scenes`.

This is a [change of a video](base-contract.md#changing-a-video) like any other. Without `scene` the shot is made as if none had been chosen. A take that you had chosen by hand has to be chosen again.

**The words over the shot have to say it plainly.** Only a few ways are understood, each from its first word to its last ([quoting.py](../../src/salience/studio/quoting.py)), and everything over the shot has to be said in them. Anything else is refused, and the sentence says how it can be said. Quote a number with all that belongs to it, up to where it ends.

| Scene | Is told | For words such as |
| --- | --- | --- |
| `number` | `figure` | "Acme sold more than 60 million phones in 2025." |
| `comparison` | `items`: 2 to 4 of `label` (who, a year or a place) and `figure` | "Sales rose from 20 million dollars in 2024 to 60 million dollars in 2026.", "Acme sold 60 million phones and Birch sold 20 million phones." |
| `chart` | `items`: `label` and `figure`, 3 to 6 dates for a line or 5 to 8 others for bars | "Sales were 20 million dollars in 2022, 35 million dollars in 2023 and 60 million dollars in 2024." |
| `orbit` | `traveller`, `centre` | "Europa Clipper will orbit Jupiter in 2030." |
| `object` | `thing` | "A Falcon Heavy rocket carried the probe into space.", "The plant in Ghent makes AI chips." |
| `timeline` | `points`: 2 to 4 of `when` and `what` | "Acme opened a plant in 2020 and closed it in 2024." |

Most lines that the studio writes by itself are not said so: of 33 real ones 11 are understood. Change the line first where a scene is wanted.

The dates of a `chart` stand as far apart as they are, and its line and bars begin at zero. Where that leaves two dates no room beside each other, it is refused.

A model, an orbit and a row of dates say on the picture that they are a simple model or not to scale.

- **Turn it on:** the local stack has it on a Mac where Google Chrome is installed. Otherwise add `three-scene` to `STUDIO_TOOLS`. It needs FFmpeg and Google Chrome, or another Chromium that `STUDIO_BROWSER` names by its full path.
- **Without it,** or when it fails, the shot shows the words as a plain graphic, and its take says why.
- **Time and memory:** 5 seconds of 1080x1920 take about 5 seconds on an M1 with 8 GB. The browser's processes take up to 950 MB together, counted with what they share. Only one runs at a time.
- **The same order gives the same file** on the same computer, with the same Chrome.

- **Without a scene:** `drawn-graphic` draws the words alone on the same stage, and `drawn-titles` letters captions, headlines and credits that stand still. They are what Linux has in place of `mac-graphic` and `mac-titles`, and work on a Mac too.

A new scene is a model with its rule in [scenes.py](../../src/salience/studio/scenes.py), with an entry in `SCENES`, and a function of the moment in [stage/scenes.js](../../src/salience/studio/stage/scenes.js). Take no clock and no chance, write no number that the words do not have, and look at pictures of it in 9:16 and 16:9. A tool of your own can draw scenes too: name them in `limits.scenes` on its card, give it an id that ends in `-scene`, and read `order.scene`.

`stage/three-0.188.0.min.js` is `build/three.module.js` of the npm package `three` 0.188.0 (MIT), unchanged but packed into one file:

```bash
esbuild three.module.js --bundle --minify --format=iife --global-name=THREE --legal-comments=inline --outfile=three-0.188.0.min.js
```
