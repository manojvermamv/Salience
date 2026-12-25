# Keep the local stack running

`scripts/service.sh` keeps the [stack without Docker](base-contract.md#run-it-on-a-mac-without-docker) running on a Mac: it starts it after a login, starts again what died, makes a backup each day and keeps the logs small. It uses launchd, needs no `sudo`, and changes no system setting.

## Turn it on

Save the settings first, with the variables that you give to `up`:

```bash
MOCK_PORT=8091 \
SALIENCE_DEV_LIVE_RESEARCH=1 \
RESEARCH_RSS_SEARCH_URLS='https://www.bing.com/news/search?q={topic}&format=rss&setlang={language}' \
RESEARCH_ALLOWED_DOMAINS=www.bing.com \
SALIENCE_DEV_LIVE_STUDIO=1 \
scripts/service.sh save-settings
```

To keep the tools that the running worker makes videos with, add `STUDIO_TOOLS="$(sed -n 1p ~/.local/share/salience/dev/worker-studio)"`. Look at the paths that `save-settings` prints: a tool in a temporary folder such as `/private/tmp` is gone after a restart, and with one tool missing the stack makes no videos at all. Move it first. Then:

```bash
scripts/service.sh install
scripts/service.sh status
```

A stack that already runs is taken over as it is, and gets the saved settings when a part is started again. To give them to all of it, run `scripts/dev-local-stack.sh down` before `install`.

**After a restart of the Mac** it starts when you log in, not before. For a Mac that nobody attends, these are yours to set:

- Automatic login: System Settings, Users & Groups. It cannot be on together with FileVault.
- No sleep, and a start after a power cut: `sudo pmset -a sleep 0 autorestart 1`. While the Mac sleeps, nothing runs.

**If `install` says that the supervisor does not run** and `logs/service-launchd.log` says `Operation not permitted`, macOS keeps programs that launchd starts out of the Desktop, Documents and Downloads folders. Move the checkout elsewhere, such as `~/Salience`, make its `.venv` again and run `install` there. Giving `/bin/bash` Full Disk Access also works, but then every bash script has it.

## Commands

| Command | What it does |
|---|---|
| `save-settings` | Saves what this shell sets. What it does not set stays as it was saved, and an empty value takes a setting away. |
| `install` | Loads the service. Run it again after `save-settings`: it stops the stack and starts it with the new settings. |
| `uninstall` | Stops the stack and the service, and removes the service. Data, settings and backups stay. |
| `status` | The service, the saved settings, the newest backup, the free space and the stack. |
| `run` | The supervisor itself, here in the terminal. Ctrl-C stops it and the stack. |
| `print-plist` | Prints what `install` would write. |
| `backup [DIR]` | Makes a backup now. |
| `restore-test [DIR]` | Checks that the newest backup can be restored. |

Everything is in the stack's state folder, `~/.local/share/salience/dev`. `SERVICE_STATE_DIR` names another one.

To stop the stack for a while, use `uninstall` and later `install`. After `dev-local-stack.sh down` alone, the supervisor starts it again within half a minute.

## Settings

They are in `settings` (mode 600), one `NAME=value` on a line. The file is read as text and never run. Only the names in `SETTINGS` in `service.sh` are saved: ports, research, studio and posting. **Keys, tokens and passwords are never saved.** An address with a user, a password or something like `api_key=` in it is refused. A secret in the path of an address cannot be recognised, so do not save such an address.

So a place to post that needs its own keys cannot be used by the service, and neither can a tool that needs one. With such a place in `POSTING_PLACES` the stack does not start; `save-settings` warns about it.

When no `MOCK_PORT` is saved, the service uses 8091 and not the stack's 8081, which the Metro bundler uses too.

## What the supervisor does

It looks every 30 seconds and writes to `logs/service.log`.

- **A part that died:** it runs `up`, which starts only what is missing. When that does not help, or the part dies again, the pauses grow from 30 seconds to 15 minutes. After 10 good minutes they start anew.
- **A port that another program uses:** the log names it, and it is tried again later. The other program is never stopped.
- **Sleep:** after a long gap everything gets one more round to wake up.
- **Two supervisors:** the second one ends at once. When the supervisor itself dies, the stack goes on, and launchd starts another one that takes over.
- **Logs over 20 MB** are copied to `.1`, `.2` and `.3` and emptied. A few lines written during the copy can get lost. `temporal.db` is no log and is left alone, so look at its size now and then.
- **Less than 8 GB free:** a warning in the log, once an hour.

It sees that a process is gone, not that it hangs. And it runs the code of this checkout as it is at that moment, migrations included, so a part that restarts while you work on `src/` runs your unfinished work.

## Backups

Once a day the `salience` database goes to `backups/` (mode 600), and the newest 7 stay. A backup gets its name only once it was written and read back whole. Not in it: Temporal's own database, which holds the work that is under way, and the folders with videos, pictures and the page. The backups are on the same disk, so copy them elsewhere, or run `backup /Volumes/...`.

`restore-test` restores the newest backup into a database of its own, compares the number of rows of every `base_*` table with the backup, and drops that database. Nothing here restores over the live one.
