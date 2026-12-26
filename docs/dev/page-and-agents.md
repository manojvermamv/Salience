# The page, and agents

Two ways to run the base without knowing its routes: a page for a person, and an MCP server for an AI agent. Both use the routes of [the base contract](base-contract.md#api) and have no rights of their own.

## The page

```bash
export CONTROL_PLANE_TOKEN=$(cat ~/.local/share/salience/dev/token)
content base open
```

It opens `http://127.0.0.1:8000/` in your browser: what needs you, what is being made and since when, what is planned, and what is done. There you start a video from a few words, watch it with its facts, sources, credits and what is not certain, change a line or a shot, answer what waits for you, plan videos and posts, and stop one thing or everything. It looks for news every few seconds and never replaces a field in which you are typing.

The page is three plain files in [api/page](../../src/salience/api/page), served by the API itself. Nothing is built, and nothing is loaded from the internet. It shows no ids and no commands: a sentence of the base that names a command is shown without it, since a button is there instead.

### Signing in

The page never sees the token. `content base open` asks for a code with it (`POST /v1/base/session/code`), and the page swaps the code for a cookie and a key (`POST /v1/base/session`).

- A code works once and for one minute. It stands behind a `#` in the address, so no server and no log gets it, and the page takes it out of the address at once.
- The cookie is `HttpOnly` and `SameSite=Strict`, is sent only to `/v1/base`, and has another name for each port. It lasts 30 days. The API keeps only the hashes of both, and only in memory, so after a restart of the API you type `content base open` once more. "Sign out" ends it.
- **The cookie alone is no way in.** A browser gives a cookie to every program that listens on this computer, whatever its port, so another local program can come to hold it. The key it cannot get: the page keeps it in `localStorage`, which belongs to one address and port, and sends it with every request (`X-Salience-Page`). Without the key the cookie gives only films, pictures and captions, for which a page cannot send more, and which are asked for by ids that nobody can guess.
- With the cookie a request counts only when the `Host` is `127.0.0.1` or `localhost`. A change also needs an `Origin` that is exactly this page. So no other website can use it, nor a name that leads to this computer. A request with a token is not affected.
- A reviewer who opens the page with their own token sees everything and can only answer. When the owner removes them, the cookie ends too.
- `/docs` and `/redoc`, FastAPI's pages for developers, load their scripts from the internet. At this address such a script could do all that the page can, so they are switched off wherever the base is on. `/openapi.json` stays.

## A video from a few words

`POST /v1/base/videos`, `content base make` and the tool `start_video` are one and the same order, with the same defaults: 30 seconds, only free tools, posted nowhere, pictures allowed where there is no footage. A video is made without asking anybody, unless you say so:

| Wish | On the page | Command line | What is asked |
| --- | --- | --- | --- |
| Show it to me | "Show it to me here" | | nothing |
| Decide each step | "Ask me at each step" | `--ask-first` | the facts, and the plan |
| Post it | "Ask me, then post it to ..." | `--post-to own-page` | always before it is posted, also on your own page |
| At a time of day | "Post it at" | `--post-at 18:00 --time-zone Europe/Berlin` | |
| Again and again | "Make one regularly" | `--every 1d --at 09:00 --time-zone Europe/Berlin` | |

A request waits 7 days for its answer. These videos are kept in one workspace, "My videos", so that a claim you turned down for one is not used in the next.

## An AI agent

`content base mcp --name NAME` is an MCP server over stdin and stdout. Without a proper name it does not start, since nothing would tell its requests from yours. For a client that takes such a configuration:

```json
{"mcpServers": {"salience": {"command": "/path/to/.venv/bin/content", "args": ["base", "mcp", "--name", "claude"], "env": {"CONTROL_PLANE_TOKEN": "..."}}}}
```

Its tools are `status`, `show_video`, `start_video`, `start_text`, `start_slides`, `start_channel`, `change_channel`, `report`, `change_line`, `change_shot`, `make_shot_again`, `show_request`, `answer_request`, `schedule`, `pause`, `stop`, `stop_all` and `start_again`, and [the ones around the videos](full-loop.md): `ideas`, `add_idea`, `make_idea`, `drop_idea`, `calendar`, `library`, `places`, `post_video`, `post_text`, `posts`, `change_post`, `comments`, `reply`, `set_aside` and `learned`. Each answer is small and ends with what can be done `next`. What goes wrong is a sentence.

**An agent's answer is never a yes.** `answer_request` writes its advice and its reason beside the request, where the person who decides reads it. The request stays open. This is the base's own rule, that only a person answers, and the agent's name in the timeline and the record is `ai:NAME`. It cannot undo what the owner decided either: a stopped series, a pause of theirs and a limit for money stay until they change it. Other things that only a person may do are listed [under People](base-contract.md#people).

**What this does not protect from:** the agent says itself that it is one. A program that can read the owner's token can also use it without saying so, and is then the owner. So give the token only to the MCP server, in its `env`, and not to an agent that can run commands or read your files.
