# Connect an AI

After this page, Salience can use your own AI model, a voice that sounds like a person, and a video AI for people who look real.

All three are optional. Commands are written as `content ...` (see [install](install.md)). Run them in the project folder.

**Keys and money**

- You type each key yourself in the terminal. It is not shown.
- Keys are kept in a private file on this computer. They are not encrypted, so anyone who can read your files can read them.
- A video AI or a voice is paid for only when you write `--spend` and say yes to the price.
- A thinking model and an ear do not ask each time. They are paid for within the limit for a day that you set.

## The brain: checks facts, writes, looks at pictures

1. Give the key of your provider, for example `anthropic`, `openai` or `google`.

```bash
content model connect anthropic
```

2. See its models and prices. Run `content model list` alone to see the providers.

```bash
content model list anthropic
```

3. Choose one. Put a model name from step 2 in place of `MODEL`.

```bash
content model use anthropic/MODEL
```

4. Set the most dollars for a day.

```bash
content model limit 2
```

5. Try it with one small question.

```bash
content model test
```

6. See what is chosen and what was spent today.

```bash
content model status
```

For videos and posts to use your model, start Salience with `SALIENCE_DEV_LIVE_STUDIO=1` (see [settings](settings.md)). On Linux, choose a model before you start it.

Other choices:

- One model for one kind of work: add `--for checks`, `--for writer` or `--for eye` to `content model use`.
- Back to this computer's own tools: run the command below. A choice made with `--for` stays until you run it again with the same `--for`.

```bash
content model use none
```

- A provider that is not listed: `content model connect NAME --url https://example.com/v1`. When you choose its model, also give `--asked` and `--answered` (dollars for a million tokens).

### An AI agent as the model

An AI agent on this computer can answer the questions itself. No provider and no key are needed.

1. Choose it. The name after `agent/` is your own.

```bash
content model use agent/my-agent
```

2. The agent waits for a question.

```bash
content model questions --wait 3600
```

3. The agent answers it. Use the id and the answer shape that the question gave.

```bash
content model answer ID '{"name": "value"}'
```

Questions go to the agent only while it keeps looking for them. Otherwise this computer's own tools do the work. Where there are none, the step stops and says so.

## A voice, and an ear that checks it

The free voice of a Mac sounds like a machine, and Linux has none.

1. See the services and where to make a key.

```bash
content artist list
```

2. Connect one.

```bash
content artist connect elevenlabs
```

3. Choose its voice.

```bash
content artist use elevenlabs/voice
```

4. Choose an ear. It writes down what was said, so a wrong number or a lost "not" is caught.

```bash
content artist use elevenlabs/hearing
```

5. Make a video that may cost a little.

```bash
content base make "How bees find their way home" --spend 0.25
```

Which service for which language:

- `sarvam` is made for the languages of India, also mixed with English. Write Hindi in Devanagari and English in Latin letters.
- `google` and `elevenlabs` speak many languages. With `elevenlabs`, first choose or design a voice in your account there.

The Mac's own ear knows English only, and Linux has none. For other languages, choose an ear by key. Try one short line first and listen to it.

## A video AI, for people who look real

1. Connect a service that films, for example `runway`.

```bash
content artist connect runway
```

2. See its models and prices.

```bash
content artist list runway
```

3. Choose one. Put a model name from step 2 in place of `MODEL`.

```bash
content artist use runway/MODEL
```

4. Check the key. This makes nothing and costs nothing.

```bash
content artist test
```

5. Set the most dollars for a day.

```bash
content artist limit 5
```

6. Make a video. You see the plan and its price, and say yes or no ([your yes](approvals.md)).

```bash
content base make "How bees find their way home" --spend 3
```

Stop using the video AI with `content artist use none --for films`. Forget its key with `content artist disconnect runway`.

For your own script with people who speak, see [make](make.md).

## If it does not work

- `content artist status` and `content model status` show what is chosen.
- `content base tools` shows whether each tool works, and why not.
- Read [what works today](../../README.md#what-works-today).
- See [troubleshooting](troubleshooting.md).
