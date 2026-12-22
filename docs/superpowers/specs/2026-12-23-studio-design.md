# The studio: real videos made with tools that can be swapped

## Why

A goal with a video intent stops today at "The production plan is ready; this stack cannot yet check rendered shots against the video's intent, so it made no video." Everything before that works: checked claims, a brief, budgets, approvals, stop. This design makes the video, for real, on the same base, whether nobody is involved or a person steers it.

It builds on ideas 1, 2, 3, 5, 6 and 7 of [what other projects do well and badly](../../research/2026-12-23-open-source-lessons.md).

## Goals

- A goal goes from checked claims to a finished video with nobody involved, or a person sees the plan before anything is made and the video before anything is posted.
- Adding a voice or video maker is one new tool: no change to the studio, the base or the other tools.
- A person can steer voice, style, characters, camera, pacing and each scene, and redo one shot. Everything else stays as it was and is not paid for again.
- The same character and voice in every shot.
- Clips, voice, music and captions end up in one finished file, checked before anyone sees it.
- No spend that was not allowed; no double charge after a crash; stop works in the middle; a stuck step is noticed.

## Not in this design

Posting and learning from results, better research, and automatic recovery at the base have their own designs. Real people's likeness and voice cloning stay blocked. No user interface: API and command line.

## Never

- A still picture, a placeholder or an empty clip passed off as a shot.
- A check that did not run counted as a pass.
- A tool swapped for a dearer or unlisted one without saying so.
- A paid request sent twice because its answer was lost.
- Words cut off to make speech fit.

## Approaches

1. **One hosted service does it all.** Quick, but everything depends on it, each redo costs, and quality checks are theirs. Rejected.
2. **Grow the existing creative workflow.** It knows one provider call for a whole 30-second video. Shots, takes and edits do not fit, and older runs must still replay. Rejected; it stays as it is for goals without a video intent.
3. **A studio of its own beside it, with one contract for tools.** Chosen: small parts with clear edges, tested apart, and the base only learns two new runs ("plan the video", "make the video").

## Parts

| Part | Job | Where |
| --- | --- | --- |
| Contract | What a tool is and the six calls it answers | `studio/contracts.py` |
| Toolbox | Holds the tools, runs programs as tools, picks one by the goal's rules, remembers which are failing | `studio/toolbox.py`, `studio/program.py`, `studio/router.py` |
| Tools | Free on this Mac: voice, eye, ear, writer, lettering. Free anywhere: real footage and music. Paid: Higgsfield (video), ElevenLabs (voice, music) | `studio/tools/`, `tools/studio-mac/` |
| Edit room | Clips, speech, music and lettering into one file; measures clips and the finished file | `studio/edit/` |
| Production | The video as data: script, shots, cast, style, takes, choices, changes | `studio/production.py`, `studio/store.py` |
| Maker | Writes the script, gets each shot right within limits, spends only what is allowed | `studio/maker.py`, `studio/money.py` |
| Runs | Temporal workflows for planning and making | `workflows/video.py` |

### Tools

A tool answers `card`, `check`, `plan`, `start`, `look`, `cancel`. The first three are free. The studio does the waiting, retries, money, choosing and file keeping. A tool is either a Python class in `studio/tools/` or any program that reads one JSON request and prints one JSON answer, so a tool can be written in any language. A program gets only the secrets its card names, and never the rest of the worker's settings.

One test suite covers what every tool must keep to: free calls start nothing, the same key does not make a second job where the card says so, a finished job has a file that is not empty, secrets never appear in answers, and a cancel says honestly what happened.

`STUDIO_TOOLS` lists what this installation has, by built-in name or full path. A goal can narrow it per ability and put it in order. Free tools are allowed unless the goal narrows them; a paid tool is used only if the goal names it and the cycle has money.

### Choosing a tool

For each order the studio asks the allowed tools, in the goal's order, to plan it. It leaves out one that cannot do it, cannot say its price, costs more than the goal's limit for one item or than what is left, or is resting after failures. It takes the first that remains. It never goes outside the list, and records which tool ran and why the ones before it did not. If none remains, the reason is one sentence that says what to change. A voice belongs to one tool, so the voice tool is chosen once for each speaker and kept for the whole video. Recorded footage cannot follow a cast, so shots with characters go only to tools that take their pictures.

### The video as data

A production holds the look (aspect, style, pace, music), the cast (each with a description, pictures and one pinned voice), lines (what is said, by whom, and which claims it rests on) and shots (what must be seen, camera, characters, length, how it joins the one before, which lines are spoken over it). Positions are worked out, never stored.

Each attempt at a shot, line or music is a **take**, kept with the exact order, tool, version and settings that made it, its file's hash, source and licence, price and checks. A shot's **recipe** is the hash of everything that decides how it turns out. A take counts for a shot while the recipes match, so changing a shot makes only that shot out of date. A take that a person chose or locked counts whatever its recipe. Length is not part of the recipe: a take that is long enough is used again. A result that arrives late is kept but never replaces a newer choice. The kept file is the truth: makers do not promise the same result twice.

Every change makes a new revision and is recorded with who made it: set the words of a line; set what a shot shows, its camera, length, place, characters or join; redo a shot, with a note; choose an earlier take; lock a shot; set style, pace, music, aspect or a character's looks, pictures or voice; say what became of a paid request whose outcome is unknown (it ran and cost this much, or it did not run).

