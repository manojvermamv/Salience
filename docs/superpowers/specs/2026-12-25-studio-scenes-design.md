# Scenes in the shared studio

The owner's wish: a studio that a person and an AI use alike, with three.js built in, open to the terminal, agents and the API. No page for now.

## What OpenPost's studio showed

Read for its behaviour only (9.32.0, its documents); no code, names or texts were taken. three.js is not in what we have of it.

| It does | Here |
| --- | --- |
| One set of commands for menus, shortcuts and agents | Taken: people and agents send the same `Change` |
| Each edit names the revision it was made for, and an old one fails | Was here already |
| A group of edits is made whole or not at all | Was here already |
| The list of commands with their fields can be asked for | Taken for scenes: `scenes_listed()` |
| Errors name what is allowed | Taken: a refusal is a sentence that quotes how the words stand there |
| The browser has to stay open while an agent edits or renders | Left out: the shared project is in the database, and the worker draws |
| Undo only while nobody changed anything since | Left out: takes are never lost. `set_scene` without a scene brings back the newest one that was made without; an older one that a person had chosen has to be chosen again |
| Free placing of layers and keyframes | Left out: with free text and free sizes nobody could promise that a picture says only what was checked |

## What was built

- **`set_scene`**, a change beside the others: shot, scene and its parameters, or none.
- **Five scenes:** a number, columns side by side, an orbit, a turning model (rocket, spacecraft, chip), dates one behind the other.
- **`three-scene`**, a free tool that draws them on this computer.

## The rule about facts

**A scene shows only what the checked words over its shot say.** Whoever chooses one quotes. The rule is asked when it is chosen, when the shot is ordered, and when it is drawn; the page's own list of what it wrote is compared once more.

- **The words are read whole or not at all.** `quoting.py` knows a few plain ways to say something: who, a plain verb that is on a list, what or how many, when and where. Every word has to have its place in one of them, in every sentence over the shot. Only what was read so can be drawn, and all else is refused with a sentence that shows how it can be said.
- A number is quoted with all that belongs to it: "more than 700,000 gallons of cryogenic propellants".
- Columns need the same verb and the same thing counted, and may differ only in who, when or where. "from ... in 2024 to ... in 2026" has to go the way that its verb says. They are seen from straight ahead and grow by the same share, so they are right beside each other in every picture (measured: within 2% of the tallest).
- What orbits what is known: a moon its planet, a planet the Sun, and nothing else that is a body in space.
- A probe is only drawn where it goes to space, and chips only where they are for computers.
- The number does not count up: the numbers on the way are in nobody's claim.
- The orbit says that the words speak of one, and the dates only say their order. Neither size, distance nor time between them is meant.
- The whole words, their source and "GRAPHIC" stand on every scene.

When the words change so that a scene is no longer true, it is let go, and the shot is made as if none had been chosen. This also holds when the studio shortens a line itself. A take that somebody chooses by hand takes its own scene with it, or none. Only English can be read, so other videos have no scenes.

**What this costs.** Measured in `test_studio_scenes.py`: of 33 lines from live videos, tests and guides that nobody had worded for a scene, 11 can be drawn (33%). Of 20 lines with the same kind of facts in plain words, 19 can. None of the 81 sentences that an independent reviewer wrote to break the rule passes, and none of 129 of our own. What stays open: a word before a thing ("the failed probe") is taken for one that says which, and is shown with it.

**What was tried first and failed.** Lists of words that turn a sentence around: denials, limits, hearsay. Of 81 sentences written to get past them, 78 did. Such a list is never complete, and a list of what is allowed is.

## Approaches

1. **Ready scenes that only take quotes: chosen.** The rule can be checked by code, and the pictures look alike.
2. An agent writes three.js itself. Free, but nobody can check what it suggests, and it would run foreign code.
3. Scenes from the words by themselves, without a choice. Possible later. Today the default stays: which scene is better than the plain words is a matter of taste, and it takes longer.

For drawing: Chrome over two pipes, with an empty page and no way out, was chosen over a server with a page and a driver package (75 MB, an open port) and over a clip packed in the browser (another encoder than the project's).
