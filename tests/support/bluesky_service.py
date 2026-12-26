"""A stand-in for Bluesky: its sign-in server, its video service, the public list of identities and the public reading.

Written from the lexicons in github.com/bluesky-social/atproto and github.com/bluesky-social/bsky, and from
bsky.network/docs (video, rich text, entryway), read on 2026-12-25.
"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from typing import Any, Literal
from uuid import uuid4

from salience.posting.places.bluesky import graphemes
from tests.support.place_services import MP4, Asked, Reply, StandIn, answer

_COLLECTION = "app.bsky.feed.post"
_TID = re.compile(r"[234567abcdefghij][234567abcdefghijklmnopqrstuvwxyz]{12}")


def bluesky_error(status: int, error: str) -> Reply:
    return answer({"error": error, "message": f"A message about {error}"}, status)


class BlueskyStandIn(StandIn):
    settings = {"BLUESKY_HANDLE": "skyfacts.bsky.social", "BLUESKY_APP_PASSWORD": "app-password-hush"}

    def __init__(self) -> None:
        super().__init__()
        self.handle = "skyfacts.bsky.social"
        self.did = "did:plc:" + "a" * 24
        self.pds = "https://morel.us-east.host.bsky.network"
        self.email_confirmed = True
        self.records: dict[str, dict[str, Any]] = {}  # the account's posts, by record key
        self.blobs: dict[str, bytes] = {}
        self.jobs: dict[str, dict[str, Any]] = {}
        self.looks_until_ready = 0
        self.job_fails: str | None = None  # the failureCode of every new job
        self.keep_deleted = False
        self.stays: set[str] = set()  # the record keys that a deletion does not reach
        self.comments: dict[str, dict[str, Any]] = {}  # what others wrote, by its address in the network
        self.gone: dict[str, str] = {}  # entries of a thread that are "blocked" or "notFound"
        self.counts: dict[str, int] = {"likeCount": 0, "replyCount": 0, "repostCount": 0, "quoteCount": 0}
        self.creates = 0  # how many calls to make a record there were
        self.meets: dict[int, Literal["lost", "refused"]] = {}  # which of them meets what
        self._tokens: set[str] = set()
        self._service_tokens: dict[str, tuple[str, str]] = {}

    def _next_upset(self, method: str, path: str) -> Any:
        if path.endswith("createRecord"):
            self.creates += 1
            what = self.meets.pop(self.creates, None)
            if what is not None:
                lost = what == "lost"
                self.upset(method, path, None if lost else bluesky_error(400, "InvalidRequest"), handled=lost)
        return super()._next_upset(method, path)

    def forget_tokens(self) -> None:
        self._tokens.clear()

    def add_post(self, text: str) -> str:
        """A post that the owner made by hand. Gives its record key."""
        rkey = "3" + uuid4().hex[:12].translate(str.maketrans("0189", "wxyz"))
        self.records[rkey] = {"$type": _COLLECTION, "text": text, "createdAt": self.now.isoformat()}
        return rkey

    def uri(self, rkey: str, did: str = "") -> str:
        return f"at://{did or self.did}/{_COLLECTION}/{rkey}"

    def ref(self, uri: str) -> dict[str, str]:
        """A strong reference to a post or a comment: where it is, and which version of it."""
        return {"uri": uri, "cid": "cid-" + uri.rpartition("/")[2]}

    def add_comment(self, post: str, text: str, *, to: str = "") -> str:
        """Somebody else writes under the post with this record key, or under what is at `to`. Gives its address."""
        root = self.ref(self.uri(post))
        parent = self.ref(to) if to else root
        uri = self.uri(f"3{len(self.comments):012}".translate(str.maketrans("0189", "wxyz")), "did:plc:" + "c" * 24)
        record = {
            "$type": _COLLECTION,
            "text": text,
            "createdAt": (self.now + timedelta(seconds=len(self.comments))).isoformat(),
            "reply": {"root": root, "parent": parent},
        }
        author = {"did": "did:plc:" + "c" * 24, "handle": "curious.bsky.social"}
        self.comments[uri] = {"uri": uri, "cid": "cid-" + uri.rpartition("/")[2], "author": author, "record": record}
        return uri

    def _view(self, uri: str) -> dict[str, Any] | None:
        if uri in self.comments:
            view = self.comments[uri]
        elif uri.rpartition("/")[2] in self.records and uri == self.uri(uri.rpartition("/")[2]):
            rkey = uri.rpartition("/")[2]
            author = {"did": self.did, "handle": self.handle}
            view = {"uri": uri, "cid": "cid-" + rkey, "author": author, "record": self.records[rkey]}
        else:
            return None
        return {**view, "indexedAt": view["record"]["createdAt"]}

    def _node(self, uri: str) -> dict[str, Any]:
        if uri in self.gone:
            return {"uri": uri, self.gone[uri]: True}
        written = [*self.comments, *(self.uri(rkey) for rkey in self.records)]
        below = [
            each
            for each in written
            if ((self._view(each) or {}).get("record", {}).get("reply") or {}).get("parent", {}).get("uri") == uri
        ]
        return {"post": {**(self._view(uri) or {}), "replyCount": len(below)}, "replies": [*map(self._node, below)]}

    def _post_thread(self, asked: Asked) -> Reply:
        if self._view(asked.query["uri"]) is None:
            return bluesky_error(400, "NotFound")
        return answer({"thread": self._node(asked.query["uri"])})

    def reply(self, asked: Asked) -> Reply:
        if asked.path == f"/{self.did}":
            service = {"id": "#atproto_pds", "type": "AtprotoPersonalDataServer", "serviceEndpoint": self.pds}
            return answer({"id": self.did, "alsoKnownAs": [f"at://{self.handle}"], "service": [service]})
        name = asked.path.removeprefix("/xrpc/")
        open_to_all = {
            "com.atproto.identity.resolveHandle": self._resolve,
            "com.atproto.server.createSession": self._sign_in,
            "app.bsky.video.uploadVideo": self._upload_video,
            "app.bsky.video.getJobStatus": self._job,
            "app.bsky.feed.getPosts": self._posts,
        }
        if name in open_to_all:
            return open_to_all[name](asked)
        if asked.headers.get("authorization", "").removeprefix("Bearer ") not in self._tokens:
            return bluesky_error(400, "ExpiredToken")
        signed = {
            "com.atproto.server.getSession": lambda _: answer({"did": self.did, "handle": self.handle}),
            "com.atproto.server.getServiceAuth": self._service_auth,
            "app.bsky.feed.getPostThread": self._post_thread,
            "com.atproto.repo.uploadBlob": self._upload_blob,
            "com.atproto.repo.createRecord": self._create,
            "com.atproto.repo.getRecord": self._get,
            "com.atproto.repo.deleteRecord": self._delete,
        }
        route = signed.get(name)
        return bluesky_error(404, "MethodNotImplemented") if route is None else route(asked)

    def _resolve(self, asked: Asked) -> Reply:
        if asked.query.get("handle") != self.handle:
            return bluesky_error(400, "HandleNotFound")
        return answer({"did": self.did})

    def _sign_in(self, asked: Asked) -> Reply:
        told = json.loads(asked.body)
        if told.get("identifier") != self.did or told.get("password") != self.settings["BLUESKY_APP_PASSWORD"]:
            return bluesky_error(401, "AuthenticationRequired")
        token = f"access-token-hush-{uuid4().hex}"
        self._tokens.add(token)
        return answer(
            {
                "accessJwt": token,
                "refreshJwt": "refresh-token-hush",
                "did": self.did,
                "handle": self.handle,
                "emailConfirmed": self.email_confirmed,
                "active": True,
            }
        )

    def _service_auth(self, asked: Asked) -> Reply:
        aud, lxm = asked.query["aud"], asked.query["lxm"]
        assert int(asked.query["exp"]) > 0
        token = f"service-token-hush-{uuid4().hex}"
        self._service_tokens[token] = (aud, lxm)
        return answer({"token": token})

    def _upload_video(self, asked: Asked) -> Reply:
        token = asked.headers.get("authorization", "").removeprefix("Bearer ")
        pds = self.pds.removeprefix("https://")
        if self._service_tokens.get(token) != (f"did:web:{pds}", "com.atproto.repo.uploadBlob"):
            return bluesky_error(401, "AuthenticationRequired")
        assert asked.query["did"] == self.did and asked.query["name"].endswith(".mp4")
        assert asked.headers["content-type"] == "video/mp4" and asked.body.startswith(MP4[:12])
        job = uuid4().hex
        self.jobs[job] = {"content": asked.body, "looks": self.looks_until_ready, "fails": self.job_fails}
        return answer({"jobId": job, "did": self.did, "state": "JOB_STATE_CREATED"})

    def _blob(self, content: bytes, kind: str) -> dict[str, Any]:
        link = "bafkrei" + uuid4().hex
        self.blobs[link] = content
        return {"$type": "blob", "ref": {"$link": link}, "mimeType": kind, "size": len(content)}

    def _job(self, asked: Asked) -> Reply:
        job = self.jobs.get(asked.query["jobId"])
        if job is None:
            return bluesky_error(400, "InvalidRequest")
        told: dict[str, Any] = {"jobId": asked.query["jobId"], "did": self.did}
        if job["looks"]:
            job["looks"] -= 1
            told["state"] = "JOB_STATE_ENCODING"
        elif job["fails"]:
            told.update(state="JOB_STATE_FAILED", failureCode=job["fails"])
        else:
            job.setdefault("blob", self._blob(job["content"], "video/mp4"))
            told.update(state="JOB_STATE_COMPLETED", blob=job["blob"])
        return answer({"jobStatus": told})

    def _upload_blob(self, asked: Asked) -> Reply:
        kind = asked.headers["content-type"]
        assert kind != "image/jpeg" or asked.body.startswith(b"\xff\xd8\xff")
        return answer({"blob": self._blob(asked.body, kind)})

    def _create(self, asked: Asked) -> Reply:
        told = json.loads(asked.body)
        rkey, record = told["rkey"], told["record"]
        assert told["repo"] == self.did and told["collection"] == _COLLECTION and _TID.fullmatch(rkey)
        assert record["$type"] == _COLLECTION and record["createdAt"].endswith("Z")
        text = record["text"]
        if len(text.encode()) > 3_000:
            return bluesky_error(400, "InvalidRequest")
        for facet in record.get("facets", []):
            start, end = facet["index"]["byteStart"], facet["index"]["byteEnd"]
            assert 0 <= start < end <= len(text.encode())
            text.encode()[start:end].decode()  # a facet never cuts a character in two
        embed = record.get("embed")
        assert embed or text.strip(), "a post without a video has words"
        if graphemes(text) > 300:
            return bluesky_error(400, "InvalidRequest")
        for answered in (record["reply"]["root"], record["reply"]["parent"]) if "reply" in record else ():
            # The real one takes any reference. One that leads nowhere would make a post that hangs under nothing.
            assert self._view(answered["uri"]) is not None and answered == self.ref(answered["uri"])
        used = self._used_by(embed) if embed else []
        if any(blob["ref"]["$link"] not in self.blobs for blob in used):
            return bluesky_error(400, "BlobNotFound")
        if rkey in self.records:
            return bluesky_error(400, "InvalidSwap")
        self.records[rkey] = record
        return answer(self.ref(self.uri(rkey)))

    @staticmethod
    def _used_by(embed: dict[str, Any]) -> list[dict[str, Any]]:
        """The files that a record names, which has to be as the lexicons of `embed/video` and `embed/images` say."""
        if embed["$type"] == "app.bsky.embed.video":
            return [embed["video"], *(caption["file"] for caption in embed.get("captions", []))]
        assert embed["$type"] == "app.bsky.embed.images" and embed.keys() == {"$type", "images"}
        assert 1 <= len(embed["images"]) <= 4
        for image in embed["images"]:
            assert image.keys() == {"image", "alt", "aspectRatio"} and isinstance(image["alt"], str)
            assert image["image"]["mimeType"].startswith("image/") and image["image"]["size"] <= 2_000_000
            assert all(isinstance(image["aspectRatio"][side], int) for side in ("width", "height"))
        return [image["image"] for image in embed["images"]]

    def _get(self, asked: Asked) -> Reply:
        record = self.records.get(asked.query["rkey"])
        if asked.query["repo"] != self.did or record is None:
            return bluesky_error(400, "RecordNotFound")
        return answer({**self.ref(self.uri(asked.query["rkey"])), "value": record})

    def _delete(self, asked: Asked) -> Reply:
        told = json.loads(asked.body)
        if not self.keep_deleted and told["rkey"] not in self.stays:
            self.records.pop(told["rkey"], None)
        return answer({})

    def _posts(self, asked: Asked) -> Reply:
        uri = asked.query["uris"]
        view = self._view(uri)
        return answer({"posts": [] if view is None else [{**view, **self.counts}]})
