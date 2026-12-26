# Posting to social networks: state on 26 December 2026

How to read it
- **[C]** certain: read on the network's own page, in the project's file, or in the study itself.
- **[C*]** TikTok only: read in the Internet Archive's copy of TikTok's own page (date given). developers.tiktok.com answered 503 to every request from this machine.
- **[N]** not certain: second-hand, or a summary from a search. Check it before relying on it.
- "We" is this repository, as read on branch `feat/social-media-loop`. Nothing was changed, installed or signed up for.
- Meta's pages were read through a tool that condenses the page. Numbers were given by it, the wording was not checked letter for letter.

---

## 0. Ranked: what we should build or change

| # | Change | Why | Source | Size |
| --- | --- | --- | --- | --- |
| 1 | **Facebook: set Meta's real AI label.** Today `places/facebook.py` only writes "Made with AI." in the text. After the video is processed, read `post_id` of the video and POST `is_ai_generated=true` to `/{page_post_id}` (same for text posts); a failed label becomes a `reason` on `live`. Or use `/video_reels`, whose publish call takes the field | Since 2 Dec 2026 realistic AI video, images **and realistic-sounding audio** without Meta's disclosure cannot be recommended to non-followers; repeats limit the whole account. A sentence in the caption is not named as a disclosure. Our AI voice alone can trigger it | 2.2, 2.13; Postiz `facebook.provider.ts` | small |
| 2 | **TikTok: a "send to my inbox" way** (`/v2/post/publish/inbox/video/init/`, right `video.upload`), then status `SEND_TO_USER_INBOX`, then `PUBLISH_COMPLETE` | An app that has not been audited posts only privately, and TikTok's rules name a tool for uploading to accounts you or your team manage as **not acceptable**. So a self-hosted owner should not count on passing. The inbox way is the realistic one to go public. Caption does not travel: show it to copy. At most 5 waiting drafts in 24 h | 2.4 | medium |
| 3 | **TikTok: small faults in the direct post.** Send `brand_content_toggle` and `brand_organic_toggle` (now listed as required), accept the error `invalid_param` (we look only for `invalid_params`), send `video_cover_timestamp_ms`, and ask the owner about comments, duet, stitch instead of copying the account's setting | Current reference page; rules for the posting screen | 2.4 | small |
| 4 | **Covers on Instagram and TikTok.** Send `thumb_offset` (ms) and `video_cover_timestamp_ms` with the best frame. We send neither, so both take the first frame | Default is frame 0 in both references. `cover_url` needs a public address, the offset does not | 2.1, 2.4 | small |
| 5 | **A new kind of post: pictures (1 to 20), "carousel".** One deck, drawn once, sent as: LinkedIn PDF document, Facebook photos, X and Bluesky and Mastodon and Telegram and Pinterest pictures. These take a local file. Instagram, Threads and TikTok photos need a **public address** (see 6) | Strongest format on LinkedIn and Instagram in several large samples (Buffer 52M, Socialinsider 62.7M and 72.6M, Metricool 24.4M). Weak on TikTok | 3.4, 4 | large (LinkedIn PDF first: medium) |
| 6 | **A public place for files, chosen by the owner** (their own domain or bucket, address unguessable, deleted after the post is live). Opens Instagram pictures and carousels, Threads, and TikTok photos | Instagram's upload from a file is for video only; Threads takes only addresses; TikTok photos only from a verified domain | 2.1, 2.3, 2.4 | medium |
| 7 | **Correct what we tell the owner about access.** YouTube: unverified apps may post publicly since 2 Nov 2026. Pinterest: with Trial access a pin is seen **only by its creator**, yet we could report it as public. X: price list below | Setup text (`docs/dev/self-hosting.md`) says nothing about Pinterest Trial. "Live for everyone" would be wrong | 2.5, 2.8, 2.6 | small |
| 8 | **Tags and search words by network.** Cap Instagram at 5 tags (card says 30), TikTok 3 to 5, and put the topic's plain search words in the first line and on screen | Instagram's app limit is 5 since 18 Dec 2025 [N for the primary page]; TikTok app 5, and 3 to 5 tags go with +11 to +18% reach in 9.5M posts | 3.5 | small |
| 9 | **Learn from what the first seconds do.** Read `reels_skip_rate`, `ig_reels_avg_watch_time`, `saved`, `reach` (Instagram); fill `Numbers.watched_share`; judge openings by skip rate and not by views | We ask for `views,shares` only. Views changed meaning: YouTube counts a view from the first frame (Aug 2026) and co-views (16 Nov 2026) | 2.1, 2.5 | small to medium |
| 10 | **Threads as a place** (words, threads, polls, 10,000-character attachment first; video later with 6) | Free, works for your own account as a "tester" without app review, has a native AI flag, replies go with +42% engagement (Buffer) | 2.3 | medium |
| 11 | Lengths by network: 45 to 60 s for Reels; for TikTok, Facebook and LinkedIn also a 2 to 3 minute cut | 23.6M videos, Jan to Jun 2026, brand accounts, correlation | 3.2 | small (plan), large (longer videos) |
| 12 | Polls: X, Mastodon, Threads, Telegram, LinkedIn, Instagram caption poll | Cheap, no picture needed. Views high on LinkedIn, engagement not | 2, 4 | medium |
| 13 | First comment as a step of its own (never sent twice: look for our own comment first) | For links on LinkedIn; evidence is mixed | 1.3 BrightBean, 3.8 | small |
| 14 | A sameness check over the channel's last N videos (openings, structure, look) | YouTube refuses monetization to interchangeable, template-like videos and names AI-made ones; LinkedIn, Instagram and TikTok limit unoriginal posts | 3.9 | medium |
| 15 | Trial Reels (`trial_params`) for trying openings with non-followers | Fits our experiments; official API parameter. Accounts that may use it: page did not say | 2.1 | small |
| 16 | Content Credentials (C2PA) on finished files with `c2pa-python` (Apache-2.0) | Not required of us by any network's API. TikTok, Meta and LinkedIn read it. Needs a certificate, and could put a label on harmless posts | 2.13 | medium, later |
| 17 | X as a place, off by default, with a price shown before each yes | $0.015 a post, **$0.20 with a link**; `Idempotency-Key`, `made_with_ai`, 20 photos | 2.6 | medium |

