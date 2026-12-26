# Plug-and-play brain, artist and editor

## What the owner wants

Three slots, each filled with whatever suits, as opencode does with models:

1. **Brain** writes and directs: any model provider. Exists as `content model`.
2. **Artist** films, speaks and plays: a provider of its own (Kling, Google, Seedance, ElevenLabs) or a platform with one key and many models (Runway, Higgsfield).
3. **Editor** puts it together: ours, made better, with moving titles, smooth transitions, moving charts and captions that follow each word. What moves is a module too.

It is done when a connected artist can be chosen in one command, invented people speak to each other with the same face in every shot, and the editor has the four new things. Real accounts are the owner's to open; until then everything is proved against stand-ins, and the guides say so.

## Rules that stay

- Nothing is paid without a price that was agreed to, and never above the limit of the day.
- A key is typed by the owner in a terminal. It stands in no command, log, answer or commit.
- An order that may have been accepted is never sent again by itself.
- No AI model is downloaded. Free tools go on working with nothing connected.
- What a video AI made is marked as made with AI. No real person is imitated: people in it are invented adults, described in words or by pictures that the owner says may be used.
- macOS and Linux.

## Ways that were weighed

**One adapter that speaks to all services.** Video services share no format, so it would be a list of exceptions. Not taken.

**An outside platform as the only door** (Runway for everything). Least work, but ties the owner to one company, and the owner asked for direct providers. Taken as the first artist, not the only one.

**One order inside, a small adapter for each service.** Taken. The studio has it already: `ShotOrder`, `VoiceOrder`, `MusicOrder` and the six calls of `Tool`. New is only what lies around it: connecting, choosing, a limit for the day, and speech in the picture.

**Motion:** Remotion asks companies for a paid licence and forbids derivatives; GSAP forbids tools that compete with its owner's animation builder; Motion Canvas and Lottie are MIT, but bring a build step and a second way to draw. So what moves is drawn on the stage we have (Chrome, canvas, three.js), and any of them can be plugged in as a program, for whoever wants it.

## 1. Connecting artists

`content artist connect SERVICE`, `disconnect`, `list [SERVICE]`, `use SERVICE/MODEL`, `limit DOLLARS`, `status`, `test`. The words are those of `content model`.

- `src/salience/studio/services.py` lists each service: its name, the secrets it asks for, the tools it fills (`shot`, `voice`, `music`), its models with prices and what each can do, and the page where a key is made.
- Choices lie in `artists.json` beside `connections.json`, keys in the same `keys.json`, under the names of the secrets. A key from the environment counts too; a typed one comes first.
- `use` says which model films, speaks or plays. It does not make videos paid by itself. A video whose person says what it may cost (`--spend DOLLARS`) and names no tool of that kind names this one first and the free ones after it. Without `--spend` only free tools are named.
- `limit` is the most that all artists together may cost in a day, $5 unless changed. It stands behind the limit of each video and each clip. It is taken when an order is sent, and given back when the service says it charged nothing or less.
- `test` asks whether the key works. It makes nothing and costs nothing.
- A change counts without a restart: a tool with secrets is opened anew when its keys or choices have changed (`studio/connected_tool.py`).

## 2. Runway

`runway-video` in `studio/tools/runway.py`. One key; the chosen model decides seconds, sizes, sound, pictures and price, in a table read from Runway's API description. Prices are Runway's credits at $0.01.

Runway has no protection against the same order twice. So the request is kept before it is sent, and when no clear answer comes the job is `unknown` until a person settles it. Pictures and sounds are uploaded first, which costs nothing. A failed job says what it cost.

## 3. People who speak

- A line can be spoken **in the picture**: `Line.in_picture`. Its speaker is in the cast and is seen in the shot.
- The voice speaks it first, as for every line. So the length is known, any language works that a voice has, and it is heard before a clip is paid for.
- The shot's order then carries `speech`: who says what, in which language, from when, with the recording. An artist that takes sounds is given the recording; one that speaks by itself is given the words.
- The clip's own sound is used for that shot, since lips and voice belong together. The ear has to hear the words in it, else the take is refused. Captions follow what the ear heard. Where no ear here knows the language, that is said before anything is paid, the captions follow the script, and a person listens before saying yes.
- The same face: a character's pictures go with every shot. Where there are none, `content artist portrait` makes them from the words in `looks`, once, for the owner to look at.
- A **story** is a video from the owner's own script with a cast. It states no facts, so there is no research; it goes through the same price, checks, yes and posting as every other video, and carries "Made with AI".

## 4. The editor

- **Captions that follow each word.** The caption stays where it is; the word that is spoken now is lit. The times are there already. `VideoSettings.captions`: `lines` or `words`; new videos have `words`.
- **Moving titles.** The headline comes in and leaves in one of a few ways.
- **Transitions.** Beside cut, crossfade and dip: `slide`, `wipe` and `zoom`, each short, and none inside a shot.
- **Charts.** A scene `chart` with bars or a line that grow to checked numbers, quoted like every scene.
- **The slot.** A new ability `motion`: an order with words, times and a size gives back one see-through clip. The built-in tool draws it with the browser; a program in `STUDIO_TOOLS` can take its place. Where it cannot work, the still lettering is used and the video says so.

## 5. Artists of their own

`kling-video`, `omni-video` (Gemini Omni in the Gemini API; Google shut Veo down there on 22 October 2026, so Veo is reached through Runway where Runway has it), `seedance-video` (BytePlus ModelArk). They share with Runway what is the same: keeping a request, asking how a job stands, fetching a clip (`studio/tools/filming.py`). Each has its own address, key and table of models.

## In which order

Connecting and Runway; the editor beside them, since it touches other files; people who speak; direct providers; guides. Each step is tested, committed and usable by itself.

## Not in this

Opening accounts or paying; a page in the browser for connecting; cloning anybody's voice; live avatars.
