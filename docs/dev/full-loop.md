# The whole round

Everything that somebody does who runs social media, and how to do it here. The API, the terminal and the agent's tools do the same, by the same rules. The page has the videos and the library; the rest of this has no page yet.

| Step | API, under `/v1/base` | Terminal, `content base ...` | Agent's tool |
| --- | --- | --- | --- |
| See what needs you | `GET /home` | `status` | `status` |
| Keep ideas | `GET`, `POST /ideas`; `POST /ideas/{id}/make`, `/drop` | `ideas`, `idea add`, `idea make`, `idea drop` | `ideas`, `add_idea`, `make_idea`, `drop_idea` |
| See when what goes out | `GET /calendar?days=14&back=7&time_zone=` | `calendar` | `calendar` |
| Make a video, or a series | `POST /videos` | `make` | `start_video`, `schedule` |
| Check, change, say yes | `/approvals`, `/videos/{id}/changes` | `approval`, `video` | `show_request`, `answer_request` (advice), `change_line`, `change_shot`, `scenes`, `set_scene` |
| Find what was used, and whose it is | `GET /library?kind=&words=&most=` | `library` | `library` |
| Post it, or post it to one more place | `POST /cycles/{id}/post` | `cycle post` | `post_video` |
| Have a text written from checked facts, or a series | `POST /texts` | `write` | `start_text`, `schedule` |
| Post a text or a thread of yours | `POST /words` | `post-text` | `post_text` |
| Move, cancel, take down | `POST /posts/{id}/move`, `/cancel`, `/take-down` | `post ...` | `change_post` (not move) |
| Read what people write | `GET /comments?which=new`, `POST /posts/{id}/read-comments` | `comments`, `post comments` | `comments` |
| Answer them | `POST /comments/{id}/reply`, `/set-aside`; `POST /replies/{id}/yes`, `/drop`, `/again` | `comment reply`, `reply yes` | `reply` (a proposal), `set_aside` |
| See what worked | `GET /posts`, `GET /goals/{id}/learned` | `posts`, `learned` | `posts`, `learned` |
| Stop | `POST /stop-everything` | `stop-all` | `stop_all` |

Only the owner in person moves a planned post, gives a reply their yes, or has a lost reply sent again.

## Comments and replies

Comments are read by themselves: every 15 minutes in a post's first two days, every 2 hours until it is two weeks old, then daily until day 60. Bluesky, Facebook, Instagram, Mastodon, PeerTube and YouTube can do that. The other places have no way to read or answer comments that this installation can use.

- What people write is outside text. It is shown as theirs, cut at 1,000 letters, and starts nothing.
- What the owner writes is sent as it is. What an agent writes waits for the owner's yes to exactly these words, or goes out as was [allowed ahead of time](base-contract.md#allowing-ahead-of-time):

  ```bash
  content base allow GOAL_ID reply --place mastodon --times 20 --days 30
  ```

- Even then an agent's reply waits for a person when the comment was answered already, when the same words were said under that post, or when it names an address that the post does not name.
- A reply is sent once, as the account that made the post. When its answer is lost, it is looked for among our own comments. Until it is found it is `unknown`, and nothing sends it again but a person.
- A stop drops every reply that was not sent.

Salience writes no reply by itself.

## A finished video to one more place

It gets a goal of its own that makes nothing and costs nothing. It begins at the publish gate, and a person is always asked, also for your own page. The same file goes to a place only once.

## A text from checked facts

Salience looks the facts up, checks them, and writes one post or a thread that says no more than they do:

```bash
content base write "Why honeybees dance" --to own-page
content base write "Solar power in India" --posts 6 --to bluesky --who-can-see everyone --post-at 18:00 --time-zone Europe/Berlin
content base write "New solar records" --posts 4 --to mastodon --every 1d --at 09:00 --time-zone Europe/Berlin
```

It is made like a video, by the same rules, up to the point where a video would be filmed. Nothing is made and nothing is paid, so there is no plan to allow. It takes a minute or two.

- **Whose yes:** as for a video. Outside this computer a person's, or what was [allowed ahead of time](base-contract.md#allowing-ahead-of-time). A goal of your own that posts only to your own page goes on as its mode says; what is ordered as above always asks. The request shows the posts letter for letter, the facts they rest on, and where each is from.
- **Every line rests on a checked fact**, or states none. Who says it and from which month stands in front of it, in every post of a thread, since each can be shared alone. What is said and what is said against it are in one post, each in its source's own words, or neither is told. A change that would take one of them away is refused.
- **The source stands under each post** that tells something from it where there is room, otherwise in the thread's last post. An address that fits nowhere is left out, and the request says so.
- **`--posts` is the most**, 10 at most: a thread has one fact in each post and keeps one post for sources. With few facts it is shorter. A post is as long as its strictest place takes, and never longer than `--characters` (500).
- **No line is cut.** One that is too long is put in fewer words and checked again, or left out.
- "@" before a name is taken away, so that the words of an article call nobody, and so are characters that nobody can see.
- Change a line on the page, or as for a video with its `production_id`: `content base video set-line PRODUCTION_ID 2 "..."`. The words are checked, and you are asked anew. It has no shots, so nothing else can be changed.
- When one of its facts is turned down or contradicted later, it is held before it goes out, and you are told when it is out already.
- **A series tells nothing twice.** It writes from what no earlier text of its goal told, and ends without asking you when there is nothing new. Words that are in all of its places already are not asked about either.
- `cycle post` puts a finished one in one more place. `idea make ID --as-text` makes one of an idea.
- It is always marked as made with AI. Its results teach the goal nothing yet.

Needs a studio with a writer (`STUDIO_TOOLS`), as videos do.

## A text or a thread of your own

Words without a video, in one or more places:

```bash
content base post-text "Bees dance to tell the way." --to mastodon --to bluesky --who-can-see everyone
content base post-text --file thread.txt --to bluesky --who-can-see everyone --at 18:00 --time-zone Europe/Berlin
```

Several texts are a thread of up to 25 posts, each under the one before. In a file, a line of three dashes stands between two of them. `GET /places` says which places take words (`takes_text`) and which have threads (`takes_threads`); where there are none, all parts are one post with an empty line between them.

- **A person is always asked**, also for your own page, and what was allowed ahead of time does not cover it: nobody has checked whether the words are true. The request shows them as each place will show them. Agents give advice there, as everywhere.
- What cannot go to a place, such as a part that is too long, is said at once, and nothing begins.
- What an agent writes is marked as made with AI. For words of yours that a program wrote, say `--made-with-ai`.
- The same words are in one place only once.
- A thread is there whole or not at all. After a stop or a refusal in the middle, its first posts are taken down again, as soon as the network can be asked. While it waits in the middle, its sentence says how many posts are there.
- When the program was away for too long in the middle, you are asked. Say `--there` with the address of the first post to leave it as it is, or `--not-there`: then what is there is taken down before all of it is sent anew.
- Characters that a reader cannot see are refused, since your yes is for what you read. On Discord the words are sent so that `*` and the like stay letters.
- The words of an order cannot be changed. Say no and order it anew.
- Its times, numbers, comments and taking down are those of any post. It teaches a goal nothing about videos.

To have the words written and checked instead, see [a text from checked facts](#a-text-from-checked-facts).

## The library

One list of finished videos, clips, pictures, graphics and music, newest first. What was found elsewhere has its author, licence and address, from the record that was made when it was found; what was made here says by which tool. Only what passed its checks is in it. A picture that was cut to several lengths is one item. Nothing can be deleted there, since finished videos stand on it.
