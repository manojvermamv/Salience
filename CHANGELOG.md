# Changelog

What changed, newest first. Each line says what a person can now do, and links to the guide that explains it.

## Unreleased

### The whole round

- Goals that run by themselves or ask a person, with your yes before anything is made or posted. See [your yes, your limits, and the stop button](docs/guide/approvals.md) and [the base](docs/dev/base.md).
- Videos, posts, threads and picture slides from checked facts, and your own texts and stories. See [make videos, posts and slides](docs/guide/make.md).
- Channels that find their own topics, try forms and times of day, learn from the results and report each week. See [a channel that runs itself](docs/guide/channels.md).
- Posting to your own page and to social networks, with comments and replies. See [connect the places you post to](docs/guide/connect-networks.md).
- A web page, a command line, a Python client and tools for AI agents. See [the web page, and AI agents](docs/guide/agents.md).

### Running it

- A local stack without Docker, on macOS and Linux. See [install and start](docs/guide/install.md).
- The same free tools on both: lettering, graphics and scenes from the browser, music by calculation, and a measure of how much moves in a clip. The Mac's own tools are an extra, no longer the default. See [what is the same on a Mac and on Linux](docs/guide/install.md#what-is-the-same-on-a-mac-and-on-linux).
- PostgreSQL 16 works beside 17, and a Linux that denies Chrome its sandbox is named with what to do.
- A service that starts with the computer, restarts what died and backs up each day. See [keep it running](docs/guide/always-on.md).

### AI that can be swapped

- Any provider's model can check facts, write and look at pictures, with a limit for each day. An AI agent can answer in its place.
- Research can also ask Wikipedia, after the news, so a topic that is always true and seldom in the news still gives facts. A reference page has rules of its own: a page on a wider subject may pass, the sentences nearest to the topic are looked at, and a fact names its subject.
- Outside research tools can be connected by MCP (`content research`): they search after the news, and read pages that show no text without a browser. TinyFish and crawl4ai are known; others are connected by name. See [research tools](docs/guide/research-tools.md).
- Without a model, an agent program that you are signed in to is the brain: `claude`, `codex`, `agy` or `opencode`, the first that answers. You set their order.
- Without a key, the voice of Microsoft Edge speaks, the same on a Mac and on Linux. The Mac's own voice and ear are asked last, on a Mac.
- The artist has two parts, video and audio (voice and music). One service with one key does every job it can, a second one is added only for a job that is missing, and the ear is a separate check. All are limited for each day and tested. Nothing is paid unless a video says what it may cost.
- Voices that sound like a person and ears that write down what was said, with the time of every word. Hindi is checked word by word.

See [connect an AI](docs/guide/connect-ai.md).

### How videos look and sound

- Captions that light the word that is spoken, headlines that move, short captions for upright videos, and one safe area that keeps text clear of a phone app's buttons.
- More ways for one shot to follow another, and charts that grow to numbers quoted from the checked words.
- A fuller sound: a clearer voice, a quiet room under everything, soft effects where something moves.
- Scripts written for the ear, with a checker that says what is hard to listen to.
- A check of the first picture, and a note in the plan when a video would look like a slideshow.

Developers: see [write a studio tool](docs/dev/studio-tools.md).

### Posting

- Picture slides, and places that take words only.
- A network's own label for what was made with AI, where it has one.
- Covers, hashtags within each network's limit, and a way to send a video to your own inbox on a network instead of posting it.

Developers: see [add a place to post](docs/dev/posting-places.md).

### Fixed

- A written line stays when its source is named by a web address.
- A source comes behind an opening question, not before it.
- A number said with "and a half" is heard as the same number in figures.
- A date in a picture's title no longer makes it a picture of what is spoken of.
- The eye is told the name of what a picture is said to show, so a person who talks about a thing is not shown as the thing.
- A free tool that stands in for another free one is a note and no longer a fault of the finished video.
- A writer that says a line cannot be made shorter is asked once, not three times.
- The facts of a reference page are no longer left out as undated.

### For developers

- One command checks a change: `scripts/check.sh`. A plain `pytest` starts no Docker. See [run the tests](docs/dev/testing.md).
- The types of all source are clean, and the build server checks all of it.
- Tests keep the order of the packages, the length of files and what `AGENTS.md` names. Long files were split along the jobs they held.
- New pages: [coding habits](docs/dev/habits.md), [words](docs/dev/words.md) and [decisions](docs/dev/decisions.md).

### Removed

The first design is gone from the code: its second app mode and routes, creative projects and avatars, the older creative and publication runs, agent teams, the qualification and acceptance checks, and the demo stack in Docker that was built on them. The command line keeps `base`, `model` and `artist`, and two small groups for developers. A goal that orders no video, text or slides ends with its brief. See [architecture](docs/dev/architecture.md#what-is-left-of-the-first-design).

- The test job and the mock process that answered it. The stack has one process and one port less.
- The tables of the first design. The database changes are now one baseline, the base's own steps and one removal. See [an older database](docs/dev/upgrading.md#an-older-database).
- Code, libraries and scripts that nothing used. Installing needs one command with no extra package.