---

## 1. Open projects alive now

GitHub API, read 26 Dec 2026. All facts in the table [C].

| Project | Stars | Last push | Licence | What it is | May we copy? |
| --- | --- | --- | --- | --- | --- |
| gitroomhq/postiz-app | 44,523 | 2026-12-26 | AGPL-3.0 | scheduler, about 30 networks, agent, MCP | no, learn only |
| ZJU-REAL/Easel | 5,624 | 2026-12-21 | Apache-2.0 | agent: trends, make, publish, learn (mostly Chinese networks) | yes, with notice |
| inovector/mixpost | 4,077 | 2026-12-18 | AGPL-3.0 | scheduler, Laravel | learn only |
| leaperone/MultiPost-Extension | 4,019 | 2026-12-13 | Apache-2.0 | browser extension that posts by acting on the page | not our way: no official API |
| langchain-ai/social-media-agent | 3,097 | 2026-12-15 | MIT | agent with a person's yes | yes, but **archived** (read-only) |
| brightbeanxyz/brightbean-studio | 2,758 | 2026-12-17 | AGPL-3.0 | scheduler, inbox, approval; **Python/Django** | learn only |
| trypostit/trypost | 1,749 | 2026-12-26 | AGPL-3.0 | scheduler for agents, MCP | learn only |
| Socioboard-developers/Socioboard-5.0 | 1,536 | 2026-12-24 | file says GPL-3.0 | old scheduler, still pushed to | learn only |
| SamurAIGPT/postiz-cheap | 1,485 | 2026-12-14 | MIT | small scheduler, 8 networks | yes |
| getopenpost/openpost | 1,283 | 2026-12-26 | AGPL-3.0 | compared with us on 25 Dec 2026 already | learn only |
| opencoredev/social-sdk | 894 | 2026-12-25 | MIT | **typed library, 9 networks, honest outcomes**; new since Sep 2026 | yes |
| coollabsio/shoutrrr | 585 | 2026-12-18 | Apache-2.0 | scheduler, 6 networks; new since Jun 2026 | yes, with notice |
| soyenriquerocha/open-carrusel | 550 | 2026-12-10 | MIT | carousels from HTML | yes |
| cogsend/cogsend | 320 | 2026-12-24 | MIT | scheduler on Cloudflare | yes |
| contentauth/c2pa-python | 114 | 2026-12-22 | Apache-2.0 | content credentials | yes |
| postory-io/postory | 103 | 2026-12-24 | AGPL-3.0 | scheduler with AI carousels; days old | learn only |
| appeeky/open-slideshow | 98 | 2026-12-22 | MIT | **slides without a browser**, checks, results | yes |
| socialreins/socialreins | 53 | 2026-12-25 | AGPL-3.0 | inbox for 8 networks | learn only |

Also seen: blotato/contentskills (1,185, MIT) and Upload-Post/upload-post-mcp (25, MIT) are clients of paid services; ScrapeCreators, Apify and TikTok downloaders scrape, which is not an official way. No strong **Python library** that posts to many networks by official APIs was found (search returned none over 10 stars pushed since Nov 2026). `MarshalX/atproto` (664, MIT, 2026-12-25) is the Bluesky SDK for Python.

### 1.1 Postiz (AGPL: learn only)
Folder `libraries/nestjs-libraries/src/integrations/social/`.
- `social.integrations.interface.ts`: three answers while a network works: `pending`, `ready`, `completed`. The rule in its comment: once the last call has gone through, the check must never say `ready` again, or a retry makes a second post. The same idea as our notes. `refreshCron`, `refreshRepeat`: when a token may be renewed in the middle of a post. [C]
- `facebook.provider.ts` (`markAsAiGenerated`, `markVideoAsAiGenerated`, `checkAiVideoStatus`): the feed call has no AI field; the label is an **edit of the finished Page post**. An edit of the *video's* id is accepted and does nothing; the edit is refused until processing has ended; it waits up to 7 minutes and never fails the post for a missing label. Stories take the field in the publish call. [C, as their experience; the parameter itself is on Meta's page]
- `instagram.provider.ts`: `is_ai_generated` and `collaborators` go on the carousel, not on its children; after a refused `media_publish` it asks the container whether it was published anyway (error 2207032 too). [C]
- `tiktok.provider.ts`: `DIRECT_POST` or `UPLOAD`; with UPLOAD only the title of photo posts travels, a video arrives without caption. Checks that photos are at most 1080 px on the short side, because TikTok refuses the whole post without naming the picture. Another file, `tiktok.business.provider.ts`, uses TikTok's business API. [C]
- `youtube.provider.ts`: chunks of multiples of 256 KB, asks for the exact byte to go on from; sets a Short's cover only after processing. [C]
- `linkedin.provider.ts`: turns pictures into a PDF (`image-to-pdf`) and posts it as a document; status of a person's documents cannot be asked, only an organization's, so it waits instead. [C]
- `x.provider.ts`: 1 MB chunks, `made_with_ai`, `paid_partnership`, articles. [C]

