# Architecture

This guide shows the parts of Salience, who may use whom, and how a piece of work travels through them.

## The programs that run

```mermaid
flowchart LR
    ways["Page, terminal,<br/>agent tools"]
    api["API<br/>runs the base, and posts"]
    temporal["Temporal<br/>remembers the runs"]
    worker["Worker<br/>researches and makes"]
    db[("PostgreSQL")]
    files[("Files")]

    ways --> api
    api -->|starts runs| temporal
    temporal <--> worker
    api <--> db
    worker <--> db
    worker --> files
    files --> api

    classDef core fill:#dbeafe,stroke:#2563eb,color:#111
    classDef part fill:#e7f7ec,stroke:#2f9e55,color:#111
    classDef store fill:#e8edf3,stroke:#64748b,color:#111
    class ways,api core
    class temporal,worker part
    class db,files store
```

- **The API** answers the page, the terminal and agents. It also runs the base in the background, and it is the only one that posts. See [app.py](../../src/salience/api/app.py).
- **Temporal** remembers which runs are going, so that work survives a restart.
- **The worker** does the slow work: research, and making videos and texts. Only the worker opens the studio's tools. See [worker.py](../../src/salience/workflows/worker.py).

Run one API at a time. The lock that keeps the steps of a cycle in order lives inside that one process.

## The parts

In the order of the line below, from the ground up:

- **Shared** is what every part uses: the clock, wording, settings, and errors told as sentences for people.
- **Governance** keeps budgets and what was spent.
- **Research** finds articles, keeps those about the topic, and compares what they say.
- **Minds** asks the connected AI model, else an agent program, when a part needs something read, written or looked at. It also keeps the owner's choices and keys.
- **Intelligence** keeps the claims with their sources, and writes the brief from checked claims.
- **Agents** runs the steps of research as small agents with a fixed list of what each may do.
- **Studio** writes the script, speaks it, finds or films the pictures, cuts the video and checks it. It also writes texts and slides.
- **Posting** sends each post once, reads comments and numbers, and learns from them.
- **Base** is the manager. It decides which step comes next, whose yes is needed, and what may be spent. See [the base](base.md).
- **The ways in** are the API, the worker's runs, the Python client, the agent tools and the command line.

## Who may use whom

The parts stand in a line, and each may use only those before it. The ways in stand on all of them.

```mermaid
flowchart BT
    shared["shared<br/>with told, programs, config"]
    governance["governance"]
    research["research"]
    minds["minds"]
    intelligence["intelligence"]
    agents["agents"]
    studio["studio"]
    posting["posting"]
    base["base"]

    shared --> governance --> research --> minds --> intelligence --> agents --> studio --> posting --> base

    subgraph ways["Ways in"]
        direction LR
        workflows["workflows<br/>the worker's runs"]
        api["api"]
        sdk["sdk<br/>the Python client"]
        mcp["mcp<br/>agent tools"]
        cli["cli, base_cli,<br/>base_cli_commands"]
        workflows --> api
        sdk --> mcp --> cli
        sdk --> cli
    end

    base --> ways

    classDef ground fill:#e8edf3,stroke:#64748b,color:#111
    classDef part fill:#e7f7ec,stroke:#2f9e55,color:#111
    classDef core fill:#dbeafe,stroke:#2563eb,color:#111
    class shared,governance ground
    class research,minds,intelligence,agents,studio,posting part
    class base,workflows,api,sdk,mcp,cli core
```

An arrow points from what is used to what uses it. A part may use every part below it, not only its neighbour.

Among the ways in, what serves and what asks stay apart: the API may use the worker's runs, the agent tools may use the Python client, and the command line may use both of those. Nothing else there uses another way in, so a client never starts a server's code.

[test_import_directions.py](../../tests/unit/test_import_directions.py) keeps all of this: the line, the rule for the ways in, and that every new package is given its place. It also lists the few exceptions, each with its reason. Do not add one to make a test pass: move the code instead.

## How work travels