### Making a video

1. **Write.** The writer turns the brief's checked claims and the intent into lines and shots, at least one shot for each required action, in order. Code then checks it: every line names claims of the brief or states no fact; every number and name in a line is in its claims; the writer, asked separately, says the line means no more than its claims. A line that fails twice is replaced by the claim's own words.
2. **Plan and price.** Words that would be too long for the video are shortened now, from what the voice needs for them: free voices are measured, paid ones estimated. Each shot, line and the music is planned with the allowed tools. The plan has the script, the shots, which tool makes what, what one take of everything costs, and the limit it runs under. If one take of everything costs more than the limit, the plan is refused with both amounts.
3. **Go-ahead.** The create gate shows exactly that plan. A changed plan needs a new yes. After it, words change only if a person changes them.
4. **Speak.** Lines are spoken first and measured, with word times. If speech is longer than the video, close the pauses, then speed up by at most 12%. If it still does not fit, stop and say so.
5. **Shoot.** Each shot by itself, two at a time. For recorded footage: judge the previews, fetch the best, find the stretch that shows what is wanted, check it. For generated footage: start, wait, fetch, check. A failed check leads to the next option, then to other search words or a note to the maker, up to 3 takes for a shot. Another take is paid for only while what is left still covers one take of every part not made yet.
6. **Edit.** Each shot is cut, cropped around what matters and brought to the same size and rate once, and kept. Joining, speech, music that drops under speech, loudness and lettering are done in one last pass.
7. **Inspect.** The finished file is measured, watched by the eye and listened to by the ear. Every required check has a result with evidence. One failed or unchecked required check means the video is not ready, and the cycle says which.

### What is checked

Per clip: it decodes to the end; length and size; no black, frozen or torn part; things move by themselves, not only the camera; pictures from across it show what was asked. For the finished file also: every required action seen, in order; length within a quarter second; speech present where it should be, and heard back as the script; loudness -14 LUFS within 1 and peaks under -1 dB; captions match the words; no black or flash at a join; the same character across shots; every recorded clip and tune has an allowed licence, author and address, and every generated one the tool that made it. A cast is compared with its own pictures. Credits are written beside the video.

### Money and crashes

Before a paid start, one transaction writes the take and holds its highest price against the cycle's budget. After it ends, the real charge replaces the hold; a service that never says what it took is settled at the held price and marked as an estimate. If the answer to a start was lost: where the card says the same key gives the same job, it is asked for again; otherwise the take is `unknown`, the money stays held, nothing is sent again, and the cycle asks a person, whose answer settles it. After a restart, a take with a job number is only looked at. A free tool holds nothing.

### Stuck or working

Each step says what it is doing and touches a progress time. No progress for 3 minutes, or for as long as the tool's card allows, ends the step; a whole video has 2 hours. The base's 15-minute limit does not apply to videos; it watches their progress time instead. The status shows what is being done now, such as "Making shot 2 of 4: looking at clip 3."

### Stop

A stop reaches the step in progress: programs are ended, jobs at a service are cancelled, and the record says for each whether it was cancelled, was only asked, cannot be stopped, or had already finished. A paid job that goes on is looked at until it ends, so its cost is known and what was paid for is kept.

## In the base

- A goal can carry `video`: aspect, look, pace, voice, cast, music, tools by ability, the most for one item, and allowed licences. All have defaults.
- For a goal with a video intent and a stack with tools, the brief step also plans the video, and the create gate's request lists lines, shots, tools and the highest price. The creative step makes it. The publish gate names the finished file by its hash, so a yes covers exactly that file. Until posting is built, a yes ends in "Posting is not connected yet; the video is saved."
- With a spending limit of zero only free tools are used, and a video is really made.
- A person can change the video while the cycle waits at the create or publish gate, is held at the creative step, or ended in draft mode. The open request is withdrawn, and the cycle goes back to the step it needs. A finished cycle's allowance is opened again only as far as the goal's budget still allows.
- Without studio tools everything stays as it is today, with the same sentence.
- New: list the tools and whether each works; show a video, its shots, takes, checks and spend; fetch the file, captions and credits; send changes. Database changes touch only `base_*` tables.

## Decisions made for the owner

- **Real footage is the default way to make a shot**, because it is free, is real people and things, and needs no account. Generated video plugs in the same way and is used when a goal names it.
- **Attribution licences are allowed by default, share-alike is not**, because it could oblige the owner to share the finished video. A goal can allow it.
- **Footage marked with a warning about a person's rights is left out.**
- **Vertical 1080 by 1920 at 30 frames a second** unless the goal says otherwise.
- **The Mac's own voice and model by default.** They are free and private, and plainer than paid ones.
- **A check that cannot run fails closed.** On a stack without an eye, a video cannot be called ready.

## Done when

1. The Edge AI goal, live and unattended, ends in a real video: real motion, real people or objects, narration, captions, music, all required checks passed, credits complete, nothing spent.
2. One shot is redone by command. The other shots' files keep their hashes.
3. Stopping while a shot is being made leaves nothing running. Restarting the worker in the middle finishes the same video without repeating finished takes.
4. A pretend paid service proves: no start above the limit, no second charge after a lost answer, a cancel recorded as what it was.
5. Swapping the voice or shot tool changes only the goal's list.
6. A real paid video needs the owner's own account and yes. Until then it is reported as not proven.
