# After an upgrade

This guide says what to check after a new version, and how to go back to an older one.

## Upgrade

1. Make a copy of the database. [Always on](../guide/always-on.md) shows how to back up.
2. Let videos that are being made end, or stop them.
3. Update the API and the worker together. An older one cannot read everything that a newer one writes.
4. Start the stack. It brings the tables of the database up to date by itself.
5. See whether something waits for you:

   ```bash
   .venv/bin/content base status
   ```

- **"What was saved is damaged, so it cannot be read."** The API or the worker is still the older version. Nothing is lost. Do not end the cycle and do not pay for a new video. Update both, then let the cycle go on.
- **"Its research ran before an update".** End that cycle and start a new one.
- **A claim is asked about again.** Claims from before a change in how they are compared need one more yes.

### An older database

The first file in [migrations/versions/](../../migrations/versions/) is a baseline: it makes the database in one step, as it stood before the base's own tables came. A later file removes the tables that only the first design used.

- **A database that is newer than the baseline** is brought up to date as always. The removal deletes the first design's tables with what is in them, such as old test scripts. Goals, cycles, claims, videos and posts stay. If you still need something from those tables, read it from your backup.
- **A database that is older than the baseline** is not known to this version, and the stack says that it cannot find its revision. Update it first with a version that still has the whole history, then with this one.

## Go back to an older version

Going back can lose data, so restore the backup if you can. Without one, follow these steps.

1. Stop everything:

   ```bash
   .venv/bin/content base stop-all
   ```

2. Wait until `content base status` shows that nothing goes on.

3. Take down the posts that should not stay. An older version may not know them, and then it cannot take them down. It also cannot list posts while one without a video is in the database.

4. Look for videos that somebody accepted as they are. An older version can never read these:

   ```sql
   SELECT DISTINCT production_id FROM base_production_changes WHERE document -> 'change' ->> 'kind' = 'accept_video';
   ```

   If you need one of them, keep the newer version, or restore the backup.

5. Stop Salience. A service is stopped as [always on](../guide/always-on.md#stop-or-remove) shows, the local stack with:

   ```bash
   scripts/dev-local-stack.sh down
   ```

   That stops PostgreSQL too. Start only PostgreSQL again. On a Mac, with the usual folder and port:

   ```bash
   "$(brew --prefix postgresql@17)/bin/pg_ctl" -D ~/.local/share/salience/dev/pgdata -o "-p 55432 -c listen_addresses=127.0.0.1 -c unix_socket_directories=''" -w start
   ```

6. Run this once on the database. It takes out of the saved videos what older code does not know:

```sql
UPDATE base_productions SET document =
  (document #- '{settings,captions}' #- '{settings,titles}' #- '{settings,sound}') - 'given_up' - 'preview' || jsonb_build_object('shots', (
  SELECT coalesce(jsonb_agg(shot - 'is_graphic' ORDER BY place), '[]')
  FROM jsonb_array_elements(document -> 'shots') WITH ORDINALITY AS every(shot, place)));
UPDATE base_takes SET document = document #- '{order,words}' WHERE document -> 'order' ? 'words';
UPDATE base_goals SET spec = spec #- '{video,captions}' #- '{video,titles}' #- '{video,sound}' WHERE spec ? 'video';
```

7. If the older version needs older tables, take the migrations back. **This deletes what they added, and going forward again does not bring it back.** Read `downgrade()` in each file in [migrations/versions/](../../migrations/versions/) that you go below. The baseline and the removal of the first design cannot be taken back: a version from before one of them needs the backup. `DATABASE_URL` has to name your database, and `REVISION` is the newest migration that the older version has:

   ```bash
   .venv/bin/python -m alembic downgrade REVISION
   ```

8. Start the older API and the older worker.

What changes for videos: a shot that was a graphic is made again as footage, and captions are whole lines again. A video in which somebody chose a newer way to join shots, a chart, or other captions or titles stays unreadable for the older version. Let it end before you go back.

## Schedules from very old versions

Very old versions could start research and posting by schedules in Temporal. Those schedules go on by themselves, and `stop-all` does not see them. Look once, with your own Temporal address:

```bash
temporal schedule list --address 127.0.0.1:7233
```

Delete each one that you find, with its ID in place of `ID`:

```bash
temporal schedule delete --address 127.0.0.1:7233 --schedule-id ID
```