```mermaid
flowchart TB
    goal["Goal"]
    cycle["Cycle"]
    research["Research"]
    evidence{"Are the claims good?"}
    brief["Brief, and a plan with its price"]
    create{"May it be made?"}
    studio["Studio makes it"]
    publish{"May it go out?"}
    posting["Posting"]
    learning["Learning"]

    goal --> cycle --> research --> evidence --> brief --> create --> studio --> publish --> posting --> learning
    learning -.->|"next cycle"| cycle

    classDef core fill:#dbeafe,stroke:#2563eb,color:#111
    classDef part fill:#e7f7ec,stroke:#2f9e55,color:#111
    classDef gate fill:#fff4d6,stroke:#d9a300,color:#222
    class goal,cycle core
    class research,brief,studio,posting,learning part
    class evidence,create,publish gate
```

A yellow box is a gate: somebody's yes is needed there, or a permission given ahead of time.

1. A **goal** says what to make, for whom, and where it goes. A **cycle** is one round of work for it.
2. Research proposes claims. The first gate asks whether they may be used.
3. The brief is written from checked claims only. The studio plans the video and says what it can cost.
4. After a yes, the studio makes exactly that plan and checks the finished file.
5. After a yes, posting sends exactly what was shown.
6. Posting reads the numbers later. They help to choose what the next cycle tries.

The goal's mode says who answers each gate, and where the cycle ends. [The base](base.md#modes-and-gates) has the rules. Not every order takes every step: a story from your own script has no research, and words of your own go straight to the last gate.

## Where state lives

- **PostgreSQL** holds goals, cycles, claims, approvals, videos, posts and the record. Its tables are made by [migrations/](../../migrations/).
- **Temporal** holds the state of runs that are going.
- **Files** hold videos, pictures and sound. `STUDIO_FILES_DIR` names the folder, and the API and the worker need the same one.
- **The owner's folder** holds keys and the choice of models, artists and research tools. See [keeping.py](../../src/salience/minds/keeping.py).

[Settings](../guide/settings.md) says how to see and change these places.

## What can be swapped

| Part | What it does | Use another one | Write a new one |
| --- | --- | --- | --- |
| The brain | Reads, writes and looks | [Connect AI](../guide/connect-ai.md) | A provider is a line in [connections.py](../../src/salience/minds/connections.py). An agent program is an entry in [agent_programs.py](../../src/salience/minds/agent_programs.py) |
| The artist | Two parts: video, and audio (voice and music). An ear checks the result | [Connect AI](../guide/connect-ai.md) | [A tool for a service with a key](studio-tools.md#a-tool-for-a-service-that-needs-a-key) |
| Studio tools | Do one job each, such as a voice or lettering | [Settings](../guide/settings.md) | [Write a studio tool](studio-tools.md) |
| Research tools | Search the internet, and read pages that need a browser | [Research tools](../guide/research-tools.md) | [Add a research tool](research-tools.md) |
| Places | Take the posts | [Connect networks](../guide/connect-networks.md) | [Add a place to post](posting-places.md) |

## The order for a job

Every job that can be done in more than one way has a list, and the first in it that can do the job does it. Only finding sources asks them all. Changing the order, or adding one, changes a list and nothing else.

| Job | The list | Where |
| --- | --- | --- |
| The brain | The chosen model, else the agent programs in the owner's order | `models_for` in [connections.py](../../src/salience/minds/connections.py) |
| Voice, ear and every other studio job | A tool by key that the owner chose, then the free tools as `STUDIO_TOOLS` names them | [router.py](../../src/salience/studio/router.py), and the default list in [dev-local-stack.sh](../../scripts/dev-local-stack.sh) |
| Finding sources | The searches, the feeds, the research tools in the owner's order, then the encyclopedias. All are asked | `research_video` in [rss.py](../../src/salience/research/rss.py) |
| Reading a page | Salience's own reader, then the research tools in the owner's order when the page shows no text without a browser | `ReaderWithTools` in [tools.py](../../src/salience/research/tools.py) |

A voice is chosen once for a video and kept, so the next one in the list is asked only before the first line is spoken.

## What is left of the first design

The base still knows two kinds of run from the first design: a plain creative run and a plain publication run (`start_creative` and `start_publication` in [control.py](../../src/salience/base/control.py)). On a real installation the first makes nothing: a goal that orders no video, text or slides ends with its brief. The second refuses, because posts go only to the places a goal names. They stay because the tests of the base's rules run through them. Replacing them is on the [roadmap](../../ROADMAP.md).

The tables of the first design are gone from the database too. [migrations/versions/](../../migrations/versions/) starts with one baseline and ends the first design with one removal. See [after an upgrade](upgrading.md#an-older-database).
