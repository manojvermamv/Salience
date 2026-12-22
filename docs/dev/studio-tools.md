# Writing a studio tool

A tool makes or judges one kind of thing: a shot, a voice, music, lettering, what a clip shows or says, or text. It is a Python class with the calls of `Tool` in [contracts.py](../../src/salience/studio/contracts.py), or any program. That file has every field.

## The six calls

A program is run once for each call, as `<command> <call>`. It reads one JSON object, prints one, and exits with 0.

| Call | Is given | Prints |
| --- | --- | --- |
| `card` | | `ToolCard`: what it is, its limits, price and secrets |
| `check` | | `{"why_not": null}`, or a sentence |
| `plan` | `order`, `out_dir` | `Plan`: options with their highest price, or why not |
| `start` | `order`, `option`, `key`, `out_dir` | `Job` |
| `look` | `job_id`, `out_dir` | `Job` |
| `cancel` | `job_id` | `Cancelled` |

Each request also has `contract_version` (`ToolCall@v1`) and `call`.

- Only `start` starts anything. The rest are free.
- Refuse an order beyond your card in `plan`. Name in `differs` what you would leave out.
- Leave files only in `out_dir`, under a temporary name until they are whole.
- The same `key` means the same job.
- A tool that cannot work prints one sentence on stderr, for the operator's log, and exits with 1. When `start` does that, a job may exist, so if nothing was started, print a failed job instead.
- You get `HOME`, `PATH`, `TMPDIR`, `LANG` and the secrets on your card. Never print or store a secret.
- `start` and `look` have 3 minutes, the others one. Then the program is ended with all it started.

## An example

```python
#!/usr/bin/env python3
"""One low note, for as long as it is asked."""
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

Put its full path in `STUDIO_TOOLS`. A free tool is then used by default, a paid one only by goals that name it.

## Test it

Every tool must pass the shared suite. It starts real jobs, so give it a stand-in service and made-up keys.

```python
await check_tool(
    lambda: ProgramTool.open(command, environment={}),
    ToolCases(
        order=MusicOrder(mood="calm", seconds=2),
        out_dir=out_dir,
        started=lambda: len(list(out_dir.rglob("*.wav"))),
    ),
)
```

It raises `RuleBroken` with the rule. "cases" means that your cases leave a rule untested. A tool with secrets or a queue also needs `secrets`, `troubles`, `run` and `finish`; see [tool_contract.py](../../tests/support/tool_contract.py).
