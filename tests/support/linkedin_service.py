"""A stand-in for LinkedIn's versioned API, written from learn.microsoft.com/linkedin as read on 2026-12-25 and 26: the pages
on the Posts API, the post schema, the Videos API, the Documents API, the little text format, versioning, OpenID userinfo and
organization lookup."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import quote, unquote
from uuid import uuid4

from tests.support.place_services import Asked, Reply, StandIn, _multipart, _payload, answer

VERSION = "202611"
_RESERVED = r"\|{}@[]()<>#*_~"


def linkedin_error(status: int, code: str, message: str = "") -> Reply:
    return answer({"status": status, "code": code, "message": message or f"A message about {code}"}, status)


def plain(commentary: str) -> str:
    """What a reader sees. Raises AssertionError for a reserved character that is not escaped."""
    text = re.sub(r"\{hashtag\|\\#\|((?:\\.|[^\\}])*)\}", r"\\#\1", commentary)
    left = re.sub(r"\\(.)", lambda found: "" if found[1] in _RESERVED else found[0], text)
    assert not set(left) & set(_RESERVED), "a reserved character of the little format was not escaped"
    return re.sub(r"\\(.)", r"\1", text)


class LinkedInStandIn(StandIn):
    settings = {"LINKEDIN_TOKEN": "linkedin-token-hush", "LINKEDIN_AUTHOR": "urn:li:person:abc123"}

    def __init__(self) -> None:
        super().__init__()
        self.member = "abc123"
        self.administers = {"5515715"}
        self.expired = False
        self.readable = True  # a member's posts can only be read with a right that few apps get
        self.keep_deleted = False
        self.part_bytes = 4 * 1024 * 1024
        self.looks_until_ready = 0
        self.broken_video = False
        self.videos: dict[str, dict[str, Any]] = {}
        self.documents: dict[str, dict[str, Any]] = {}
        self.posts: dict[str, dict[str, Any]] = {}
        self._number = 7_000_000

    def add_post(
        self, text: str, *, author: str = "urn:li:person:abc123", video: str | None = "urn:li:video:other"
    ) -> str:
        """A post that somebody else, or the owner by hand, put there. Without a video it is words alone."""
        content = {} if video is None else {"media": {"id": video}}
        return self._new_post({"author": author, "commentary": text, "content": content})

    def _new_post(self, told: dict[str, Any]) -> str:
        self._number += 1
        urn = f"urn:li:share:{self._number}"
        self.posts[urn] = {
            **told,
            "id": urn,
            "visibility": "PUBLIC",
            "lifecycleState": "PUBLISHED",
            "createdAt": int(self.now.timestamp() * 1000),
        }
        return urn

    def reply(self, asked: Asked) -> Reply:
        if asked.path.startswith("/dms-uploads/") and asked.path.endswith("/ads-uploadedDocument/0"):
            return self._upload_document(asked)
        if asked.path.startswith(("/dms-uploads/", "/dms-mpf-uploads/")):
            return self._upload(asked)
        if asked.headers.get("authorization") != "Bearer " + self.settings["LINKEDIN_TOKEN"] or self.expired:
            return linkedin_error(401, "EMPTY_ACCESS_TOKEN")
        if asked.path == "/v2/userinfo":
            return answer({"sub": self.member, "name": "Sky Facts"})
        assert asked.headers.get("linkedin-version") == VERSION
        assert asked.headers.get("x-restli-protocol-version") == "2.0.0"
        if asked.path.startswith("/rest/organizations/"):
            number = asked.path.rpartition("/")[2]
            if number not in self.administers:
                return linkedin_error(403, "ACCESS_DENIED")
            return answer({"id": int(number), "localizedName": "Sky Facts"})
        if asked.path == "/rest/videos":
            return self._start(asked) if asked.query["action"] == "initializeUpload" else self._finalize(asked)
        if asked.path.startswith("/rest/videos/"):
            return self._video(unquote(asked.path.rpartition("/")[2]))
        if asked.path == "/rest/documents":
            return self._start_document(asked)
        if asked.path.startswith("/rest/documents/"):
            return self._document(unquote(asked.path.rpartition("/")[2]))
        if asked.path == "/rest/posts":
            return self._post(asked) if asked.method == "POST" else self._find(asked)
        if asked.path.startswith("/rest/posts/"):
            assert ":" not in asked.path, "a URN in a path is encoded"
            return self._one(asked, unquote(asked.path.rpartition("/")[2]))
        return linkedin_error(404, "NOT_FOUND")

    def _start(self, asked: Asked) -> Reply:
        told = json.loads(asked.body)["initializeUploadRequest"]
        assert set(told) == {"owner", "fileSizeBytes", "uploadCaptions", "uploadThumbnail"}
        number = uuid4().hex[:12]
        video = f"urn:li:video:{number}"
        size = told["fileSizeBytes"]
        parts = [(first, min(first + self.part_bytes, size) - 1) for first in range(0, size, self.part_bytes)]
        self.videos[video] = {
            "owner": told["owner"],
            "size": size,
            "parts": parts,
            "received": {},
            "captions": None,
            "thumbnail": None,
            "status": "WAITING_UPLOAD",
            "looks_left": 0,
        }
        value: dict[str, Any] = {
            "video": video,
            "uploadToken": "",
            "uploadInstructions": [
                {"uploadUrl": f"{self.url}/dms-uploads/{number}/{index}?sau=upload-hush", "firstByte": a, "lastByte": b}
                for index, (a, b) in enumerate(parts)
            ],
        }
        if told["uploadCaptions"]:
            value["captionsUploadUrl"] = f"{self.url}/dms-mpf-uploads/{number}/captions?ut=upload-hush"
        if told["uploadThumbnail"]:
            value["thumbnailUploadUrl"] = f"{self.url}/dms-uploads/{number}/thumbnail?ut=upload-hush"
        return answer({"value": value})

    def _upload(self, asked: Asked) -> Reply:
        _, _, number, what = asked.path.split("/")
        video = self.videos[f"urn:li:video:{number}"]
        if what == "captions":
            parts = {str(part.get_param("name", header="content-disposition")): part for part in _multipart(asked)}
            video["captions"] = (json.loads(_payload(parts["metadata"])), _payload(parts["file"]).decode())
            return Reply(201)
        if what == "thumbnail":
            assert asked.headers["media-type-family"] == "STILLIMAGE"
            video["thumbnail"] = asked.body
            return Reply(201)
        first, last = video["parts"][int(what)]
        assert asked.method == "PUT" and len(asked.body) == last - first + 1
        video["received"][int(what)] = asked.body
        return Reply(200, headers={"ETag": f"/ambry-video/signedId/{number}-{what}.bin"})

    def _finalize(self, asked: Asked) -> Reply:
        told = json.loads(asked.body)["finalizeUploadRequest"]
        video = self.videos[told["video"]]
        number = told["video"].rpartition(":")[2]
        expected = [f"/ambry-video/signedId/{number}-{index}.bin" for index in range(len(video["parts"]))]
        if told["uploadedPartIds"] != expected or len(video["received"]) != len(video["parts"]):
            return linkedin_error(400, "MEDIA_ASSET_WAITING_UPLOAD")
        video["status"], video["looks_left"] = "PROCESSING", self.looks_until_ready
        return Reply(200)

    def _video(self, urn: str) -> Reply:
        video = self.videos.get(urn)
        if video is None:
            return linkedin_error(404, "NOT_FOUND")
        if video["status"] == "PROCESSING":
            if video["looks_left"]:
                video["looks_left"] -= 1
            else:
                video["status"] = "PROCESSING_FAILED" if self.broken_video else "AVAILABLE"
        return answer({"id": urn, "status": video["status"], "owner": video["owner"]})

    def _start_document(self, asked: Asked) -> Reply:
        assert (asked.method, asked.query) == ("POST", {"action": "initializeUpload"})
        told = json.loads(asked.body)["initializeUploadRequest"]
        assert set(told) == {"owner"}
        number = uuid4().hex[:12]
        document = f"urn:li:document:{number}"
        self.documents[document] = {**told, "status": "WAITING_UPLOAD", "looks_left": 0, "content": b""}
        address = f"{self.url}/dms-uploads/{number}/ads-uploadedDocument/0?ut=upload-hush"
        return answer({"value": {"uploadUrlExpiresAt": 1650567510704, "uploadUrl": address, "document": document}})

    def _upload_document(self, asked: Asked) -> Reply:
        """The page's example sends the token here, as it does not for a video."""
        if asked.headers.get("authorization") != "Bearer " + self.settings["LINKEDIN_TOKEN"]:
            return Reply(401)
        assert asked.method == "PUT" and asked.body.startswith(b"%PDF-")
        document = self.documents[f"urn:li:document:{asked.path.split('/')[2]}"]
        document |= {"content": asked.body, "status": "PROCESSING", "looks_left": self.looks_until_ready}
        return Reply(201)

    def _document(self, urn: str) -> Reply:
        document = self.documents.get(urn)
        if document is None:
            return linkedin_error(404, "NOT_FOUND")
        if document["status"] == "PROCESSING":
            if document["looks_left"]:
                document["looks_left"] -= 1
            else:
                document["status"] = "PROCESSING_FAILED" if self.broken_video else "AVAILABLE"
        return answer({"id": urn, "status": document["status"], "owner": document["owner"]})

    def _post(self, asked: Asked) -> Reply:
        told = json.loads(asked.body)
        assert told["visibility"] == "PUBLIC" and told["lifecycleState"] == "PUBLISHED"
        assert told["distribution"]["feedDistribution"] == "MAIN_FEED"
        # "Optional content indicates a post with only commentary."
        media = told.get("content", {}).get("media")
        if media is not None:
            assert set(media) == {"title", "id"} and media["title"]
        if media is not None and {**self.videos, **self.documents}[media["id"]]["status"] != "AVAILABLE":
            return linkedin_error(400, "MEDIA_ASSET_PROCESSING_FAILED")
        if not plain(told["commentary"]).strip():
            return linkedin_error(400, "INVALID_VALUE_BLANK_FIELD")
        if len(told["commentary"].encode("utf-16-le")) // 2 > 3000:
            return linkedin_error(400, "FIELD_LENGTH_TOO_LONG")
        return Reply(201, headers={"x-restli-id": self._new_post(told)})

    def _find(self, asked: Asked) -> Reply:
        assert asked.query["q"] == "author" and int(asked.query["count"]) <= 100
        if not self.readable:
            return linkedin_error(403, "ACCESS_DENIED")
        own = [post for post in self.posts.values() if post["author"] == asked.query["author"]]
        return answer({"elements": list(reversed(own))})

    def _one(self, asked: Asked, urn: str) -> Reply:
        if asked.method == "DELETE":
            if not self.keep_deleted:
                self.posts.pop(urn, None)
            return Reply(204)
        if not self.readable:
            return linkedin_error(403, "ACCESS_DENIED")
        found = self.posts.get(urn)
        # Readers see only what is published; the author sees the rest too.
        author = asked.query.get("viewContext") == "AUTHOR"
        if found is None or (found["lifecycleState"] != "PUBLISHED" and not author):
            return linkedin_error(404, "NOT_FOUND")
        return answer(found)

    def address(self, urn: str) -> str:
        return f"https://www.linkedin.com/feed/update/{quote(urn, safe=':')}/"