### 1.2 TryPost (AGPL: learn only)
- `app/Enums/PostPlatform/ContentType.php`: **one table of rules for each kind of post** (feed, reel, story, poll, ghost post, photo carousel, PDF): most files, seconds, bytes, shapes, alt text, own cover. Limits carry the date they were checked. We have a card for each place, but not for each kind; carousels will need that. [C]
- `app/Services/Social/Meta/PublishingQuota.php`: asks `content_publishing_limit` / `threads_publishing_limit` for what is left. We do this for Instagram. [C]
- `app/Exceptions/Social/ErrorCategory.php`: 13 classes of error, with "can go on", "owner must act". [C]
- `InstagramPublisher.php`: a comment whose answer was lost is "unconfirmed", not failed. `Concerns/ChargesXWrites.php`: counts the money of X posts. [C]

### 1.3 BrightBean Studio (AGPL, Python: learn only)
- `apps/publisher/engine.py`: retries after 1, 5, 30 minutes, or when the provider says; `confirm_pending_publishes` settles what is under way and **never publishes again**; gives up after 6 hours. First comment: its own task, 2 minutes after the post, 3 tries; before each new try it looks for its own comment (`find_own_comment`, only Instagram and Facebook) and stops if it cannot look. Its comment tells of a real account that got four comments, because Instagram answered 400 **and made the comment**. [C]
- `providers/tiktok.py`: PKCE at TikTok is a **hex** SHA-256, not base64; single chunk only, 64,000,000 bytes. `providers/youtube.py`: two quota buckets kept apart. `providers/instagram_publish.py`: optional fields in one place. [C]
- `apps/inbox/webhooks.py`: Meta's webhook check (`hub.verify_token`, HMAC in `X-Hub-Signature-256`), YouTube's push; one entry for each comment id. A webhook needs a public address, which our owner's computer does not have: **asking every few minutes stays right for us**. [C for the code, the conclusion is mine]

### 1.4 shoutrrr (Apache-2.0: may be copied with notice)
- `app/Services/Publishing/TokenManager.php`: one renewal at a time by a lock of 120 s, request limited to 30 s so that it cannot outlive the lock; **the new refresh token is saved before anything else**; a refusal and a broken line are different things; within 10 minutes Bluesky is not renewed twice. We keep TikTok's new refresh token only in memory: after a restart it can be lost. [C]
- `app/Jobs/PublishPostTarget.php`: 5 tries, 40 questions while processing (counted apart from tries), a 401 renews the token once, a thread goes on from the parts that are there. [C]
- `app/Services/Posts/PublishPrecheck.php`: all limits checked before; `BackoffSchedule.php`: 60 s doubled to 1 h, plus up to 10% chance. [C]

### 1.5 social-sdk (MIT: may be copied with notice)
- `packages/social-sdk/src/core/idempotency.ts`, `server/recovery.ts`, `server/reconciler.ts`: outcome of each network by itself (complete, processing, scheduled, unknown, failed); a send is repeated only when the saved outcome proves that nothing is live; the state moves to `unknown` before the call. Closest to our design. [C]
- `core/media-validation.ts`: a network that accepts only an address gets a **staged copy** of a local file, otherwise a clear refusal. The pattern for change 6. [C]
- `platforms/tiktok.ts`, `tiktok-upload.ts`: direct and inbox, both toggles always sent, one inbox draft can become several posts. [C]
- `server/webhooks.ts`, `server/oauth.ts`, `server/encrypted-credentials.ts` for sign-in and kept keys. [C]

### 1.6 Easel (Apache-2.0)
- `skills/builtin/skill-content-postmortem/scripts/aggregate.py`: compares the best fifth with the rest by opening, topic, structure, length and hour **in code, not in the model**. Ours is statistically stricter. [C]
- `skill-carousel-planner/references/format-specs.md`: 1080x1350, title at least 56 pt, body 32 to 44, 60 px margin, contrast 4.5:1. [C]
- `docs/channel-platforms.md`: logs in through a browser with a changed browser name. That goes around official access; not for us. It does record a useful fault: networks that answer "ok" and show nothing. We already look afterwards. [C]

