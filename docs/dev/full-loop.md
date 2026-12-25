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

## The library

One list of finished videos, clips, pictures, graphics and music, newest first. What was found elsewhere has its author, licence and address, from the record that was made when it was found; what was made here says by which tool. Only what passed its checks is in it. A picture that was cut to several lengths is one item. Nothing can be deleted there, since finished videos stand on it.
