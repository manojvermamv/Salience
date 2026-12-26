# Self-hosting the Salience development stack

Run the fixture API, worker, mock effect provider, PostgreSQL and Temporal on one Docker host with `scripts/self-host.sh`. This stack is given no paid tool and no place to post, so nothing outside is paid or posted; use fixture data only. The [local stack](#places-to-post) can be given both, and then pays and posts for real after a yes. Only the API publishes a port, bound to `127.0.0.1`.

## Requirements

- Bash, Git, Python 3.13 (pip, venv), OpenSSL, tar.
- Docker Engine 28 or newer, with Compose support for `!reset` and `!override`.
- A clean checkout of the commit to run, and a new state directory outside it (existing parent).

## Start and manage

```bash
salience_state_dir="$HOME/.local/share/salience/fixture"
mkdir -p "$(dirname "$salience_state_dir")"
./scripts/self-host.sh up "$salience_state_dir"
./scripts/self-host.sh compose "$salience_state_dir" ps --all
./scripts/self-host.sh compose "$salience_state_dir" logs --tail 100 migrate temporal worker api
./scripts/self-host.sh compose "$salience_state_dir" port api 8000
./scripts/self-host.sh compose "$salience_state_dir" down
```

On a new directory, `up` builds a wheel and image from the checked-out commit, builds the worker launch bundle, generates a PostgreSQL password and bearer token, and starts the stack. Later `up` runs reuse the saved image and settings; use a new directory and port for a different commit. `compose` takes a Compose command (not an option). `down` without `--volumes` keeps the PostgreSQL volume, which holds the Salience and Temporal databases.

The state directory holds the wheel, control bundle, Compose files, `compose-project` and a private `deployment.env`. Keep it private. The API starts only after PostgreSQL is healthy, migrations are done, Temporal has its default namespace and the worker polls both task types.

## Settings

Set before the first `up`; saved in `deployment.env`. Empty uses the Compose default. See also [.env.example](../../.env.example).

| Variable | Default | Purpose |
| --- | --- | --- |
| `SELF_HOST_API_PORT` | `18081` | Host port on `127.0.0.1` |
| `SELF_HOST_ROOT_PATH` | empty | URL prefix such as `/salience` for a proxy that strips it |
| `WORKER_TASK_QUEUE` | `salience-phase-one` | Task queue for API and worker |
| `RESEARCH_RSS_FEED_URLS` | empty | Comma-separated HTTPS feed URLs |
| `RESEARCH_RSS_SEARCH_URLS` | empty | HTTPS search templates; `{topic}`, optional `{language}`, `{region}` |
| `RESEARCH_ALLOWED_DOMAINS` | empty | Exact hostnames allowed for feeds and search |
| `RESEARCH_REQUEST_TIMEOUT_SECONDS` | `15` | Per-request timeout |
| `RESEARCH_MAX_RESPONSE_BYTES` | `1000000` | Maximum response size |
| `RELEVANCE_JUDGE_COMMAND` | empty | Absolute path, inside the worker container, of the program that says which sources are about a goal's topic ([below](#the-topic-check)) |
| `CLAIM_JUDGE_COMMAND` | empty | The same for the program that takes claims out of articles and compares them with other sources ([below](#the-claim-check)) |
| `RESEARCH_READ_ARTICLES` | `0` | `1` lets research read the articles that its sources link to, on any public site. It has no effect without `CLAIM_JUDGE_COMMAND` |
| `STUDIO_TOOLS` | not passed by Compose | The tools that make videos ([below](#tools-that-make-videos)) |
| `STUDIO_FILES_DIR` | not passed by Compose | Absolute path of the folder for videos; required with `STUDIO_TOOLS` |
| `POSTING_PLACES` | not passed by Compose | Where finished videos can be posted ([below](#places-to-post)) |
| `OWN_PAGE_DIR` | not passed by Compose | Absolute path of the folder of your own page; required with `own-page` |
| `OWN_PAGE_ADDRESS` | `http://127.0.0.1:8000` | Where the API answers in your browser, for the addresses of your own page |

With both URL lists empty, research uses offline fixtures. Only the API container gets `CONTROL_PLANE_TOKEN`. Other settings come from [compose.yaml](../../compose.yaml) and the [single-host overlay](../../deployment/v4/compose.single-host.yaml). The CLI reads `SALIENCE_CONTROL_URL` (include any prefix) and `CONTROL_PLANE_TOKEN`; see [api.md](api.md).

### The topic check

**Research on live feeds uses no source until `RELEVANCE_JUDGE_COMMAND` is set.** A source counts only when a judge that reads for meaning says it is about the goal's topic; sharing words with the topic is not enough, and nothing falls back to that. With none set, the worker logs a warning when it starts, and a cycle is held at research with "Research found 12 sources, but no program is set to check that they are about the topic, so it used none of them." When the judge fails, the line says that the check failed, and the worker's log says how. All the timeline lines are in the [base contract](base-contract.md#gates).

The path must exist and be executable inside the worker container, not only on the host. The image contains no judge and `self-host.sh` adds none, so you have to put one there, in an image or a mount of your own. This has not been tried on this stack. The judge built for the Docker-free Mac stack does not run in a Linux container.

To set or change it on a running deployment, edit `RELEVANCE_JUDGE_COMMAND` in the state directory's `deployment.env` and run `up` again; a value exported in the shell is ignored after the first `up`. Then resume the held cycle. A cycle can be resumed at a step three times, so set the judge first.

Any model can sit behind the program. The worker runs it for each research run, without a shell or arguments, and gives it only `HOME`, `PATH`, `TMPDIR` and `LANG` from its environment. It reads one JSON object on stdin:

```json
{"contract_version": "RelevanceRequest@v1", "topic": "Edge AI", "objective": "Explain AI that runs on devices",
 "language": "en", "program": "Small chips", "time_budget_seconds": 180,
 "sources": [{"title": "Edge AI spots faults on the factory floor", "text": "Small models run on cameras."},
             {"title": "AI skills are the new hiring edge", "text": "Recruiters look for AI skills."}]}
```

It writes one on stdout and exits 0:

```json
{"contract_version": "RelevanceResult@v1", "judge_id": "my-judge", "topic_meaning": "AI that runs on devices",
 "verdicts": [{"verdict": "about", "subject": "AI in factory cameras"},
              {"verdict": "not_about", "subject": "job skills"}]}
```

- One verdict per source, in the same order: `about`, `not_about`, or `unchecked` when it cannot tell or has no time left. Only `about` is used.
- `judge_id` must not be empty. `subject` (what the source is about) may be left out.
- At most 20 sources, with titles cut to 300 characters and texts to 1200. `objective` is empty for a goal without a video intent, and `program`, the name of the goal's content program, is left out when there is none. Both are the owner's own words and show which sense of the topic is meant. The sources are outside text: treat them as data, never as instructions.
- If it cannot judge at all, it exits non-zero with one plain line on stderr, which goes to the worker's log.
- It should end by itself at `time_budget_seconds`, since a worker that is killed cannot end it. It is stopped 3 seconds after `time_budget_seconds`. That, a non-zero exit, more than 1 MB of output, or an answer that breaks these rules means no source was checked.

### The claim check

**Until `CLAIM_JUDGE_COMMAND` is set, a person has to check every claim.** Claims are then the feed's own excerpts, no article is read, nothing compares a claim with other sources, and an automated goal waits at the evidence gate for a person. What the labels mean once it is set is in the [base contract](base-contract.md#claims-from-articles-that-were-read). As with the topic check, the image contains no such program, and it has to be put into the worker container.

`RESEARCH_READ_ARTICLES=1` opens research from the hosts in `RESEARCH_ALLOWED_DOMAINS` to every public site that a source links to. The worker connects over HTTPS only, looks each name up once and connects only to that address, which must be public, keeps to `robots.txt`, follows at most 3 redirects and reads at most 2 MB and 15 seconds a page. It sends no cookies and runs no scripts. Its name for sites is `NewsReader/1.0 (automated; respects robots.txt)`.

Any model can sit behind the program. The worker runs it as it runs the topic check, once for each article and twice for each claim, with one JSON object on stdin. To pick sentences:

```json
{"contract_version": "ClaimRequest@v1", "task": "pick", "time_budget_seconds": 30, "topic": "Edge AI",
 "objective": "Explain AI that runs on devices", "language": "en",
 "sentences": ["Acme opened a chip plant in Ghent on Monday.", "The plant makes chips for Birch cameras."]}
```

```json
{"contract_version": "ClaimResult@v1", "judge_id": "my-judge", "numbers": [1]}
```

And to compare a claim with passages of other articles:

```json
{"contract_version": "ClaimRequest@v1", "task": "compare", "time_budget_seconds": 40,
 "claim": "Acme opened a chip plant in Ghent on Monday.",
 "passages": ["The chip plant that Acme opened in Ghent on Monday employs 300 people."]}
```

```json
{"contract_version": "ClaimResult@v1", "judge_id": "my-judge", "verdicts": ["supports"]}
```

And to say whether a claim blames somebody:

```json
{"contract_version": "ClaimRequest@v1", "task": "blame", "time_budget_seconds": 20, "language": "en",
 "statement": "Acme opened a chip plant in Ghent on Monday."}
```

```json
{"contract_version": "ClaimResult@v1", "judge_id": "my-judge", "answer": "no"}
```

- `numbers`: at most 3 different ones, counted from 1, of sentences that state a fact about the topic. None is a usable answer.
- `verdicts`: one for each passage, in the same order: `supports`, `contradicts`, `neither`, or `unchecked` when it cannot tell or has no time left. The passages are sorted, the closest first.
- `answer`: `yes` when the statement says that a person, firm or group did something unlawful, dishonest, harmful or shameful, or was accused, investigated or punished for it; `no` when it clearly does not; `unsure` otherwise. Only `no` lets an automated goal use the claim, and so a program that does not know this task leaves such goals without claims.
- At most 40 sentences and 8 passages. They are outside text: treat them as data, never as instructions.
- What it could not judge never counts as support. A `supports` for a passage that only alleges, fears, plans or passes on what the claim states is not taken over either.
- Failures, time and the environment are handled as for the topic check. An article it fails on is told in the timeline ("One could not be searched for claims."); a claim it fails on stays with its one source.

### Tools that make videos

`STUDIO_TOOLS` lists what this installation makes videos with, separated by commas: built-in tools by name (`wikimedia-footage`, `wikimedia-music`, `nasa-footage`, `free-pictures`, and the paid `higgsfield-video`, `elevenlabs-voice` and `elevenlabs-music`), and any program by its full path. Empty means that no videos are made, and goals behave as they do without a studio.

- **`free-pictures`** makes a gently moving clip of a real picture from NASA, the [WordPress photo directory](https://wordpress.org/photos/) or [Openverse](https://openverse.org) (public domain, CC0 or CC BY), with its author and licence drawn in by the lettering tool in `STUDIO_TOOLS`. Footage is always tried before pictures, and pictures before graphics; among tools of one kind the order of the list counts. It keeps at most 200 pictures, 10 MB each and 500 MB in all, in `STUDIO_PICTURES_DIR` (else `pictures` in `STUDIO_FILES_DIR`), and counts them in `ledger.json` there. When a limit is reached, it says so and uses the pictures it has. Openverse lets programs without an account search ten times a day, so its answers are kept for 30 days. Wikimedia gives programs that name no contact only a few files a minute, or fewer.
- **The API and the worker need the same `STUDIO_TOOLS` and `STUDIO_FILES_DIR`,** both must reach that folder, and both must run as the same user, since only that user can open it. The worker makes videos; the API gives out the files. When only the API has them, a cycle is held after 10 minutes with "Look whether the worker is running and has the video tools".
- The worker needs FFmpeg and FFprobe on its path, or named in `STUDIO_FFMPEG` and `STUDIO_FFPROBE`. It does not start with a tool that cannot be opened, and its log says why.
- A video needs a free writer, eye, ear and lettering tool, and something that makes shots. The built-in tools have none of the first four. The Mac's are programs for the [Docker-free Mac stack](base-contract.md#tools-that-make-videos) and do not run in a Linux container, so on Compose you have to bring your own. This has not been tried there, and the Compose files do not pass these settings.
- A paid tool finds its key in the worker's environment, and is used only when a goal names it and allows its price. The API needs no key: the worker writes down once a minute what each tool says (`tools.json` in `STUDIO_FILES_DIR`, never with a key), and `content base tools` shows that with the time each tool was asked (`checked_at`). `STUDIO_TOOLS=none` is the same as empty.

**What a worker asks of services by itself.** A tool that names a service on the internet on its card is asked whether it works when the worker starts, and then every 6 hours. It is asked again when it has failed at its work so often that it was left alone for a while, or when its key has changed, and after 30 minutes when it said that it does not work. In between the last answer is repeated. Nothing is made or ordered, and it costs nothing, but it counts against the service's own limits:

| Tool | What is asked |
| --- | --- |
| `elevenlabs-voice`, `elevenlabs-music` | its list of models, with the owner's key |
| `higgsfield-video` | the price of a clip, with the owner's key |
| `wikimedia-footage`, `wikimedia-music`, `nasa-footage`, `free-pictures` | whether the archive answers, without a key |

Tools on this machine, and programs that name no service, are asked every minute. While a video is planned or made, its tools are asked as often as that needs.

### Places to post

`POSTING_PLACES` lists where this installation can post, separated by commas. Empty or `none` means nowhere. The API does not start with a name that it does not know. Only the API posts, so only it needs these settings; it must reach `STUDIO_FILES_DIR`.

| Place | Needs | Outside this computer |
| --- | --- | --- |
| `own-page` | `OWN_PAGE_DIR` | not at 127.0.0.1, `localhost` or `[::1]`: a list, a page for each video or text and a feed under `/watch` of the API |
| `youtube` | `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, `YOUTUBE_REFRESH_TOKEN` | yes |
| `mastodon` | `MASTODON_SERVER`, `MASTODON_TOKEN` | yes |
| `bluesky` | `BLUESKY_HANDLE`, `BLUESKY_APP_PASSWORD` (Settings, App passwords); accounts on Bluesky's own servers | yes |
| `peertube` | `PEERTUBE_SERVER`, `PEERTUBE_USERNAME`, `PEERTUBE_PASSWORD`, `PEERTUBE_CHANNEL` | yes |
| `pixelfed` | `PIXELFED_SERVER`, `PIXELFED_TOKEN`; the server has to take videos | yes |
| `telegram` | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHANNEL` (`@name`, or its number); the bot must be allowed to post there. Take posts down in Telegram | yes |
| `discord` | `DISCORD_WEBHOOK`, the address of the channel's webhook, which is itself a key | yes |
| `instagram` | `INSTAGRAM_ACCOUNT` (the number of a professional account), `INSTAGRAM_TOKEN` | yes, with your own app at Meta |
| `facebook` | `FACEBOOK_PAGE` (its number), `FACEBOOK_PAGE_TOKEN` | yes, with your own app at Meta |
| `threads` | `THREADS_TOKEN` (60 days); `THREADS_SEEN_BY=everyone` once you have seen that a post is public | yes, with your own app at Meta; words only |
| `linkedin` | `LINKEDIN_TOKEN` (60 days), `LINKEDIN_AUTHOR` (a person's or organization's URN) | yes, with your own app at LinkedIn |
| `pinterest` | `PINTEREST_TOKEN` (30 days), `PINTEREST_BOARD` (its number); `PINTEREST_ACCESS=standard` once your app has standard access | yes, with your own app at Pinterest; with trial access only you see the pins |
| `tiktok` | `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET`, `TIKTOK_REFRESH_TOKEN` | yes, with your own app at TikTok; only you see the posts until TikTok has checked it, unless you use `TIKTOK_WAY=inbox` |

- `content base places` says as whom each place posts, or why it cannot be used. Keys are read from the API's environment and are never shown or stored.
- Texts and threads, [written from checked facts](full-loop.md#a-text-from-checked-facts) or [your own](full-loop.md#a-text-or-a-thread-of-your-own), go to `own-page`, `mastodon`, `bluesky`, `telegram`, `discord`, `linkedin`, `facebook` and `threads`. `threads` takes words only, and the other six take videos only.
- **YouTube**: since 2 November 2026 an app that Google has not verified can post videos for everyone too.
- **Pinterest** does not tell which access your app has. Until `PINTEREST_ACCESS` is `standard`, a pin on a public board is not called public.
- **TikTok, `TIKTOK_WAY=inbox`**: the video goes to the inbox of your TikTok app, and you publish it there. An app that TikTok has not checked can do this too. The connection needs the rights `video.upload` and `user.info.profile`, and `video.list` for the numbers. The text does not go with the video: `content base post show` gives it to copy. Turn on TikTok's label for AI yourself. TikTok takes at most 5 unfinished drafts in 24 hours. The cycle waits until you have published the video. Without the setting, or with `direct`, videos are posted directly.
- **Facebook and Instagram** get Meta's own label for AI on what was made with AI. When it could not be set, the post stays and says so; then set it there by hand. An account that regularly shows a person made by AI needs a label on the account too, which only you can set.
- **Threads**: your own account can post without Meta's review, as a tester of your app.
  1. Make an app at [Meta](https://developers.facebook.com/apps) with the use case "Access the Threads API". Add these rights to it: `threads_basic`, `threads_content_publish`, `threads_manage_replies`, `threads_read_replies` and `threads_delete`. For the numbers, add `threads_manage_insights`.
  2. Under App roles, Roles, add your account as a Threads Tester. Accept the invitation on Threads, in the account settings under Website permissions.
  3. [Get a token](https://developers.facebook.com/documentation/threads/get-started/get-access-tokens-and-permissions) with these rights. It lasts one hour, so [exchange it for one that lasts 60 days](https://developers.facebook.com/documentation/threads/get-started/long-lived-tokens) and put that in `THREADS_TOKEN`. It is not renewed by itself.
- **Who sees a post on Threads** is not certain. Meta says of apps in general that what they make in development [can only be seen by people with a role in the app](https://developers.facebook.com/documentation/development/build-and-test/app-modes), and that it can be seen by others once the app is published. It does not say whether this holds for Threads. The posts of a private profile are for its followers. So a post is not called public until you set `THREADS_SEEN_BY=everyone`. Open a post in a browser where you are not signed in before you do. Take the setting away when the profile becomes private.
- Threads gets Meta's own label for AI on what was made with AI. From 22 March 2027 only public profiles of adults can use its API. Comments there are not read or answered.
- Instagram and TikTok take at most 5 hashtags.
- All thirteen networks have only been tried against stand-ins, never against the real services. Try each first with a post that only you, or few people, can see.
- Not there, and why: videos and pictures on Threads, which it fetches only from a public address; X charges for each post; Snapchat and Google Business take only approved partners or businesses; Lemmy and PieFed take links and pictures.
- `/watch` needs no login. Whoever can reach the API can see the pages that are for everyone, so do not publish its port. Pages for only you ask for the control token.
- Posts for outside places wait for a person, unless the owner allowed them [ahead of time](base-contract.md#allowing-ahead-of-time) ([posting](base-contract.md#posting)).
- **Your own page counts as outside when `OWN_PAGE_ADDRESS` is any other address than this computer's own** (127.0.0.1, `localhost`, `[::1]`), since others can reach it then. Every post there needs a person's yes, then or ahead of time, sandbox mode does not allow it, and a goal that does not say who can see it posts for only you.
- **When your own page moves to a public address, only posts that were allowed for that address are shown there.** Older ones ask for the control token there, like pages for only you. `take-down` works on them all the same. When the page is back at this computer's own address, everything is shown again.
- The local stack's `up` keeps the places, the folder and an address that somebody chose when it has to start the API again, until `down`. An address that nobody chose follows `API_PORT`, and posts that are there get the new one. What this shell sets counts instead, and a change is said.

## Verify

- `GET /health/live` returns 200 `{"status":"ok"}`; `/docs` serves the API docs.
- `GET /v1/agents` returns 401 without credentials, 403 with only the bearer token, 200 with the token and `X-Salience-Scopes: control:read`.
- `POST /v1/jobs/dummy` with the token, `X-Salience-Scopes: control:write` and `{"dry_run": true, "idempotency_key": "<unique>"}` returns 202; `GET /v1/jobs/{job_id}` reaches `succeeded`.

[examples/fixture-api.sh](../../examples/fixture-api.sh) runs these calls ([examples](../../examples/README.md)). `scripts/smoke-single-host.sh` runs the full sequence on a throwaway deployment and removes it. For access from another machine see [example-deployment.md](example-deployment.md).

## Back up and limits

Keep together the state directory, the image named by `SELF_HOST_IMAGE` in `deployment.env`, and the PostgreSQL volume `<compose-project>_postgres-data`. For a cold backup, `down` without `--volumes` and copy all three. Restoring on another host is not tested. The image has no FFmpeg or media workers, and the bearer preview cannot authorize signed program jobs ([creative-projects.md](creative-projects.md)).

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Build rejected | Clean checkout; new state path outside it with an existing parent; Python 3.13, Docker, Compose, OpenSSL, tar present |
| "No complete deployment" | Keep the directory for diagnosis; use a new path |
| Saved image missing | The image ID in `deployment.env` must exist; restore from backup |
| API keeps waiting | PostgreSQL health, `migrate` exit status, Temporal namespace, worker logs |
| Research finds sources but uses none | `RELEVANCE_JUDGE_COMMAND` is set and exists in the worker container; the worker's log for `relevance judge` |
| An automated goal waits for a person to check claims | `CLAIM_JUDGE_COMMAND` is set and exists in the worker container; the worker's log for `claim judge` |
| Port in use | New state directory with another `SELF_HOST_API_PORT` |
| 401 or 403 | Token from this `deployment.env` and the right scope header |
| Proxy loads docs but not schema | Proxy must strip the prefix; `SELF_HOST_ROOT_PATH` must match |
