"""A stand-in for the API of Meta's Threads, on this machine.

Written from developers.facebook.com/documentation/threads, read on 2026-12-26: posts, reference/publishing,
reference/user, reference/media-retrieval, retrieve-and-manage-replies/create-replies and /retrieve-replies,
posts/delete-posts, insights, overview (limits) and troubleshooting (the states of a container, and that a second call to
publish one gives back the post that is there). It takes no field that those pages do not name.

The pages do not list the codes of errors. The ones here are those of Meta's Graph API, which Threads is a part of.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Literal
from urllib.parse import parse_qs

from tests.support.meta_service import _new_number, meta_error
from tests.support.place_services import Asked, Reply, StandIn, _Upset, answer

_VERSION = "/v1.0/"
_POST_FIELDS = frozenset(
    "id media_product_type media_type permalink owner username text timestamp shortcode is_quote_post".split()
)
_REPLY_FIELDS = (_POST_FIELDS - {"owner"}) | {"root_post", "replied_to", "is_reply", "is_reply_owned_by_me", "has_replies"}
_METRICS = {"views": 90, "likes": 7, "replies": 5, "reposts": 2, "quotes": 1, "shares": 3}
RIGHTS = (
    "threads_basic", "threads_content_publish", "threads_delete", "threads_manage_replies", "threads_read_replies",
)
Meets = Literal["lost", "refused", "refused and made"]


class ThreadsStandIn(StandIn):
    settings = {"THREADS_TOKEN": "threads-token-hush"}

    def __init__(self) -> None:
        super().__init__()
        self.user = "9876543210987654321"  # longer than a number of JavaScript holds, as the pages warn
        self.username = "skyfacts"
        self.expired = False
        self.permissions = {*RIGHTS, "threads_manage_insights"}
        self.containers: dict[str, dict[str, Any]] = {}
        self.posts: dict[str, dict[str, Any]] = {}
        self.looks_until_ready = 0
        self.fails = False  # a container ends in an error
        self.slow_to_publish = False  # a container whose publishing was asked for goes on saying FINISHED
        self.posts_today = 0
        self.replies_today = 0
        self.keep_deleted = False
        self.counts_left_out = False
        self.unreadable: set[str] = set()  # what is there, and answers as if it were not
        self.page_size = 100
        self.meets: dict[int, Meets] = {}  # which call to publish meets what
        self.calls_to_publish = 0

    def pass_time(self, seconds: float) -> None:
        """An unpublished container runs out after a day. How long a published one is known is not said, so it is
        forgotten then, which is the harder case."""
        self.now += timedelta(seconds=seconds)
        for number, container in list(self.containers.items()):
            if self.now - container["made"] > timedelta(hours=24):
                if container["post"]:
                    del self.containers[number]
                else:
                    container["expired"] = True

    def add_post(self, text: str, *, under: str | None = None, label: bool = False) -> str:
        number = _new_number()
        code = f"D{number[:10]}"
        self.posts[number] = {
            "id": number, "text": text, "under": under, "label": label, "made": self.now, "shortcode": code,
            "permalink": f"https://www.threads.com/@{self.username}/post/{code}",
        }
        return number

    def _next_upset(self, method: str, path: str) -> _Upset | None:
        if method == "POST" and path.endswith("/threads_publish"):
            self.calls_to_publish += 1
            what = self.meets.pop(self.calls_to_publish, None)
            if what is not None:
                return _Upset(method, path, None if what == "lost" else meta_error(100), what != "refused", None)
        return super()._next_upset(method, path)

    def reply(self, asked: Asked) -> Reply:
        assert "access_token" not in asked.query and "input_token" not in asked.query, "a token never goes in an address"
        if asked.headers.get("authorization") != f"Bearer {self.settings['THREADS_TOKEN']}" or self.expired:
            return meta_error(190, 401)
        if "threads_basic" not in self.permissions:
            return meta_error(10, 403)
        assert asked.path.startswith(_VERSION), asked.path
        first, *rest = asked.path.removeprefix(_VERSION).split("/")
        if first in ("me", self.user):
            return self._user(asked, rest)
        if first in self.containers and not rest:
            return self._container(asked, self.containers[first])
        if first in self.posts and first not in self.unreadable:
            return self._post(asked, first, rest)
        return meta_error(100, subcode=33)

    def _user(self, asked: Asked, rest: list[str]) -> Reply:
        if (asked.method, rest) == ("GET", []):
            assert set(asked.query["fields"].split(",")) <= {"id", "username", "name", "is_verified"}
            return answer({"id": self.user, "username": self.username})
        if (asked.method, rest) == ("GET", ["threads_publishing_limit"]):
            return self._room(asked)
        if (asked.method, rest) == ("GET", ["threads"]):
            return self._listed(asked, [each for each in self.posts.values() if each["under"] is None], _POST_FIELDS)
        if (asked.method, rest) == ("GET", ["replies"]):
            if "threads_read_replies" not in self.permissions:
                return meta_error(10, 403)
            return self._listed(asked, [each for each in self.posts.values() if each["under"]], _REPLY_FIELDS)
        if (asked.method, rest) == ("POST", ["threads"]):
            return self._create(asked)
        if (asked.method, rest) == ("POST", ["threads_publish"]):
            return self._publish(asked)
        raise AssertionError(f"Threads has no {asked.method} {asked.path}")

    def _room(self, asked: Asked) -> Reply:
        fields = set(asked.query["fields"].split(","))
        needs = {
            "quota_usage": "threads_content_publish", "config": "threads_content_publish",
            "reply_quota_usage": "threads_manage_replies", "reply_config": "threads_manage_replies",
            "delete_quota_usage": "threads_delete", "delete_config": "threads_delete",
        }
        assert fields and fields <= set(needs), fields
        if not {needs[name] for name in fields} <= self.permissions:
            return meta_error(10, 403)
        every = {
            "quota_usage": self.posts_today, "config": {"quota_total": 250, "quota_duration": 86400},
            "reply_quota_usage": self.replies_today, "reply_config": {"quota_total": 1000, "quota_duration": 86400},
            "delete_quota_usage": 0, "delete_config": {"quota_total": 100, "quota_duration": 86400},
        }
        return answer({"data": [{name: every[name] for name in fields}]})

    def _form(self, asked: Asked) -> dict[str, str]:
        return {name: values[0] for name, values in parse_qs(asked.body.decode(), keep_blank_values=True).items()}

    def _create(self, asked: Asked) -> Reply:
        form = self._form(asked)
        assert form.pop("media_type") == "TEXT", "only words need no public address"
        text, label, under = form.pop("text"), form.pop("is_made_with_ai", "false"), form.pop("reply_to_id", None)
        assert not form, f"nothing else is sent: {form}"
        assert label in ("true", "false")
        needed = {"threads_content_publish"} | ({"threads_manage_replies"} if under else set())
        if not needed <= self.permissions:
            return meta_error(10, 403)
        if not text or len(text) > 500 or (under is not None and under not in self.posts):
            return meta_error(100)
        number = _new_number()
        self.containers[number] = {
            "id": number, "text": text, "label": label == "true", "under": under, "made": self.now, "post": None,
            "expired": False, "looks": self.looks_until_ready,
        }
        return answer({"id": number})

    def _status(self, container: dict[str, Any]) -> str:
        if container["post"]:
            return "FINISHED" if self.slow_to_publish else "PUBLISHED"
        if container["expired"]:
            return "EXPIRED"
        if self.fails:
            return "ERROR"
        return "IN_PROGRESS" if container["looks"] > 0 else "FINISHED"

    def _container(self, asked: Asked, container: dict[str, Any]) -> Reply:
        assert asked.method == "GET" and set(asked.query["fields"].split(",")) <= {"id", "status", "error_message"}
        status = self._status(container)
        container["looks"] = max(0, container["looks"] - 1)
        told = {"id": container["id"], "status": status}
        return answer({**told, "error_message": "UNKNOWN"} if status == "ERROR" else told)

    def _publish(self, asked: Asked) -> Reply:
        form = self._form(asked)
        assert set(form) == {"creation_id"}, "the label and all else belong on the container"
        container = self.containers.get(form["creation_id"])
        if container is None:
            return meta_error(100)
        if container["post"] is None:
            if self._status(container) != "FINISHED":
                return meta_error(100)
            if container["under"] is not None and container["under"] not in self.posts:
                return meta_error(100)
            container["post"] = self.add_post(container["text"], under=container["under"], label=container["label"])
            if container["under"]:
                self.replies_today += 1
            else:
                self.posts_today += 1
        return answer({"id": container["post"]})

    def _told(self, post: dict[str, Any], asked: Asked, known: frozenset[str]) -> dict[str, Any]:
        fields = set(asked.query["fields"].split(","))
        assert fields <= known, f"no such field: {fields - known}"
        every: dict[str, Any] = {
            "id": post["id"], "media_product_type": "THREADS", "media_type": "TEXT_POST", "text": post["text"],
            "permalink": post["permalink"], "shortcode": post["shortcode"], "username": self.username,
            "timestamp": post["made"].strftime("%Y-%m-%dT%H:%M:%S+0000"), "is_quote_post": False,
            "is_reply": post["under"] is not None,
        }
        if post["under"] is not None:
            every["replied_to"] = {"id": post["under"]}
            every["is_reply_owned_by_me"] = True
        return {name: value for name, value in every.items() if name in fields or name == "id"}

    def _listed(self, asked: Asked, posts: list[dict[str, Any]], known: frozenset[str]) -> Reply:
        assert set(asked.query) <= {"fields", "limit", "since", "until", "after", "before"}
        assert 0 < int(asked.query.get("limit", "25")) <= 100
        since = int(asked.query.get("since", "1688540400"))
        assert since >= 1688540400
        fitting = [each for each in reversed(posts) if each["made"] >= datetime.fromtimestamp(since, self.now.tzinfo)]
        start, size = int(asked.query.get("after", "0")), min(self.page_size, int(asked.query.get("limit", "25")))
        shown = fitting[start : start + size]
        paging: dict[str, Any] = {"cursors": {"before": str(start), "after": str(start + len(shown))}}
        if start + len(shown) < len(fitting):
            paging["next"] = "https://graph.threads.com/next"
        return answer({"data": [self._told(each, asked, known) for each in shown], "paging": paging})

    def _post(self, asked: Asked, number: str, rest: list[str]) -> Reply:
        if (asked.method, rest) == ("GET", ["insights"]):
            if "threads_manage_insights" not in self.permissions:
                return meta_error(10, 403)
            wanted = asked.query["metric"].split(",")
            assert set(wanted) <= set(_METRICS), wanted
            counts = {} if self.counts_left_out else _METRICS
            return answer({"data": [
                {"name": name, "period": "lifetime", "values": [{"value": counts[name]}]} for name in wanted if name in counts
            ]})
        assert not rest, rest
        if asked.method == "DELETE":
            if "threads_delete" not in self.permissions:
                return meta_error(10, 403)
            if not self.keep_deleted:
                del self.posts[number]
            return answer({"success": True, "deleted_id": number})
        assert asked.method == "GET"
        return answer(self._told(self.posts[number], asked, _POST_FIELDS | _REPLY_FIELDS))
