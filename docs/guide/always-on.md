# Keep it running

This guide makes Salience start by itself, keep running and back itself up.

[Install it](install.md) first. It works with launchd on a Mac and with systemd on Linux, and needs no `sudo`.

## Turn it on

1. Save your settings. Give the same ones that you give to `up`. Keys and passwords are never saved.

```bash
SALIENCE_DEV_LIVE_RESEARCH=1 SALIENCE_DEV_LIVE_STUDIO=1 \
RESEARCH_RSS_SEARCH_URLS='https://www.bing.com/news/search?q={topic}&format=rss&setlang={language}' \
RESEARCH_ENCYCLOPEDIAS=wikipedia \
RESEARCH_ALLOWED_DOMAINS=www.bing.com,en.wikipedia.org \
scripts/service.sh save-settings
```

2. Install the service.

```bash
scripts/service.sh install
```

3. Check it. You see the service, the saved settings, the newest backup, the free space and each part.

```bash
scripts/service.sh status
```

## The log

The service writes what it does here:

```bash
tail -f ~/.local/share/salience/dev/logs/service.log
```

The other logs are in the same folder.

## When it starts

- It starts when you log in. While the computer sleeps, nothing runs.
- On a Mac that nobody watches, turn on automatic login in System Settings, and stop the Mac from sleeping.
- On Linux it stops when you log out. To run it from the start of the computer:

```bash
loginctl enable-linger
```

## Back up and restore

The service makes a backup of the database each day, in `~/.local/share/salience/dev/backups`. It keeps only the newest ones.

1. Make a backup now.

```bash
scripts/service.sh backup
```

You can name a folder on another disk after `backup`. Do this: a backup on the same disk is lost with the disk.

2. Check that the newest backup can be restored. This does not touch your live data.

```bash
scripts/service.sh restore-test
```

A backup holds the database only. Videos, pictures, your page and work that is under way are not in it. No command here restores over your live data.

## Update to new code

The service runs a **copy** of the code. New code does nothing until you install again.

1. Make a backup (above), and read [upgrading.md](../dev/upgrading.md).
2. Get the new code, then update the packages.

```bash
uv pip install --python .venv/bin/python -e '.[dev]'
```

3. Install again. It copies the code and restarts Salience.

```bash
scripts/service.sh install
```

## Change a setting

Run `save-settings` with the new value, then `install` again. An empty value removes a setting.

## Stop or remove

This stops Salience and removes the service. Your data, settings and backups stay.

```bash
scripts/service.sh uninstall
```

Use this also to pause for a while. `dev-local-stack.sh down` alone does not work: the service starts it again.

## If it does not work

- **`install` says the supervisor did not run, and `logs/service-launchd.log` says `Operation not permitted`:** macOS keeps services out of the Desktop, Documents and Downloads folders. Move the state folder, or any tool named in `STUDIO_TOOLS`, out of them.
- **A saved path into the Salience folder is refused:** the service uses its copy, in `~/.local/share/salience/dev/app`. Write that path instead.
- **A place that needs its own keys:** the service cannot use it, because keys are never saved in its settings. With such a place in `POSTING_PLACES`, it does not start.
- **A warning about free space:** free some disk space.
