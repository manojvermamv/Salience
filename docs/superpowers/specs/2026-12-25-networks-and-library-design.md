# More networks to post to, and a library to browse

Asked for by the owner after trying OpenPost: "the same pluggable idea for each supporting platform", and "OpenPost style browse exposed for Salience, Salience for rights". Nothing here is copied from OpenPost (AGPL-3.0); its behaviour and its documents were read to learn what each network needs.

## What OpenPost shows

- Each network is one file behind a small contract, and what a network can do is told as data: limits, kinds of media, settings.
- A send is noted before it is made, so one that was cut off is looked up instead of repeated.
- Limits are kept apart from code and say where they come from.

Salience has all three already (`posting/contracts.py`, [add a place](../../dev/posting-places.md)), with a stricter rule against posting twice and one suite that every place must pass. So the contract stays as it is. What was missing is networks.

## Networks

| Network | How the owner connects it | Built |
| --- | --- | --- |
| Own page, YouTube, Mastodon | | already there |
| Bluesky | handle and app password | yes |
| PeerTube | server, name and password of an account | yes |
| Pixelfed | server and token, like Mastodon | yes |
| Telegram | a bot's token and a channel | yes |
| Discord | the address of a channel's webhook | yes |
| Instagram, Facebook Page | an app of the owner at Meta | yes |
| TikTok | an app of the owner at TikTok; only for oneself until TikTok has checked the app | yes |
| LinkedIn | an app of the owner at LinkedIn | yes |
| Pinterest | an app of the owner at Pinterest | yes |
| Threads | takes a video only from a public address, which this computer does not have | no |
| X | charges for each post, and posting has no budget | no |
| Snapchat, Google Business | only for approved partners or businesses | no |
| Lemmy, PieFed, dev-null.sh | take links or pictures, not videos | no |

Each is one module in `posting/places/`, a line in `BUILT_IN`, a stand-in service and the shared suite. A network without its keys says `needs_setup` in a sentence and stops nothing else. Nothing is ever sent in a test. All of them are proven against stand-ins only, until the owner connects an account.

Approaches: (1) more places on the contract that is there, chosen; (2) hand posts over to a running OpenPost, which would make its 646 MB, its database and its accounts part of Salience and lose the rule against posting twice; (3) a protocol for places in programs of their own, as OpenPost has, which nobody needs yet.

## Library

One view of everything that videos are made of and what came out: clips, pictures, graphics, music, finished videos. Speech is left out: it belongs to its line.

- **Browse** like in OpenPost: a grid of tiles with a still, a search field, kinds to choose from, newest first, more on demand. A tile opens to play the item, says which videos use it, and links to them.
- **Rights** like in Salience: every item found elsewhere shows its author, its licence and the address of its source, from the record that was made when it was found. An item without such a record says "Made here" and by which tool; nothing is guessed. Whatever is missing is said, never left empty.
- Read only. An item is never deleted here, since finished videos stand on it.
- The same find or file used in many videos is one item.
- `GET /v1/base/library`, `content base library`, a tool for agents, and a page at `#/library`. All four give the same answer.

Approaches: (1) read it from the takes and renders that are recorded already, chosen; (2) a table of its own, which would need filling and could disagree with the record; (3) list the files on the disk, which know no rights.

Left out: uploading, editing, folders and tags. OpenPost has them; nothing in Salience uses them yet.
