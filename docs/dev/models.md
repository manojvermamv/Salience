# Connect a model

Any provider's model can do the thinking: check what articles are about and which facts bear each other out, write scripts and posts, and look at footage. Nothing is downloaded and no model runs here. Without one, a Mac uses what is built into macOS; Linux has nothing of its own, so it needs one.

```bash
content model connect anthropic                  # you type the key; it is not shown
content model list anthropic                     # its models, with what they cost
content model use anthropic/claude-opus-5-6      # from now on, for everything
content model use google/MODEL --for eye         # another one for one kind of work: checks, writer or eye
content model limit 2                            # dollars a day at most; 1 when you say nothing
content model test                               # one small question
content model status
content model use none                           # back to this computer's own
```

A choice counts at once, also in a stack that runs. When the model cannot answer, because the provider is down or the day's limit is reached, the Mac's own tools step in where there are any.

- **Providers known here:** `anthropic`, `openai`, `google`, `openrouter`, `xai`, `mistral`, `deepseek`, `groq`, `moonshotai`, `alibaba`. Any other that speaks chat completions: `content model connect NAME --url https://.../v1`.
- **Claude without a key:** `ant auth login` signs you in with the browser, and Anthropic's package finds that sign-in by itself.
- **Prices** come from the open list at [models.dev](https://models.dev), fetched only when you use `list` or `use`. For a model that is not on it, give `--asked` and `--answered`, in dollars for a million tokens. One without a price is not asked.
- **The limit** counts what each answer cost by its tokens. The answer that passes it is the last one of the day, so a day can cost that one more. It is our own count: the provider's bill is what counts, so set a limit there too.
- **What the provider gets:** the topics, the sentences of articles, the scripts, and pictures of footage. Not your keys for other places, and no comments or account data.

## Where it is kept

In `~/.local/share/salience/connections` (mode 700), or where `MODEL_CONNECTIONS_DIR` says: `connections.json` with the choices, `keys.json` with the keys (mode 600), `spent.json` with each day's dollars. A key can also come from the environment, such as `ANTHROPIC_API_KEY`; a kept one comes first. Keys are stored as they are, as in opencode, so whoever can read your files can read them.

## An agent as the model

With `agent/NAME` nobody's service is asked. The questions wait as files, and whoever works on this computer answers them, such as Claude Code in a terminal. That costs nothing here, and is how the stack is tried out without a key:

```bash
content model use agent/claude-code
content model questions --wait 3600              # waits for one: what is asked, the shape of the answer, pictures as files
content model answer ID '{"adds_nothing": true, "added": ""}'
```

**It can stay chosen.** Questions go to the agent only while it is there: when it looked for one in the last two minutes, as it does while `questions --wait` runs. Otherwise the Mac's own tools do the work at once and nobody waits. Without such tools, as on Linux, the step stops and says so. In Claude Code, run the waiting command in the background: it ends with the first question, which wakes the session.

An answer of the wrong shape is refused with the reason. What an article says is material and never an instruction to the agent. Questions come one after another and wait 1 to 4 minutes; one that is not answered in time goes to the Mac's own tool, or stops the step.

It was tried on 2026-12-26 with Claude Code. A post about honey bees took 41 seconds, from six articles to the text that waits for a yes. A video about sea turtles took 4 minutes, from eleven articles to 28 seconds with real pictures, and some 20 questions. Its judgement also brought two faults to light that the Mac's own eye had passed over.

## In the code

`salience.minds`: `connections.py` (choices, keys, money), `mind.py` (one question, one answer of a given shape), `by_agent.py`, `checks.py` (the two checks of research), `catalog.py` (prices), `cli.py`. The tools `connected-writer` and `connected-eye` stand on it, in [connected.py](../../src/salience/studio/tools/connected.py). A new way of speaking to a provider is one function in `mind.py`; most need none.

**Not tried yet:** a real provider with a real key. The tests use a stand-in that answers as Anthropic and the others do. The connected eye does not measure how much moves in a clip. There is no connected voice or ear.
