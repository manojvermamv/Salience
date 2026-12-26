# Connect the places you post to

After this page, Salience can post to your own accounts, each time after your yes.

Your own page on this computer works without any setup. Read [what works today](../../README.md#what-works-today) before you rely on a network.

## Steps

1. Choose your places. Use their names from the table below, with commas.

```bash
export POSTING_PLACES=own-page,mastodon
```

2. Give each place its settings. For a secret, type it so that it is not shown and not kept in your shell history. Press Enter after you paste it.

```bash
read -rs MASTODON_TOKEN
```

```bash
export MASTODON_TOKEN
```

```bash
export MASTODON_SERVER=https://mastodon.example
```

3. The [always-on service](always-on.md) never saves keys. If you installed it, remove it first. Your data stays.

```bash
scripts/service.sh uninstall
```

4. Restart from the same terminal. Give your other [settings](settings.md) again too.

```bash
scripts/dev-local-stack.sh down
```

```bash
scripts/dev-local-stack.sh up
```

5. Check each place. It says as whom it posts, or why it cannot be used.

```bash
content base places
```

6. Try a post that only you can see. Then say yes on the page (`content base open`).

```bash
content base post-text "A test post" --to mastodon --who-can-see only_me
```

For a place that takes only videos, use a finished video. `content base status` shows its id.

```bash
content base cycle post CYCLE_ID youtube --who-can-see only_me
```

Some places cannot hide a post. For those, try first with a private or test account or channel.

7. Take a post down. `content base posts` shows the post ids.

```bash
content base post take-down POST_ID
```

Salience does not keep your place keys. Set them again each time you start it.

## The places

This table follows the files in [the places folder](../../src/salience/posting/places/).

| Name | Settings | Note |
| --- | --- | --- |
| `own-page` | `OWN_PAGE_DIR` (filled in for you) | Videos, texts, slides |
| `youtube` | `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, `YOUTUBE_REFRESH_TOKEN` | Videos; your own app |
| `mastodon` | `MASTODON_SERVER`, `MASTODON_TOKEN` | Videos, texts, threads, slides |
| `bluesky` | `BLUESKY_HANDLE`, `BLUESKY_APP_PASSWORD` | Make the password under Settings, App passwords. Accounts on Bluesky's own servers. Public only |
| `peertube` | `PEERTUBE_SERVER`, `PEERTUBE_USERNAME`, `PEERTUBE_PASSWORD`, `PEERTUBE_CHANNEL` | Videos |
| `pixelfed` | `PIXELFED_SERVER`, `PIXELFED_TOKEN` | Videos; your server must take them. Public only |
| `telegram` | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHANNEL` (`@name` or number) | Make the bot an administrator that may post. Take posts down in Telegram |
| `discord` | `DISCORD_WEBHOOK` | The webhook address of a channel. It is a secret. Public only |
| `facebook` | `FACEBOOK_PAGE` (number), `FACEBOOK_PAGE_TOKEN` | A Page; your own app |
| `instagram` | `INSTAGRAM_ACCOUNT` (number), `INSTAGRAM_TOKEN` | Videos; professional account; your own app |
| `threads` | `THREADS_TOKEN`, optional `THREADS_SEEN_BY` | Words only; your own app |
| `linkedin` | `LINKEDIN_TOKEN`, `LINKEDIN_AUTHOR` | Your own app |
| `pinterest` | `PINTEREST_TOKEN`, `PINTEREST_BOARD`, optional `PINTEREST_ACCESS` | Videos; your own app |
| `tiktok` | `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET`, `TIKTOK_REFRESH_TOKEN`, optional `TIKTOK_WAY` | Videos; your own app. Take posts down in TikTok |

`content base places` always tells whether each place can be used, and why not.

## Places that need your own app

Make the app on the developer site of the network. Then:

**Facebook**

1. Get a Page access token with `pages_manage_posts` and `pages_read_engagement`.
2. For comments, add `pages_read_user_content` and `pages_manage_engagement`.
3. Set `FACEBOOK_PAGE` to the number of the Page.

**Instagram**

1. Use a professional account and an app with Facebook Login.
2. Get a token with `instagram_basic` and `instagram_content_publish`.
3. For comments, add `instagram_manage_comments`. For numbers, add `instagram_manage_insights`.

**Threads**

1. Make an app at [Meta](https://developers.facebook.com/apps) with the use case "Access the Threads API".
2. Add `threads_basic`, `threads_content_publish`, `threads_manage_replies`, `threads_read_replies` and `threads_delete`. For numbers, add `threads_manage_insights`.
3. Under App roles, add your account as a Threads Tester. Accept the invitation in Threads, under Website permissions.
4. Get a token, then [exchange it for a long one](https://developers.facebook.com/documentation/threads/get-started/long-lived-tokens). It runs out after some weeks and is not renewed for you.
5. Open a post where you are not signed in. If you can see it, set `THREADS_SEEN_BY=everyone`.

**LinkedIn**

1. Get a token that may post as you or as your organization. It runs out after some weeks; LinkedIn says when.
2. Set `LINKEDIN_AUTHOR` to `urn:li:person:...` or `urn:li:organization:...`.

**Pinterest**

1. Get a token and the number of a board. The token runs out after some weeks; Pinterest says when.
2. With trial access, only you see your pins. When your app has standard access, set `PINTEREST_ACCESS=standard`.

**TikTok**

1. Get the client key, client secret and a refresh token with `video.publish`.
2. Until TikTok has checked your app, it can post only for yourself, on a private account.
3. Or set `TIKTOK_WAY=inbox`. You need `video.upload`, `user.info.profile` and, for numbers, `video.list`. The video goes to your TikTok inbox. Publish it there, and copy the text from `content base post show POST_ID`. Turn on TikTok's AI label yourself.

**YouTube**

1. Get an OAuth client id, client secret and refresh token.
2. Allow the right `https://www.googleapis.com/auth/youtube.force-ssl`.

## Your own page

- `OWN_PAGE_DIR` is the folder of the page. `OWN_PAGE_ADDRESS` is where people reach it.
- At `127.0.0.1`, `localhost` or `[::1]` only this computer can open it.
- Any other address counts as **outside**. Then every post there needs your yes, like a network.

## If it does not work

- Run `content base places` and read `why_not`.
- After you change a setting, run `down` and then `up` again.
- A token that ran out: make a new one and restart.
- See [troubleshooting](troubleshooting.md).
