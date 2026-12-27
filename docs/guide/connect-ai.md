# Connect an AI

After this page, Salience can use your own AI model, and an artist: a video AI for people who look real, and a voice and music that sound real.

Both are optional. Commands are written as `content ...` (see [install](install.md)). Run them in the project folder.

**Keys and money**

- You type each key yourself in the terminal. It is not shown.
- Keys are kept in a private file on this computer. They are not encrypted, so anyone who can read your files can read them.
- The artist (video, voice and music) is paid for only when you write `--spend` and say yes to the price.
- A thinking model and an ear do not ask each time. They are paid for within the limit for a day that you set.

## Without a key

Each job has an order. The first one in it that can do the job does it. The order is the same on a Mac and on Linux.

| Job | 1st | 2nd | 3rd |
| --- | --- | --- | --- |
| The brain | An AI model that you chose | An agent program that you are signed in to | The Mac's own model, on a Mac |
| The voice | A voice by key | The voice of Microsoft Edge, over the internet | The Mac's own voice, on a Mac |
| The ear | An ear by key that you chose | The Mac's own ear, on a Mac | The check is left out, and the video's record says so |

So the pages below are for a better brain, a better voice and an ear for every language. To see who does a job now, run `content model status`, `content artist status` and `content base tools`.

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

For videos and posts to use your model, start Salience with `SALIENCE_DEV_LIVE_STUDIO=1` (see [settings](settings.md)). On Linux, choose a model or sign in to an agent program before you start it.

Other choices:

- One model for one kind of work: add `--for checks`, `--for writer` or `--for eye` to `content model use`.
- Back to this computer's own tools: run the command below. A choice made with `--for` stays until you run it again with the same `--for`.

```bash
content model use none
```

- A provider that is not listed: `content model connect NAME --url https://example.com/v1`. When you choose its model, also give `--asked` and `--answered` (dollars for a million tokens).

### An agent program as the brain

Without a model, Salience asks an agent program on this computer: `claude`, `codex`, `agy` or `opencode`. It takes the first one that is installed and answers. No key is kept here: you sign in with the program itself, and its maker bills you as for any other use of it.

1. Sign in to one of them, with its own command. For example:

```bash
opencode auth login
```

2. See which are installed, and who answers now.

```bash
content model status
```

3. Try it with one small question.

```bash
content model test
```

Other choices:

- Another order, or fewer of them: `content model agents opencode claude`.
- None of them: `content model agents none`.
- Only one, also with `--for`: `content model use cli/codex`.

A program that does not answer is left alone for ten minutes, and the next one in the order is asked. Each question is one run of the program in an empty folder. `agy` cannot be shown pictures, so another one looks at them.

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

## The artist: video and audio

The artist has two parts. **Video** is the pictures that move. **Audio** is the voice and the music. One service can do both parts, or each part can have its own.

Without a key, the voice of Microsoft Edge speaks. It needs the internet, no key and no account, and it speaks many languages, also Hindi. Each line is sent to Microsoft to be spoken. Microsoft can change or stop it at any time, and then the Mac's own voice speaks on a Mac. One video keeps one voice from its first line to its last.

A voice by key sounds better and can speak with feeling.

1. See the services, what each can do, and where to make a key.

```bash
content artist list
```

2. Connect one, for example `google`. It then does every job it can and that nobody does yet.

```bash
content artist connect google
```

3. See who does what, and what is missing.

```bash
content artist status
```

4. If a job is missing, add a second service only for that job. For example, music:

```bash
content artist connect elevenlabs
```

```bash
content artist use elevenlabs --for music
```

5. Check the keys. This makes nothing and costs nothing.

```bash
content artist test
```

6. Set the most dollars for a day, for all artists together.

```bash
content artist limit 5
```

7. Make a video. You see the plan and one price for all parts, and say yes or no ([your yes](approvals.md)).

```bash
content base make "How bees find their way home" --spend 3
```

**Choose by yourself**

- One service for a whole part: `content artist use elevenlabs --for audio`. The parts and jobs are `video`, `audio`, `voice` and `music`.
- One model by its name: `content artist list runway` shows the models and prices, then `content artist use runway/MODEL`.
- Stop using a service for a part: `content artist use none --for video`. Forget its key: `content artist disconnect runway`.

**Sound is ordered once.** A video AI is asked for sound only in a shot where people speak. All other sound, and all music, comes from the audio part.

**Which service for which language**

- `sarvam` is made for the languages of India, also mixed with English. Write Hindi in Devanagari and English in Latin letters.
- `google` and `elevenlabs` speak many languages. With `elevenlabs`, first choose or design a voice in your account there.

Try one short line first and listen to it.

## The ear: a check

The ear makes nothing. It writes down what was said in the finished video, so a wrong number or a lost "not" is caught. It listens to every video, also to a free one, and costs a little each time within the limit for a day. So it is chosen by name only:

```bash
content artist use elevenlabs --for check
```

Without an ear by key, the Mac's own ear listens on a Mac. It knows English only. Where nothing can listen, the check is left out, the video is still made, and its record says that you should listen yourself. For other languages, choose an ear by key.

For your own script with people who speak, see [make](make.md).

## Tools for research

Outside tools can search the internet and read pages for your videos. They are connected in the same way: see [research tools](research-tools.md).

## If it does not work

- `content artist status` and `content model status` show what is chosen.
- `content base tools` shows whether each tool works, and why not.
- Read [what works today](../../README.md#what-works-today).
- See [troubleshooting](troubleshooting.md).
