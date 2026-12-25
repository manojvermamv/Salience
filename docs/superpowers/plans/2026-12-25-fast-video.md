# Fast video: design and plan

**Goal:** a 30-second news video in 10 minutes on this Mac, a first preview in 3, one changed shot or line in 2, and no stop at the footage step.

**Measured (2026-12-25).** Over 95% of the time goes into asking the Mac's eye. One question takes 5 seconds, and all are asked in turn, four for each picture: 21 to 27 seconds a picture, up to 60 pictures a shot, and the finished file is looked at once more (31 minutes). Asked side by side, 32 questions take 54 seconds with the same answers. Harm is doubted in 4 of 10 harmless pictures, so four pictures of a film rarely all pass.

## Decisions

1. **The eye asks side by side.** The same questions, several pictures in one call. No check is dropped.
2. **A film is described once.** Up to 16 scenes, one picture each: what it shows, harm, lettering, focus. Kept by the film's hash, for every shot and every later video. A shot picks its scenes from the descriptions (one text question, about 1 second), and the picked stretch is proved with four pictures as before.
3. **Footage, then a free picture, then a labelled graphic.** All three are tools for a shot, tried in this order. Pictures and graphics only where the goal's `allow_still_fallback` is true; with false a shot that has no footage is held within minutes, and asks. A picture moves gently and carries "Picture: author, licence"; a graphic carries "Graphic". Neither counts as real footage.
4. **Shots follow what is said.** About 5 seconds each. The goal's required actions keep their shots in order; the others show what their line is about.
5. **The final check does not judge the same pixels twice.** It compares the finished file with the clips that were judged, and asks the eye only where they differ. Everything measured (black, frozen, sound, captions, lettering) stays.
6. **The preview** is put together as soon as the lines are spoken: small, marked "Preview", with a graphic wherever a shot is not there yet.
7. **Speech fills the video,** with more of the checked claims while there is room. What cannot be filled is cut off the length.
8. **Music is made on this Mac** by code. No download, no licence, no cost.

## Interfaces

- `ToolCard.origin`: `"recorded" | "picture" | "graphic" | "generated"`.
- `EyeOrder.wanted` may be empty: then a picture is only described (`matches=False`, `judged=False`), with harm, lettering and focus.
- `WriterOrder.task` gains `"pick"` (`wanted`, `descriptions` -> `numbers`, best first) and `"picture_of"` (`line`, `topic` -> `wanted`, `search`).
- `salience.studio.tools.pictures.FreePictures`: a `Tool`, ability `shot`, origin `picture`. Its option has the picture's `Source` and preview; its job is an mp4 of the wished size and length with gentle movement and the credit drawn in.
- `mac-music`: ability `music`, origin `generated`, free.

## Batches

1. Eye side by side; scenes; picking; shorter final check. (core)
2. Free pictures; music on this Mac. (separate files, beside 1)
3. Page, API, command line and MCP for the main actions. (separate files, beside 1)
4. Graphics, preview, shots that follow the lines, fuller speech. (after the trials of FilmCraft, PhotoCraft and three.js)
5. Three live videos, full tests, removal of what 1 to 4 replaced.

One review for each batch, and another only after something important was found.

## What must stay true

No spending or outside post without the owner's yes; a doubt about harm never passes unattended; a stop reaches every step, the preview too; no silent waiting; nobody is asked twice; only public domain, CC0, CC BY and NASA's own, with source, author and licence kept; at most 200 pictures, 10 MB each, 500 MB in all; no more than the 40 clips and 1 GB of footage allowed before.