### 1.7 LangChain social-media-agent (MIT, archived)
`src/agents/generate-post/` (report from the link, post, condense, person's yes), `src/agents/reflection/` (learns rules from what the owner changed), `src/agents/generate-thread/`. The idea worth taking: **keep what the owner edits in a draft as a rule for the next one**. [C]

### 1.8 SocialReins (AGPL: learn only)
`lib/inbox.ts`, `lib/comments.ts`: one list for comments, mentions and messages of 8 networks; hide, delete, like, hold; what can be done with each is part of the entry; the reply window of Meta messages is shown. [C]

---

## 2. The networks, one by one

### 2.1 Instagram
Sources: [media reference](https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media), [publishing](https://developers.facebook.com/docs/instagram-platform/content-publishing), [upload from a file](https://developers.facebook.com/documentation/instagram-platform/content-publishing/resumable-uploads), [changes](https://developers.facebook.com/docs/instagram-platform/changelog), [overview](https://developers.facebook.com/docs/instagram-platform/overview), [numbers](https://developers.facebook.com/docs/instagram-platform/reference/instagram-media/insights). Read 26 Dec 2026. All [C] unless marked.
- **Reels**: MP4 or MOV, moov in front, no edit lists; H.264 or HEVC, closed GOP, 4:2:0, 23 to 60 fps, at most 25 Mbps and 1920 wide; AAC up to 48 kHz, 128 kbps; 3 s to 15 min; **300 MB**; 9:16. Cover: `cover_url` (public, JPEG, 8 MB) or `thumb_offset` in ms, default 0.
- **Stories**: 3 to 60 s, 100 MB, or JPEG 8 MB. No stickers for links, polls or places.
- **Carousel**: up to 20 pictures and videos, cut to the shape of the first, counts as one post. **Pictures only by public address**, JPEG only, 8 MB, 4:5 to 1.91:1, 320 to 1440 wide. Only videos can be uploaded from a file.
- **Text**: 2,200 characters, 30 tags, 20 mentions in the API page. The app limits tags to **5 since 18 Dec 2025** [N: many sites quote the network's post, the original was not found]. Whether the API refuses more than 5: page did not say.
- **Alt text**: `alt_text` 1,000 characters, pictures only, not Reels or Stories.
- **New**: `is_ai_generated` (22 Jun 2026; on the carousel, not its children), audio search and use in Reels (1 Jun 2026, Facebook Login), poll in the caption `poll_attachment` (2 to 4 answers of 25 characters, 3 days or open), `trial_params`, up to 3 `collaborators`. Since 30 Jul 2026 `media_url` is left out for videos with licensed sound.
- **Limits**: the same page says 100 and 50 posts a day. Ask `content_publishing_limit`. 400 containers a day; a container lives 24 h; ask once a minute, at most 5 minutes.
- **Access**: business or creator account. An app that serves only accounts you own or manage needs **no app review** (Standard Access). Token 60 days, renewable.
- **Scheduling**: no field for it found; the scheduler must run itself.
- **Numbers**: `reels_skip_rate` (left in the first 3 s), `ig_reels_avg_watch_time`, `views`, `reach`, `saved`, `shares`; up to 48 h late.

### 2.2 Facebook Pages
Sources: [Reels](https://developers.facebook.com/docs/video-api/guides/reels-publishing), [videos](https://developers.facebook.com/docs/graph-api/reference/page/videos/), [feed](https://developers.facebook.com/docs/graph-api/reference/page/feed/), [Page post](https://developers.facebook.com/docs/graph-api/reference/page-post/), [stories](https://developers.facebook.com/docs/page-stories-api). [C]
- **Reels call**: 9:16, 3 to 90 s, at least 540x960, 24 to 60 fps, closed GOP of 2 to 5 s, AAC 48 kHz; 30 a day; `is_ai_generated`; scheduling 10 min to 29 days. Largest file: page did not say.
- **Page videos** (what we use): `thumb`, scheduling 10 min to 6 months. **No AI field.** Size and length: page did not say.
- **Feed**: `link`, `message`; scheduling 10 min to 75 days. No AI field. Several pictures: Postiz uploads unpublished photos and names them in `attached_media`; the feed page I read does not list that field.
- **Page post, updating**: the parameter `is_ai_generated` exists, without further words.
- **Stories**: video up to 60 s with `is_ai_generated`; photo up to 10 MB.
- Graph API v27.0 is of 4 Nov 2026; that is what we use.
- Rights: `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`. Whether an app without review may post *visibly* on your own Page: page did not say.

### 2.3 Threads (we do not have it)
Sources: [posts](https://developers.facebook.com/docs/threads/posts), [reference](https://developers.facebook.com/documentation/threads/reference/publishing.md), [overview](https://developers.facebook.com/documentation/threads/overview.md), [start](https://developers.facebook.com/documentation/threads/get-started.md), [polls](https://developers.facebook.com/documentation/threads/create-posts/polls.md), [long text](https://developers.facebook.com/documentation/threads/create-posts/text-attachments.md), [webhooks](https://developers.facebook.com/documentation/threads/webhooks.md), [changes](https://developers.facebook.com/docs/threads/changelog). [C]
- Text 500 characters (emoji by bytes); a text attachment of 10,000; one topic of 1 to 50 characters; at most 5 links; polls 2 to 4 answers of 25 characters; carousel 2 to 20; picture 8 MB JPEG or PNG; video up to 5 min, 1 GB, 23 to 60 fps; `alt_text` 1,000 for pictures **and** videos.
- `is_made_with_ai` for text, picture, video and carousel.
- **Pictures and videos only by public address.** Words need none.
- 250 posts, 1,000 replies, 100 deletions a day.
- Your own account as a "Threads tester" needs no app review. From 22 Mar 2027 only public profiles of adults may use the API.

### 2.4 TikTok
Sources, archived copies: [direct post](https://developers.tiktok.com/docs/en/content-posting-api-reference-direct-post) (21 Dec 2026), [photos](https://developers.tiktok.com/docs/en/content-posting-api-reference-photo-post) (21 Dec), [media](https://developers.tiktok.com/docs/en/content-posting-api-media-requirements) (23 Dec), [transfer](https://developers.tiktok.com/docs/en/content-posting-api-media-transfer-guide) (4 Dec), [sharing rules](https://developers.tiktok.com/docs/en/content-sharing-guidelines) (14 Dec), [upload to inbox](https://developers.tiktok.com/docs/en/content-posting-api-reference-upload-video) (29 Nov), [status](https://developers.tiktok.com/docs/en/content-posting-api-reference-get-video-status) (27 Nov), [changes](https://developers.tiktok.com/docs/en/changelog) (27 Nov). All [C*].
- **Video**: MP4 (best), WebM, MOV; H.264 (best), H.265, VP8, VP9; 23 to 60 fps; 360 to 4096 px each side; up to 10 min, but each account has its own limit (all have 3); 4 GB. Parts 5 to 64 MB, the last up to 128 MB, in order, at most 1,000; the address lives 1 hour.
- **Caption** 2,200 UTF-16 units. **Cover**: `video_cover_timestamp_ms`, else the first frame. No own picture as cover.
- `is_aigc` labels it. `brand_content_toggle` and `brand_organic_toggle`: **required** in the table, although the page's own example leaves them out.
- **Photos**: up to 35, WebP or JPEG, at most 1080p, 20 MB each; title 90, description 4,000; **only from a verified domain**; `is_aigc` on the request itself.
- **Not audited**: up to 5 users a day, accounts must be private, posts only for yourself. After the audit: about 15 posts a day for each account, shared by all apps, varies.
- **Audit**: the app must be for a wide audience. Named as not acceptable: a tool to upload to accounts that you or your team manage; an app that copies content from other networks.
- **Screen rules**: show the account's name, no preset for who can see it, comments, duet and stitch off until chosen, a switch for commercial content, consent to the music terms, a preview; no logo or watermark of the app; the owner may edit all text.
- **Inbox**: only the file is sent; the owner ends it in the app. At most 5 not finished in 24 h.
- `post_id` comes only after moderation, usually within a minute, sometimes hours.
- Changes in the posting API in the last months: the list shows none after 2023; the page's list calls itself incomplete.

### 2.5 YouTube
Sources: [changes](https://developers.google.com/youtube/v3/revision_history) (to 21 Dec 2026), [quota](https://developers.google.com/youtube/v3/determine_quota_cost) (3 Dec), [insert](https://developers.google.com/youtube/v3/docs/videos/insert), [video](https://developers.google.com/youtube/v3/docs/videos), [thumbnail](https://developers.google.com/youtube/v3/docs/thumbnails/set), [posts](https://developers.google.com/youtube/v3/docs/posts), [Shorts](https://support.google.com/youtube/answer/15424877), [encoding](https://support.google.com/youtube/answer/1722171), [AI](https://support.google.com/youtube/answer/14328491), [monetization](https://support.google.com/youtube/answer/1311392). All [C].
- **2 Nov 2026: uploads of unverified apps are no longer forced to private.** The rule of 2020 is gone. Without `privacyStatus` a video is now **public** (we always send it).
- **3 Nov 2026**: own covers for Shorts, after processing has ended; new field `shortsAspectRatio`. **14 Sep**: covers up to 50 MB (was 2). Setting one costs 50 units.
- **Quota**: uploads have a bucket of their own, 100 a day, 1 each; search 100 a day; the rest 10,000 units.
- **Shorts**: square or upright, up to 3 minutes. A Short over 1 minute with **any** active copyright claim is blocked everywhere.
- **Views**: from the first frame since 27 Aug 2026; people watching together on a TV count since 16 Nov. Engaged views did not change.
- **Community posts**: `posts` (text up to 10,000, 1 to 10 pictures) for chosen partners only, wider in 2027.
- `publishAt` needs `private`. `containsSyntheticMedia` for realistic changed or made content; music by AI as the main thing must be told too. Unrealistic or small changes need not.
- `hasPaidProductPlacement` no longer means "no" when it is left out.
- Encoding 1080p: H.264 High, closed GOP of half the frame rate, 8 Mbps (30 fps) or 12 (60), AAC 48 kHz, BT.709.

### 2.6 X (we do not have it)
Sources: [prices](https://docs.x.com/x-api/getting-started/pricing), [create post](https://docs.x.com/x-api/posts/create-post), [changes](https://docs.x.com/changelog), [media](https://docs.x.com/x-api/media/quickstart/best-practices). [C]
- No tiers for new users: pay as you go. **Post $0.015, with a link $0.200**, summoned reply $0.010, delete $0.010, reading a post $0.005, reading your own $0.001. No free allowance was seen, except credits after a first purchase.
- 280 characters without Premium. Up to **20 photos** (5 MB each), 1 GIF, or 1 video (0.5 s to 20 min; Premium more). The pages disagree on size without Premium: 512 MB or 8 GB; and on Premium length: 125 min or 6 h.
- Poll: 2 to 4 answers of 25 characters, 5 min to 7 days. `made_with_ai`, `paid_partnership`, subtitles as SRT.
- `Idempotency-Key`: the same key within 24 h gives the same answer; "best effort", and only when it is on for the app. So still look afterwards.
- Since 23 Feb 2026 a program may answer only people who mentioned or quoted the account. Quoting by API needs Enterprise.

### 2.7 LinkedIn
Sources: [posts](https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/posts-api) (13 May 2026), [videos](https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/videos-api) (2 Mar), [pictures](https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/multiimage-post-api) (30 Apr), [documents](https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/documents-api) (24 Jun), [polls](https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/poll-post-api) (30 Apr), [changes](https://learn.microsoft.com/en-us/linkedin/marketing/integrations/recent-changes). [C]
- Video MP4, 3 s to 30 min, 75 KB to 500 MB, captions and cover by API.
- **2 to 20 pictures** (alt text up to 4,086). A true "carousel" is for ads only; people make them as a **document**: PDF, PPT(X), DOC(X), up to 100 MB and 300 pages.
- Poll: question 140, 2 to 4 answers of 30, 1 to 14 days.
- Links: the API fetches no preview; title, picture and description must be sent.
- `w_member_social` posts and comments as yourself; reading your own posts needs `r_member_social`, given to approved users only.
- Version 202611 is the newest and is ours. A version ends after about a year (202601 on 15 Jan 2027).
- AI field: none found in the posts page. Daily limit on the older self-serve page: 150 requests a member.

### 2.8 Pinterest
Sources: [API description 5.32.0](https://github.com/pinterest/api-description), [access](https://developers.pinterest.com/docs/getting-started/access-tiers/), [specs](https://help.pinterest.com/en/article/review-pin-specs). [C]
- **Trial access: boards and pins are visible only to their creator.** Standard needs a video that shows the sign-in.
- Title 100, description 800, alt text 500, link 2,048. Video 4 s to 5 min.
- **2 to 5 pictures** in one pin, as base64, so no address is needed.
- `ai_disclosures`: `AI_MODIFIED`, `SYNTHETIC_PERFORMER` (an invented person). We send the first only.
- Since 14 Sep 2026 new apps get 403 for pins and boards of people who are not businesses and have not agreed.

### 2.9 Bluesky
Source: lexicons in [bluesky-social/atproto](https://github.com/bluesky-social/atproto) `packages/api/lexicons/app/bsky/`. [C]
- 300 graphemes, 3,000 bytes, 8 tags beside the text. Pictures: 4, 2 MB each (was 1). **New: `embed/gallery`**, up to 20, of which programs should offer 10 for now; shape is required. Video MP4, 300 MB, captions WebVTT up to 20,000 bytes, alt text.
- Account label `bot` exists. **No label for AI.** Link card: title, description, picture up to 1 MB.

### 2.10 Mastodon
Sources: [statuses](https://docs.joinmastodon.org/methods/statuses/), [posting](https://docs.joinmastodon.org/user/posting/), changelog. [C]
- 5.0.4 is of 18 Dec 2026. 500 characters by default, a link counts 23; each server has its own limits. `scheduled_at`, `poll`, quotes since 4.5, `Idempotency-Key`. No field for AI found.

### 2.11 Telegram
Sources: [Bot API](https://core.telegram.org/bots/api), [changes](https://core.telegram.org/bots/api-changelog) (10.5 of 22 Nov 2026). [C]
- Text 4,096, caption 1,024, video 50 MB, photo 10 MB (2 GB with an own Bot API server). Album `sendMediaGroup` 2 to 10. Poll question 300, answers 100.
- **New since 11 Jun 2026: `sendRichMessage`** with headings, lists, tables, pictures and collages: long articles in a channel become possible. Longest: not looked up.
- Stories only for a connected business account: video 720x1280, H.265, 30 MB.

### 2.12 Snapchat
Source: [Public Profile API](https://developers.snap.com/api/marketing-api/Public-Profile-API/GetStarted), [posting](https://developers.snap.com/api/marketing-api/Public-Profile-API/ProfileAssetManagement). [C]
- **Allowlist only**, through a contact at Snap. Story 5 to 300 s MP4, link sticker, one caption of 250; Spotlight with scheduling up to 30 days. Not worth building for one owner.

### 2.13 AI labels and content credentials
| Network | How to tell it | When it must be told |
| --- | --- | --- |
| Instagram | `is_ai_generated` | realistic picture, video or **sound** made or materially changed by AI [C, [Meta](https://transparency.meta.com/enforcement/taking-action/transparency-for-ai-generated-media/), 2 Dec 2026] |
| Facebook | Reels and stories: same field; others: edit the Page post | same |
| Threads | `is_made_with_ai` | the same policy page is about Instagram and Facebook; for Threads not checked |
| TikTok | `is_aigc` | realistic scenes or people [C*] |
| YouTube | `status.containsSyntheticMedia` | realistic: a real person, event or place changed, a scene that did not happen, music as the main thing [C] |
| X | `made_with_ai` | a general duty was not found [N] |
| Pinterest | `ai_disclosures` | page did not say |
| LinkedIn, Bluesky, Mastodon, Telegram | none found | our sentence in the text stays |

- **Meta, 2 Dec 2026**: without the disclosure no recommendation; adding it lifts the limit; Meta says a label costs no reach [N for the last]. Accounts that regularly show an AI-made person need the label on the *account*. That is set by hand; our setup text should say so.
- Networks do **not** ask for a label on cartoons, plain graphics or small corrections. We label by `made_with_ai` for the whole video. Labelling more is safe with the rules; whether it costs viewers is open (TikTok lets people turn AI content down [N]).
- **C2PA**: Meta reads C2PA and IPTC marks [C]. TikTok and LinkedIn read C2PA [N]. No posting API asks for it. Our `-map_metadata -1` removes marks from what an artist service delivered; the label by API then carries all the weight, so it must be right.
- **EU**: the duties of Article 50 apply since 2 Aug 2026; the code of practice is final (10 Jun 2026), voluntary, and offers icons ([Commission](https://digital-strategy.ec.europa.eu/en/policies/code-practice-ai-generated-content)) [C]. Machine-readable marks for older systems since 2 Dec 2026 [N]. How far it reaches a private channel is a question for a lawyer.

### 2.14 Does our file fit without being made again?
Ours: H.264 High, CRF 19, at most 16 Mbps, 4:2:0, GOP of 2 s, moov in front, AAC 256 kbps, -14 LUFS (`studio/edit/master.py`, `sound.py`).
- Fits the limits of all networks above. [C] Differences: Meta names 128 kbps for sound, YouTube recommends a GOP of half the frame rate; neither says that more is refused. X shows 1080p only to Premium accounts.
- **No network promises not to encode again**, and I found no official text that any setting prevents it. The aim is only not to be refused.

---

## 3. What works, from data

Nearly all of it is correlation, on accounts of businesses that use the tool. "Solid" here means large sample, primary page read, and another study agrees.

**3.1 First seconds.** *Medium.* Instagram measures who leaves within 3 s (`reels_skip_rate`) [C]. No public study with a control was found. One count: videos with text on the screen at the start had a median of 25,492 views against 1,828 (5,354 videos, Apr 2026) [N, weak: says nothing of cause].

**3.2 Length.** *Solid as a pattern, not as a cause.* Socialinsider, 23.6M videos, Jan to Jun 2026 ([report](https://www.socialinsider.io/social-media-benchmarks/social-media-video-statistics), [summary of 18 Dec](https://www.socialinsider.io/blog/social-media-statistics-2026/)) [C]: Reels best at 45 to 60 s, good again at 2 to 3 min, falling hard after 3. TikTok: engagement best under 30 s (6.0%), views best at 2 to 3 min (12,000 on average). Facebook and LinkedIn best at 2 to 3 min. YouTube Shorts: no large study found.

**3.3 Captions, sound, cover.** *Weak.* No controlled study of burned-in captions from 2026 found; the "80% watch longer" numbers are old and from advertisers. Keep them for people who watch without sound, not for a promised gain. Covers: no data found, only that the default is the first frame.

**3.4 Kind of post.**
- *Solid*: **LinkedIn documents** lead engagement: 21.77% against 7.35% for video and 3.18% for text ([Buffer](https://buffer.com/resources/state-of-social-media-engagement-2026/), 52M posts, 2024 to 2025); 7.00% (Socialinsider 2026), while video views fell 36% [C]. The two rates are not counted alike.
- *Solid*: **Instagram carousels** lead engagement in Buffer, Socialinsider and Metricool. *Contested*: reach. Socialinsider (72.6M, to Aug 2026) has carousels ahead, 4.50 against 4.10%; Buffer (older) has Reels 36% ahead. Below 5,000 followers Reels lead engagement, and that is where our owner starts [C].
- **TikTok**: video far ahead of photos, about 29,120 views against 4,650 (Metricool, 2 Dec 2026) [N].
- **Facebook**: Reels get 4 to 6 times the views; plain text has the best engagement [C, Socialinsider].
- **Threads**: video 5.55%, picture 4.55%, text 2.79%, link 2.34%. **X**: text 3.56% leads; accounts without Premium had a median of 0% lately [C, Buffer].

**3.5 Tags and words.** *Medium.* TikTok, 9.5M posts, Oct 2025 to Sep 2026, each account against itself: 1 tag +2% (could be 0), 3 tags +11%, 5 tags +18% ([Buffer, 1 Dec 2026](https://buffer.com/resources/tiktok-hashtags-data/)) [C]. Instagram: tags go with *less* or no gain (Metricool, 24.4M; Fanpage Karma 1.6M) [N]. Words in captions for search: networks advise it, **no large study found**.

**3.6 When and how often.**
- Times: Instagram Thu 9:00, Wed 12:00, Wed 18:00, evenings 18 to 23 ([Buffer](https://buffer.com/resources/when-is-the-best-time-to-post-on-instagram/), 9.6M posts of 2024 to 2025) [C]. *Weak for one account*: our own turns by time of day are better.
- How often: Instagram 3 to 5 a week +12% reach a post against 1 to 2 ([Buffer](https://buffer.com/resources/how-often-to-post-on-instagram/), 2.1M, Aug 2025); TikTok 2 to 5 +17%, 6 to 10 +29% ([Buffer](https://buffer.com/resources/how-often-should-you-post-on-tiktok/), 11.4M, Oct 2025) [C]. **Against it**: brands posted 40% more on TikTok and views a post fell 23% (Socialinsider, 40.7M) [C]; 37% more, 48% fewer (Metricool, 317M, Dec 2026) [N]. A crowded year explains both. Sensible: 3 to 5 good ones a week.

**3.7 Answering comments.** *Medium.* Posts whose comments were answered: Threads +42%, LinkedIn +30%, Instagram +21%, Facebook +9%, X +8% (not significant), Bluesky +5% ([Buffer](https://buffer.com/resources/replying-to-comments-boosts-engagement/), 12 Nov 2025, nearly 2M posts, each account against itself). Good posts also get more answers [C]. We have it already. Shares grow while comments fall (TikTok +45%, -24%) [C].

**3.8 Links.** *Contested.* LinkedIn: the loss with a link in the post is given as 11 to 36% by different tools; one careful comparison finds the first comment no better [N]. LinkedIn denies a rule [N].

**3.9 What gets held back.**
- Instagram, 30 Apr 2026: accounts that mostly repost lose recommendations, now for pictures and carousels too; frames, subtitles and credits do not make it original [N, press].
- Facebook, 13 Mar 2026: the same in kind [N]. For our videos with *found* footage: the new work (voice, facts, order) must be plain to see.
- YouTube: channels whose videos feel interchangeable cannot earn; AI-made content from generic templates and picture slideshows with little story are named [C].
- TikTok: repeated or watermarked clips of others stay out of For You [N]. Apps may not add their own logo [C*].
- LinkedIn, May 2026: generic AI posts go mostly to direct contacts [N].
- X: unasked program replies are refused by the API [C].
- AI alone is not a reason on any of them, as far as was found; hiding it is.

---

## 4. Kinds of posts we cannot make

| Kind | Pays off? | Where the API allows it | Needs a public address | Size |
| --- | --- | --- | --- | --- |
| Slides / carousel | best evidence of all | LinkedIn (PDF), Facebook, X 20, Pinterest 2 to 5, Bluesky 4 or 10, Mastodon (4 is usual), Telegram 2 to 10; Instagram 20, Threads 20, TikTok 35 | last three | large |
| Fact or quote card | one slide of the above; pictures beat text on Threads and Facebook, and reels on Instagram, by engagement | same | same | small after slides |
| Poll | LinkedIn: most views for large pages, little engagement | X, Mastodon, Threads, Telegram, LinkedIn, Instagram caption | no | medium |
| Story | no strong data found | Instagram, Facebook (video from a file); no stickers | pictures on Instagram | medium |
| Link post | weak everywhere | LinkedIn, Facebook, Bluesky, Threads; X at $0.20 | no | small |
| Newsletter | not studied; outside the networks | Telegram rich message is nearest; own-page feed exists | no | medium |
| YouTube post | cannot be built yet | partners only until 2027 | | wait |
| Video answer to a comment | no data found | the TikTok and Instagram pages read have no field for it | | not possible properly |

**How open tools draw slides**
- *HTML in a browser*: open-carrusel (MIT), `src/lib/chat-system-prompt.ts` and `src/app/api/carousels/[id]/export/route.ts`, with `puppeteer` and `sharp`. The model writes HTML for exactly 1080x1350; titles 64 to 96 px and at most 8 words, body 24 to 28, margin 60 to 80.
- *Without a browser*: open-slideshow (MIT), `src/render.ts` with `satori`, `@resvg/resvg-js`, `sharp`: JPEG quality 90; sizes in `src/schema.ts` 1080x1350, 1080x1080, 1080x1920. Less memory, same picture on macOS and Linux.
- **`src/lint.ts` is the part to take**: a cover first, 3 to 12 slides (5 to 8 best), at most 35 to 45 words each, hook under 10 words, text that does not fit is an *error*, repeated hooks, worn phrases, limits of each network. Its numbers are the author's opinion, not data. `src/results.ts` compares results by hook and template and asks for a new yes for each deck.
- For us: `studio/lettering.py`, `figures.py` and `browser.py` exist already, and every sentence is a checked claim with a source. **One slide for each claim, last slide the sources** is something none of these tools has. 1080x1350 fits Instagram, Facebook, LinkedIn, Threads and TikTok; Pinterest is set to 2:3 in TryPost (not read at Pinterest).

---

## 5. Not verified
- TikTok live pages (archive only); its support page on AI content and For You standards could not be read at all.
- Instagram's own words on 5 tags, on unoriginal content (30 Apr), and Facebook's of 13 Mar.
- Whether an unreviewed Meta app may post visibly on your own Page.
- Whether a "Made with AI." sentence satisfies Meta. The page speaks of its disclosure tool; it does not name captions.
- Whether TikTok refuses a post without the two brand fields; the table and the example disagree.
- Prices of X change; the live rate is in its console.
- Studies behind forms (full Metricool 2027 report, press figures only).
- Nothing was tried with a real account.
