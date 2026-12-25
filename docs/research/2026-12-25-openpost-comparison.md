# OpenPost and Salience, side by side

Measured on 25 December 2026 on one Mac (8 GB): OpenPost 9.32.0 in the browser, with its command line tool and its MCP server, and Salience on the branch `feat/fast-video`. OpenPost had no social account, so every job that needs one stopped there.

## The same jobs

| Job | OpenPost | Salience | Better | Why, and what to do |
| --- | --- | --- | --- | --- |
| Write a post | cursor is ready, saves by itself, 0.1 s for an agent | from the terminal and for an agent, in seven places, after a person's yes | OpenPost for a person, as there is no page for it | Built after this comparison ([how](../dev/full-loop.md#a-text-or-a-thread-of-your-own)) |
| Write a thread | one more click, 0.05 s for an agent | the same command with several texts; Mastodon and Bluesky show it as a thread, the others as one post | OpenPost for a person | as above |
| Adapt for networks | 19 networks, each one file behind a small contract | the same idea: own page and 12 networks, each one file with its limits and where they are written down | OpenPost has more and has proven them; Salience is stricter about never posting twice | ten networks added after reading its code (none copied). Tried on stand-ins only |
| Schedule, change, cancel | next free time suggested; without an account an agent gets "HTTP 503", and the time stays on the draft | 0.01 to 0.06 s, each answer says what to do next; a calendar with the free days | Salience for an agent, OpenPost by hand | the calendar was added; there is no page for it yet |
| Organise media | library with alt text and where it is used | one library like it: search, kinds, where each thing is used, and whose it is, with licence and source | OpenPost to upload and edit, Salience for rights | added; found in 0.01 to 0.05 s among 86 things |
| Answer people | an inbox for some networks, needs an account | comments of six networks; an agent proposes, a person says yes, or allows so many ahead of time | not compared | added. Tried on stand-ins only |
| Post a finished video again elsewhere | yes | yes, after a new yes; nothing is made anew | equal | added |
| Make an image | template, text, saved: about 20 s | graphics by code only, 5 to 8 s | OpenPost | idea: a thumbnail to edit |
| Cut a video | 3 clicks, export in 1.5 s | change a line or a shot in words, or give it a scene, 1 to 3½ minutes; a person and an agent change the same video in turns | OpenPost for cutting | different jobs, see below |
| Cut by transcript | needs a model of 209 MB first (not downloaded) | none | not compared | idea |
| From a feed to a draft | template, one field, 3 clicks; even a draft needs an account | news to finished video with nobody involved | Salience | it reads, compares and tells sources apart |
| Make a video from a few words | none | 7 minutes | Salience | what it is for |
| Facts | none | each with its source, compared with others | Salience | keep |
| Tools for an agent | 116 tools, 309,600 characters | 29 tools for the whole round, about 18,000 characters | Salience | keep it small |
| Errors | mostly codes ("HTTP 409: ...") | sentences that say what to do | Salience | keep |
| First look at the page | today, what is next, drafts | what needs you, what is being made, what is done | equal | taken from OpenPost |
| Memory | 69 MB with its database | several hundred MB, more while a video is made | OpenPost | the Mac's own models do the work |

## Taken from it

1. A page that starts with what needs you, what is being made and what is done.
2. An MCP server, but a small one, whose answers end with what can be done next.
3. A first look while the rest is still being made.
4. How long it takes is said beforehand.
5. "Ask me at each step, then post it" as one choice.

## Ideas, not built

Cutting by transcript; an editor for thumbnails; captions as a file to import; looking through films ahead of time (below).

## The other tools

| Tool | Time | Memory | Decision |
| --- | --- | --- | --- |
| FilmCraft, editing 30 seconds | 26.2 s with captions (ours 23.9 s without; quiet Mac, once each) | 1.4 GB | no: about as fast, but its files are three times as large (76 MB against 22) and it needs more memory |
| PhotoCraft, one title | 0.95 s (ours 0.2 s) | 368 MB | no: placed by hand |
| three.js, a moving explainer | trial: 12 s; built in: 4.7 to 6.5 s for 5 seconds (our plain graphic 4.5 s) | up to 950 MB while it draws, 0.8 MB of files | **yes, at your wish:** five scenes that a person or an agent chooses for a shot. The trial's bars suggested data that the claim did not have, so a scene is drawn only from a sentence that is understood whole. That refuses 233 of 233 trick sentences, and also 22 of 33 honest ones |

## How fast a video of 30 seconds is made

| Step | Before | Now, live, after the last fixes |
| --- | --- | --- |
| Research and comparing facts | 27 s with few articles, 120 to 246 s with many | 38 to 138 s |
| Script, storyboard, voice, plan | 50 s | 16 to 26 s |
| First look | none | 88 to 177 s after the start |
| Shots | 15 to 33 minutes | 1 to 5 minutes |
| Edit | about 40 s | 12 to 20 s |
| Final check | 17 to 31 minutes | 7 to 12 s |
| **From the first word to the finished file** | **many hours** | **4 min 22 s to 7 min 2 s** |

Every live video of the day, as it came out:

| Video | Who decided | First look | Finished | In it |
| --- | --- | --- | --- | --- |
| Europa Clipper 1, 2, 3 | nobody | 164 to 167 s | 8:01, 8:22, 7:09 | 0 to 2 photos, graphics |
| **Europa Clipper 4** | nobody | 166 s | **7:12** | real footage, a photo, graphics |
| Artemis, two tries | a person, on the page | 210 s | stopped; turned down | mostly graphics |
| **Artemis II** | a person, on the page | about 4 min | **11:38 without the waiting for answers** | real footage, a photo, graphics |
| Europa Clipper's flyby 1, 2 | nobody | 300 s, 270 s | 9:27, 13:10 | a photo, graphics |
| the flyby 3, the space station | nobody | 177 s, 88 s | 4:22, 6:20 | graphics only |
| **Ingenuity** | nobody | 152 s | **7:02** | real footage, a photo, graphics |
| Artemis II again, with a three.js scene that an agent chose | nobody | | 6:47, the scene 47 s more | one photo, graphics, 30 seconds long |

The three in bold are the proof. **Each was ordered with 30 seconds and came out shorter: 23, 27 and only 14 seconds (Ingenuity).** The others have 20 to 29. A video ends when nothing more is left to say that is checked and can be spoken clearly. Until now nobody was told; now the plan and the finished video say it. The limits that keep the time in bounds came after the slow ones.

A changed line takes about 1 minute, a changed shot 1 to 3½ minutes: footage in another shape is looked at twice, 35 seconds each.

## What is not good enough yet

**Pictures without a person.** The Mac's small model cannot say surely that a harmless picture is harmless. It is in doubt about 4 of 10, also about a rocket launch, and a doubt is a no where nobody decides. So videos made alone have more graphics than pictures. With a person, the doubtful ones are shown for a yes.

What helps, in this order: a better eye; more footage than the 1 GB allowed (it is used up); or looking through films ahead of time. Tried once by hand: of 20 scenes that were looked at in quiet, 9 passed, 6 were in doubt or refused, and 5 stood still. What has passed stays cleared.
