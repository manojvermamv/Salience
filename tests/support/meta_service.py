"""Stand-ins for Instagram and Facebook Pages, on this machine.

Written from developers.facebook.com, read on 2026-12-25: instagram-platform/content-publishing and its
resumable-uploads page, the references of IG User media, media_publish, content_publishing_limit, IG Container and IG
Media, and for Pages the reference of page/videos (upload_phase), video-api/reference and graph-api error handling, and
for posts of words page/feed, page/published_posts, pagepost, insights and pages-api/posts. The label for AI is from the
reference of page-post ("Updating", `is_ai_generated`), read on 2026-12-26. That a video's id takes the edit and does
nothing, and that it is refused until the video is processed, is what the open project Postiz has met. That
a video names its post in `post_id` is in Meta's own list of fields for its SDKs.
"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs
from uuid import uuid4

from tests.support.place_services import Asked, Reply, StandIn, _multipart, _payload, answer

_VERSION = "/v27.0"


def meta_error(code: int, status: int = 400, *, subcode: int | None = None, transient: bool = False) -> Reply:
    problem: dict[str, Any] = {"message": "A message about it", "type": "OAuthException", "code": code}
    if subcode is not None:
        problem["error_subcode"] = subcode
    if transient:
        problem["is_transient"] = True
    return answer({"error": problem}, status)


def _new_number() -> str:
    return str(uuid4().int)[:17]


def _form(asked: Asked) -> dict[str, str]:
    return {name: values[0] for name, values in parse_qs(asked.body.decode()).items()}


class _Meta(StandIn):
    token_name: str
    settings: dict[str, str]

    def __init__(self) -> None:
        super().__init__()
        self.expired = False

    def reply(self, asked: Asked) -> Reply:
        token = self.settings[self.token_name]
        assert "access_token" not in asked.query, "a token never goes in an address"
        if asked.headers.get("authorization") != f"OAuth {token}" or self.expired:
            return meta_error(190, 401)
        return self.route(asked)

    def route(self, asked: Asked) -> Reply:
        raise NotImplementedError


class InstagramStandIn(_Meta):
    settings = {"INSTAGRAM_ACCOUNT": "17841400000000001", "INSTAGRAM_TOKEN": "instagram-token-hush"}
    token_name = "INSTAGRAM_TOKEN"

    def __init__(self) -> None:
        super().__init__()
        self.username = "skyfacts"
        self.permissions = ["instagram_basic", "instagram_content_publish", "instagram_manage_contents"]
        self.containers: dict[str, dict[str, Any]] = {}
        self.media: dict[str, dict[str, Any]] = {}
        self.used_today = 0
        self.looks_until_ready = 0
        self.processing_fails = False
        self.keep_deleted = False
        self.counts_left_out = False
        self.drops_caption = False
        self.refuses_label = False  # the field for AI is a bad parameter to it
        self.drops_label = False  # the field is taken, and the reel has no label all the same
        self.replies_in_a_field = 2
        self.comments: list[dict[str, Any]] = []
        self.lose_comment = False

    def add_comment(
        self, media: str, text: str, *, parent: str | None = None, username: str | None = "bee_fan",
        hidden: bool = False,
    ) -> str:
        number = _new_number()
        self.comments.append({
            "id": number, "media": media, "parent": parent, "text": text, "username": username, "hidden": hidden,
            "timestamp": self.now.strftime("%Y-%m-%dT%H:%M:%S+0000"),
        })
        return number

    def _listed(self, asked: Asked, items: list[dict[str, Any]], size: int = 50) -> dict[str, Any]:
        """One page of comments, newest first, and where the next one begins."""
        start = int(asked.query.get("after", "0"))
        shown = list(reversed(items))[start : start + size]
        paging: dict[str, Any] = {"cursors": {"after": str(start + len(shown))}}
        if start + len(shown) < len(items):
            paging["next"] = "https://graph.facebook.com/next"
        return {"data": [self._told(item) for item in shown], "paging": paging}

    def _told(self, item: dict[str, Any]) -> dict[str, Any]:
        told = {name: item[name] for name in ("id", "text", "timestamp", "hidden")}
        return told if item["username"] is None else {**told, "username": item["username"]}

    @property
    def account(self) -> str:
        return self.settings["INSTAGRAM_ACCOUNT"]

    def pass_time(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)
        for container in self.containers.values():
            if not container["media"] and self.now - container["made"] > timedelta(hours=24):
                container["expired"] = True

    def add_media(self, caption: str, *, owner: str | None = None, label: bool = False) -> str:
        number = _new_number()
        self.media[number] = {
            "id": number,
            "owner": owner or self.account,
            "caption": caption,
            "permalink": f"https://www.instagram.com/reel/C{number[:10]}/",
            "timestamp": self.now.strftime("%Y-%m-%dT%H:%M:%S+0000"),
            "like_count": 3,
            "comments_count": 1,
            "is_ai_generated": label,
        }
        return number

    def route(self, asked: Asked) -> Reply:
        path = asked.path
        if path.startswith(f"/ig-api-upload{_VERSION}/"):
            return self._upload(asked, path.rpartition("/")[2])
        assert path.startswith(f"{_VERSION}/"), path
        parts = path.removeprefix(f"{_VERSION}/").split("/")
        if parts == ["me", "permissions"]:
            return answer({"data": [{"permission": name, "status": "granted"} for name in self.permissions]})
        first, rest = parts[0], parts[1:]
        if first == self.account:
            return self._account(asked, rest)
        if first in self.containers:
            return self._container(first)
        if first in self.media:
            return self._media(asked, first, rest)
        if rest == ["replies"]:
            return self._replies(asked, first)
        return meta_error(100, subcode=33)

    def _account(self, asked: Asked, rest: list[str]) -> Reply:
        if not rest:
            return answer({"id": self.account, "username": self.username})
        if rest == ["content_publishing_limit"]:
            return answer({"data": [{"quota_usage": self.used_today, "config": {"quota_total": 50}}]})
        if rest == ["media_publish"] and asked.method == "POST":
            return self._publish(asked)
        assert rest == ["media"], rest
        if asked.method == "GET":
            own = [item for item in self.media.values() if item["owner"] == self.account]
            return answer({"data": list(reversed(own)), "paging": {"cursors": {}}})
        form = _form(asked)
        assert form.pop("media_type") == "REELS" and form.pop("upload_type") == "resumable"
        caption = form.pop("caption")
        cover = form.pop("thumb_offset", None)
        assert cover is None or cover.isdigit(), "milliseconds, as a whole number"
        label = form.pop("is_ai_generated", None)
        assert not form, form
        assert label in (None, "true", "false")
        if label is not None and self.refuses_label:
            return meta_error(100)
        if len(caption) > 2200 or len(re.findall(r"#\w", caption)) > 30:
            return meta_error(36004, subcode=2207010)
        number = _new_number()
        self.containers[number] = {
            "caption": caption, "label": label, "cover": cover, "content": b"", "size": None, "made": self.now, "media": None,
            "expired": False, "looks": self.looks_until_ready,
        }
        return answer({"id": number, "uri": f"https://rupload.facebook.com/ig-api-upload{_VERSION}/{number}"})

    def _upload(self, asked: Asked, number: str) -> Reply:
        container = self.containers[number]
        size, offset = int(asked.headers["file_size"]), int(asked.headers["offset"])
        assert size <= 300_000_000
        if offset != len(container["content"]):
            return answer({"debug_info": {"retriable": True, "type": "OffsetInvalidError"}}, 400)
        container["size"] = size
        container["content"] += asked.body
        return answer({"success": True, "message": "Upload successful."})

    def _status(self, container: dict[str, Any]) -> str:
        if container["media"]:
            return "PUBLISHED"
        if container["expired"]:
            return "EXPIRED"
        if len(container["content"]) != container["size"]:
            return "IN_PROGRESS"
        if self.processing_fails:
            return "ERROR"
        return "IN_PROGRESS" if container["looks"] > 0 else "FINISHED"

    def _container(self, number: str) -> Reply:
        container = self.containers[number]
        status = self._status(container)
        complete = len(container["content"]) == container["size"]
        told = {
            "uploading_phase": {
                "status": "complete" if complete else "in_progress",
                "bytes_transferred": len(container["content"]),
            }
        }
        if complete and container["looks"] > 0:
            container["looks"] -= 1
        return answer({"id": number, "status_code": status, "video_status": told})

    def _publish(self, asked: Asked) -> Reply:
        form = _form(asked)
        container = self.containers.get(form["creation_id"])
        if container is None or self._status(container) != "FINISHED":
            return meta_error(9007, subcode=2207027)
        self.used_today += 1
        container["media"] = self.add_media(
            "" if self.drops_caption else container["caption"],
            label=container["label"] == "true" and not self.drops_label,
        )
        said = {"id": container["media"]}
        if self.drops_caption:
            said["config_issue"] = "CAPTION_NOT_ATTACHED"
        return answer(said)

    def _replies(self, asked: Asked, number: str) -> Reply:
        parent = next((each for each in self.comments if each["id"] == number), None)
        if parent is None or "instagram_manage_comments" not in self.permissions:
            return meta_error(100 if parent is None else 10)
        if asked.method == "GET":
            return answer(self._listed(asked, [each for each in self.comments if each["parent"] == number]))
        assert parent["parent"] is None, "only a top comment can be answered"
        made = self.add_comment(parent["media"], _form(asked)["message"], parent=number, username=self.username)
        if self.lose_comment:
            self.lose_comment = False
            return None  # type: ignore[return-value]
        return answer({"id": made})

    def _media(self, asked: Asked, number: str, rest: list[str]) -> Reply:
        item = self.media[number]
        if rest == ["insights"]:
            counts = {} if self.counts_left_out else {"views": 40, "shares": 2}
            wanted = asked.query["metric"].split(",")
            return answer({"data": [{"name": name, "values": [{"value": counts[name]}]} for name in wanted
                                    if name in counts]})
        if rest == ["comments"]:
            assert asked.method == "GET"
            if "instagram_manage_comments" not in self.permissions:
                return meta_error(10, 403)
            tops = [each for each in self.comments if each["media"] == number and each["parent"] is None]
            listed = self._listed(asked, tops)
            for told in listed["data"]:
                replies = [each for each in self.comments if each["parent"] == told["id"]]
                if replies:
                    size = self.replies_in_a_field
                    told["replies"] = {"data": [self._told(each) for each in reversed(replies)][:size]}
                    if len(replies) > size:
                        told["replies"]["paging"] = {"cursors": {"after": str(size)}, "next": "https://x/next"}
            return answer(listed)
        assert not rest
        if asked.method == "DELETE":
            if "instagram_manage_contents" not in self.permissions:
                return meta_error(10, 403)
            if not self.keep_deleted:
                del self.media[number]
            return answer({"success": True})
        shown = {name: value for name, value in item.items() if name in ("id", *asked.query["fields"].split(","))}
        if self.counts_left_out:
            shown = {name: value for name, value in shown.items() if not name.endswith("_count")}
        return answer(shown)


class FacebookStandIn(_Meta):
    settings = {"FACEBOOK_PAGE": "104000000000001", "FACEBOOK_PAGE_TOKEN": "page-token-hush"}
    token_name = "FACEBOOK_PAGE_TOKEN"

    def __init__(self) -> None:
        super().__init__()
        self.me = {"id": self.settings["FACEBOOK_PAGE"], "name": "Sky facts"}
        self.chunk_bytes = 200
        self.sessions: dict[str, dict[str, Any]] = {}
        self.videos: dict[str, dict[str, Any]] = {}
        self.posts: dict[str, dict[str, Any]] = {}  # posts of words, by the Page's number, "_" and their own
        self.photos: dict[str, dict[str, Any]] = {}  # uploaded and not published, until a post takes them
        self.shown: dict[str, list[dict[str, Any]]] = {}  # the photos of each post, in their order
        self.may_list = True  # reading the Page's list of posts takes a right of its own
        self.comments: list[dict[str, Any]] = []
        self.lose_comment = False
        self.may_talk = True
        self.lose_finish = False
        self.refuse_finish: Reply | None = None
        self.labelled: list[str] = []  # the posts, by their whole number, that got Meta's label for AI, once for each call
        self.whole_post_ids = False  # whether a video names its post with the Page's number in front
        self.keep_deleted = False
        self.counts_left_out = False
        self.unreadable: set[str] = set()  # what is there, and answers 100/33 as if it were not
        self.listed_at_once = 100

    def add_video(self, title: str, *, owner: str | None = None, status: str = "ready") -> str:
        number = _new_number()
        self.videos[number] = {
            "title": title, "description": "", "owner": owner or self.settings["FACEBOOK_PAGE"], "status": status,
            "published": True, "content": b"", "post": _new_number(),
        }
        return number

    def add_post(self, message: str) -> str:
        """A post of words that somebody put on the Page by hand."""
        number = f"{self.settings['FACEBOOK_PAGE']}_{_new_number()}"
        self.posts[number] = {
            "message": message, "is_published": True, "created_time": self.now.strftime("%Y-%m-%dT%H:%M:%S+0000"),
        }
        return number

    def add_comment(
        self, video: str, text: str, *, parent: str | None = None, author: dict[str, str] | None = None,
        hidden: bool = False,
    ) -> str:
        number = f"{video.rpartition('_')[2]}_{_new_number()}"  # a post's own number, without that of the Page
        told: dict[str, Any] = {
            "id": number, "message": text, "is_hidden": hidden,
            "created_time": self.now.strftime("%Y-%m-%dT%H:%M:%S+0000"),
            "permalink_url": f"https://www.facebook.com/{number}",
        }
        if author is not None:
            told["from"] = author
        if parent is not None:
            told["parent"] = {"id": parent}
        self.comments.append({"video": video, "told": told})
        return number

    def _comments(self, asked: Asked, target: str) -> Reply:
        if not self.may_talk:
            return meta_error(283, 403)
        video = target.partition("_")[0]
        if target in self.posts:
            video = target
        elif f"{self.settings['FACEBOOK_PAGE']}_{video}" in self.posts:
            video = f"{self.settings['FACEBOOK_PAGE']}_{video}"
        if video not in self.videos and video not in self.posts:
            return meta_error(100)
        if asked.method == "POST":
            author = {"id": self.settings["FACEBOOK_PAGE"], "name": "Sky facts"}
            made = self.add_comment(video, _form(asked)["message"], parent=target, author=author)
            if self.lose_comment:
                self.lose_comment = False
                return None  # type: ignore[return-value]
            return answer({"id": made})
        assert asked.query["filter"] == "stream" and asked.query["order"] == "reverse_chronological"
        every = [each["told"] for each in reversed(self.comments) if each["video"] == video]
        start, size = int(asked.query.get("after", "0")), int(asked.query["limit"])
        shown = every[start : start + size]
        paging: dict[str, Any] = {"cursors": {"after": str(start + len(shown))}}
        if start + len(shown) < len(every):
            paging["next"] = "https://graph.facebook.com/next"
        return answer({"data": shown, "paging": paging})

    def route(self, asked: Asked) -> Reply:
        assert asked.path.startswith(f"{_VERSION}/"), asked.path
        parts = asked.path.removeprefix(f"{_VERSION}/").split("/")
        first, rest = parts[0], parts[1:]
        if first == "me":
            return answer(self.me)
        if first == self.settings["FACEBOOK_PAGE"] and rest == ["videos"]:
            return self._phase(asked) if asked.method == "POST" else self._list(asked)
        if first == self.settings["FACEBOOK_PAGE"] and rest == ["feed"]:
            assert asked.method == "POST"
            return self._write(asked)
        if first == self.settings["FACEBOOK_PAGE"] and rest == ["photos"]:
            return self._photo(asked)
        if first in self.photos and asked.method == "DELETE" and not rest:
            del self.photos[first]
            return answer({"success": True})
        if first == self.settings["FACEBOOK_PAGE"] and rest == ["published_posts"]:
            return self._list_posts(asked)
        if rest == ["comments"]:
            return self._comments(asked, first)
        if asked.method == "POST" and not rest:
            return self._edit(asked, first)
        if first in self.posts:
            return self._post(asked, first, rest)
        if first in self.videos:
            return self._video(asked, first, rest)
        return meta_error(100, subcode=33)

    def _edit(self, asked: Asked, number: str) -> Reply:
        """An edit of what is there. The only one that is made is the label for AI, which belongs on the Page's post."""
        assert _form(asked) == {"is_ai_generated": "true"}, "only the label is changed"
        if number in self.videos:
            return answer({"success": True})  # taken, and nothing comes of it
        page = self.settings["FACEBOOK_PAGE"]
        video = next((each for each in self.videos.values() if f"{page}_{each['post']}" == number), None)
        if video is None and number not in self.posts:
            return meta_error(100, subcode=33)
        if video is not None and video["status"] != "ready":
            return meta_error(100)
        self.labelled.append(number)
        return answer({"success": True})

    def _photo(self, asked: Asked) -> Reply:
        """A photo that is kept for a post, for about a day, as the page on a Page's photos says."""
        assert asked.method == "POST"
        parts = {str(part.get_param("name", header="content-disposition")): part for part in _multipart(asked)}
        content = _payload(parts.pop("source"))
        form = {name: _payload(part).decode() for name, part in parts.items()}
        assert set(form) == {"published", "alt_text_custom"} and form["published"] == "false"
        if not content.startswith(b"\xff\xd8\xff") or len(content) > 10_000_000:
            return meta_error(100)
        number = _new_number()
        self.photos[number] = {"content": content, "alt": form["alt_text_custom"], "at": self.now}
        return answer({"id": number})

    def _write(self, asked: Asked) -> Reply:
        form = _form(asked)
        attached = [json.loads(value) for name, value in form.items() if name.startswith("attached_media[")]
        assert set(form) == {"message", *(f"attached_media[{at}]" for at in range(len(attached)))}, "only these are sent"
        assert all(set(each) == {"media_fbid"} for each in attached)
        kept = [self.photos.get(each["media_fbid"]) for each in attached]
        if any(photo is None or self.now - photo["at"] > timedelta(hours=24) for photo in kept):
            return meta_error(100)
        if not form.get("message", "").strip():
            return meta_error(100)
        if self.posts and list(self.posts.values())[-1]["message"] == form["message"]:
            return meta_error(506)  # "Duplicate posts cannot be published consecutively."
        number = self.add_post(form["message"])
        self.shown[number] = [self.photos.pop(each["media_fbid"]) for each in attached]
        return answer({"id": number})

    def _list_posts(self, asked: Asked) -> Reply:
        assert asked.method == "GET" and int(asked.query["limit"]) <= 100
        if not self.may_list:
            return meta_error(283, 403)
        every = list(reversed(self.posts))
        start = int(asked.query.get("after", "0"))
        shown = every[start : start + min(self.listed_at_once, int(asked.query["limit"]))]
        paging: dict[str, Any] = {"cursors": {"after": str(start + len(shown))}}
        if start + len(shown) < len(every):
            paging["next"] = "https://graph.facebook.com/next"
        return answer({"data": [self._told_post(number, asked.query["fields"]) for number in shown], "paging": paging})

    def _told_post(self, number: str, fields: str) -> dict[str, Any]:
        page, _, own = number.partition("_")
        told: dict[str, Any] = {
            "id": number, **self.posts[number],
            "from": {"id": page, "name": "Sky facts"},
            "permalink_url": f"https://www.facebook.com/{page}/posts/{own}",
        }
        if not self.counts_left_out:
            told["likes"] = {"data": [], "summary": {"total_count": 5}}
            told["comments"] = {"data": [], "summary": {"total_count": 2}}
            told["shares"] = {"count": 4}
        wanted = {name.partition(".")[0] for name in fields.split(",")}
        assert wanted <= {*told, "likes", "comments", "shares"}, "a post has no such field"
        return {name: value for name, value in told.items() if name in wanted or name == "id"}

    def _post(self, asked: Asked, number: str, rest: list[str]) -> Reply:
        if number in self.unreadable:
            return meta_error(100, subcode=33)
        if rest == ["insights"]:
            assert asked.query["metric"] == "post_media_view"
            values = [] if self.counts_left_out else [
                {"name": "post_media_view", "period": "lifetime", "values": [{"value": 60}]}
            ]
            return answer({"data": values})
        if rest:
            return meta_error(100)
        if asked.method == "DELETE":
            if not self.keep_deleted:
                del self.posts[number]
            return answer({"success": True})
        return answer(self._told_post(number, asked.query["fields"]))

    def _list(self, asked: Asked) -> Reply:
        own = [number for number, video in self.videos.items() if video["owner"] == self.settings["FACEBOOK_PAGE"]]
        start = int(asked.query.get("after", "0"))
        shown = own[start : start + min(self.listed_at_once, int(asked.query["limit"]))]
        paging: dict[str, Any] = {"cursors": {"after": str(start + len(shown))}}
        if start + len(shown) < len(own):
            paging["next"] = "https://graph.facebook.com/next"
        return answer({"data": [{"id": number} for number in shown], "paging": paging})

    def _phase(self, asked: Asked) -> Reply:
        files: dict[str, bytes] = {}
        if asked.headers["content-type"].startswith("multipart/"):
            form = {}
            for part in _multipart(asked):
                name = str(part.get_param("name", header="content-disposition"))
                if part.get_filename():
                    files[name] = _payload(part)
                else:
                    form[name] = _payload(part).decode()
        else:
            form = _form(asked)
        phase = form["upload_phase"]
        if phase == "start":
            session, video = _new_number(), _new_number()
            size = int(form["file_size"])
            self.sessions[session] = {"video": video, "size": size, "content": b""}
            return answer({"upload_session_id": session, "video_id": video, **self._offsets(self.sessions[session])})
        held = self.sessions.get(form["upload_session_id"])
        if held is None:
            return meta_error(100)
        if phase == "cancel":
            del self.sessions[form["upload_session_id"]]
            return answer({"success": True})
        if phase == "transfer":
            assert int(form["start_offset"]) == len(held["content"])
            held["content"] += files["video_file_chunk"]
            return answer(self._offsets(held))
        assert phase == "finish"
        if self.refuse_finish is not None:
            refusal, self.refuse_finish = self.refuse_finish, None
            return refusal
        if len(held["content"]) != held["size"]:
            return meta_error(6000)
        del self.sessions[form["upload_session_id"]]
        self.videos[held["video"]] = {
            "title": form["title"], "description": form["description"], "owner": self.settings["FACEBOOK_PAGE"],
            "status": "processing", "published": True, "content": held["content"], "post": _new_number(),
        }
        if self.lose_finish:
            self.lose_finish = False
            return None  # type: ignore[return-value]  # done, and the line closes without an answer
        return answer({"success": True})

    def _offsets(self, held: dict[str, Any]) -> dict[str, str]:
        start = len(held["content"])
        return {"start_offset": str(start), "end_offset": str(min(start + self.chunk_bytes, held["size"]))}

    def _video(self, asked: Asked, number: str, rest: list[str]) -> Reply:
        if number in self.unreadable:
            return meta_error(100, subcode=33)
        video = self.videos[number]
        if rest == ["video_insights"]:
            values = [] if self.counts_left_out else [{"name": "total_video_views", "values": [{"value": 40}]}]
            return answer({"data": values})
        assert not rest
        if asked.method == "DELETE":
            if not self.keep_deleted:
                del self.videos[number]
            return answer({"success": True})
        published = "published" if video["published"] else "not_started"
        told: dict[str, Any] = {
            "id": number,
            "published": video["published"],
            "permalink_url": f"/{self.settings['FACEBOOK_PAGE']}/videos/{number}/",
            "from": {"id": video["owner"]},
            "status": {"video_status": video["status"], "publishing_phase": {"publish_status": published}},
            "post_id": f"{video['owner']}_{video['post']}" if self.whole_post_ids else video["post"],
        }
        if not self.counts_left_out:
            told["likes"] = {"data": [], "summary": {"total_count": 3}}
            told["comments"] = {"data": [], "summary": {"total_count": 1}}
        fields = asked.query["fields"]
        wanted = {name.partition(".")[0] for name in fields.split(",")}
        return answer({name: value for name, value in told.items() if name in wanted or name == "id"})

