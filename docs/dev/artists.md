# Connect an artist

Salience has three slots. Each can be filled with whatever suits you:

| Slot | What it does | How you fill it |
| --- | --- | --- |
| **Brain** | writes, checks facts, looks at pictures | [`content model`](models.md) |
| **Artist** | films, speaks, plays music | `content artist`, on this page |
| **Editor** | cuts, letters, adds sound | built in; its parts are [tools that can be swapped](studio-tools.md) |

Without an artist everything works with free tools. An artist is for what they cannot do, such as real-looking people.

> [!IMPORTANT]
> No artist has been tried with a real account yet. All of this was tested against stand-ins, built from each service's own description. Begin with something small.

## In five steps

```bash
content artist list                    # who there is, and where to make a key
content artist connect runway          # type the key; it is never shown
content artist list runway             # its models, with what they cost
content artist use runway/happywan     # this one films from now on
content artist test                    # does the key work? It makes nothing and costs nothing
```

Then order a video that may cost something:

```bash
content base make "How bees find their way home" --spend 3
```

You see the plan and its price, and say yes or no. Nothing is paid before that.

## Who can be connected

| Name | Whose models | What they do |
| --- | --- | --- |
| `runway` | one key for many makers: Kling, Seedance, HappyWan, WAN, Veo | films |
| `kling` | Kling itself | films |
| `google` | Gemini Omni from Google. Veo is reached through Runway, since Google closed it for this kind of key | films |
| `seedance` | Seedance from its maker, at BytePlus. It wants $30 in the account first | films |
| `higgsfield` | Higgsfield | films |
| `elevenlabs` | ElevenLabs | speaks, plays music |

Not sure? Begin with `runway`: one account, and you can change the model with one command.

## What keeps your money safe

- **Without `--spend` a video costs nothing**, whoever is connected.
- **Your yes comes first.** A person says yes to the price of each video.
- **Three limits:** what you wrote after `--spend`, the price you said yes to, and a limit for the day: `content artist limit 5`.
- **Nothing is ordered twice.** When a service does not answer, Salience never sends the same order again by itself. It says that nobody knows what became of it, and you look into your account.
- **Free tools step in** when the artist cannot do a shot or the money is used up. The video says why. In a story of your own nothing steps in, since only an artist can show your people.
- **A clip is not bought again only because Salience's own eye doubts it.** In a story it is kept, you are told what the eye missed, and you decide.

Your key lies in a file that only you can read (`~/.local/share/salience/connections/keys.json`). It is in no log and in no answer. `content artist disconnect runway` forgets it.

## Your own story, with people who speak

Write a script as you would write a scene. `content base story --example` shows this one:

```text
# Gossip on the way to work
language: hi
look: Photorealistic, warm morning light, shot on a 50mm lens

Priya: an Indian woman of 28 with a long black plait and a magenta kurta
Katya: a Russian woman of 29 with long blonde hair

> wide, follow: Priya and Katya walk down a busy market street
Priya: अरे कात्या, सुना तूने?

> close, 5s: Katya turns to her, surprised
Katya: क्या?
Narrator: And so it began.
```

| In the script | Means |
| --- | --- |
| `# ...` | the title |
| `language:`, `shape:`, `look:`, `music:` | the language as `hi` or `en`, the shape as `9:16`, how it looks, `yes` for quiet music |
| `Name: ...` before the first `>` | how somebody looks. In brackets, if you like, a picture and a voice: `Katya (katya.png, voice Lekha): ...` |
| `> wide, follow, slide, 5s: ...` | a shot: how near, how the camera moves, how it comes in, how long, and what is seen. Only the last is needed |
| `Name: ...` after it | what they say while you see them; `Name (heard only): ...` when you do not |
| `Narrator: ...` | a voice that is never seen |

```bash
content base story gossip.txt --spend 9
```

How it is made: the voices speak every line first, so the length is right. The artist gets the words, the pictures of the people and, when everybody has a voice of their own, the recording. Then it films them. A shot can come in with a `crossfade`, `dip`, `slide`, `wipe` or `zoom`; without a word it is a cut. In the captions the word that is spoken is lit. Salience listens to each clip: when somebody says other words than yours, the clip is thrown away.

**The same face in every shot.** Give each person a picture. You can have one made of somebody who does not exist:

```bash
content artist portrait "an Indian woman of 28 with a long black plait" --to priya.png
```

It asks before it costs a few cents.

**Which model?** For people who speak, take one that also takes pictures of them, so that their faces stay the same:

| Model | Hears the recording of your voices | Languages that its maker names |
| --- | --- | --- |
| `kling/kling-4.0`, `kling/kling-4.0-flash` | no, it speaks your words itself | Chinese, English, Japanese, Korean, Spanish, Portuguese, German, French, **Hindi** |
| `runway/happywan`, `runway/happywan_prime`, `runway/wan3`, `runway/seedance2_5` | yes | none named |
| `seedance/seedance-2.6` and its sisters | yes | Chinese, English, Spanish, Japanese, Korean and some more, no Hindi |
| `google/gemini-omni-1.2-flash` | no | English |

When a model's maker does not name your language, the plan says so before you pay. `runway/kling_4_5` and `runway/veo3.1` take no pictures of your people.

**Be fair.** Use invented people only. Do not give a picture of a real person unless they agreed. Every post says "Made with AI".

## What is not known yet

- How well each model speaks your language. Nothing here has heard one yet, so try one short shot first.
- Whether this computer can check the words: it can only listen in languages that its ear knows. On a Mac that is English at first. For any other language the plan tells you beforehand, and you listen yourself before you say yes.

## For developers

| Part | Where |
| --- | --- |
| Services, choices, the limit of a day | [`studio/services.py`](../../src/salience/studio/services.py) |
| A tool that follows a new key or model without a restart | [`studio/connected_tool.py`](../../src/salience/studio/connected_tool.py) |
| One file for each service | [`studio/tools/`](../../src/salience/studio/tools) |
| Scripts | [`studio/story.py`](../../src/salience/studio/story.py) |

A new service is a tool that passes [the shared tests](studio-tools.md#test-it), and an entry in `SERVICES`. `connected-artists` in `STUDIO_TOOLS` offers all of them, each from the moment its key is there. The design is in [plug-and-play](../superpowers/specs/2026-12-26-plug-and-play-design.md).
