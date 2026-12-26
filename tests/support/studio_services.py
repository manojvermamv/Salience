"""Stand-ins for the services the studio's tools talk to: small web servers on this machine.

Each one is written from the service's official documentation, checks requests as strictly as that says, and records
what it was asked, so a test can count what a tool would have started or paid for.
"""

from __future__ import annotations

import base64
import io
import json
import re
import threading
import wave
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from email import message_from_bytes
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import TracebackType
from typing import Any, Self
from urllib.parse import parse_qs, unquote, urlsplit
from uuid import uuid4

from jsonschema import Draft202012Validator


@dataclass(frozen=True)
class Asked:
    method: str
    path: str  # decoded, without the query
    query: dict[str, str]
    headers: dict[str, str]  # names in lower case
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body)


@dataclass(frozen=True)
class Reply:
    status: int = 200
    body: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)
    stop_after: int | None = None  # close the connection after this many bytes of the body
    said_size: int | None = None  # the Content-Length of an answer to HEAD, which has no body
    says_size: bool = True  # whether the answer announces how long it is
    lost: bool = False  # close the connection without any answer, after the request was handled
    wait_seconds: float = 0.0


def json_reply(value: object, status: int = 200, headers: dict[str, str] | None = None) -> Reply:
    return Reply(status, json.dumps(value).encode(), {"Content-Type": "application/json", **(headers or {})})


def form_of(asked: Asked) -> tuple[dict[str, str], dict[str, tuple[str, bytes]]]:
    """The fields of a form and its files, each with its type. Every name may stand in it once."""
    kind = asked.headers["content-type"]
    assert kind.startswith("multipart/form-data; boundary="), kind
    whole = message_from_bytes(f"Content-Type: {kind}\r\n\r\n".encode() + asked.body)
    fields: dict[str, str] = {}
    files: dict[str, tuple[str, bytes]] = {}
    for part in whole.get_payload():
        assert isinstance(part, Message)
        name, content = str(part.get_param("name", header="content-disposition")), part.get_payload(decode=True)
        assert name not in fields and name not in files and isinstance(content, bytes)
        if part.get_filename() is None:
            fields[name] = content.decode()
        else:
            files[name] = (part.get_content_type(), content)
    return fields, files


def seconds_in(sound: bytes) -> float:
    with wave.open(io.BytesIO(sound)) as file:
        return file.getnframes() / file.getframerate()


class StandIn:
    """A web server that lives for one test. `instead` replaces the answer to the next request it accepts."""

    def __init__(self) -> None:
        self.asked: list[Asked] = []
        self.most_at_once = 0
        self._running = 0
        self._counting = threading.Lock()
        self._always: tuple[Reply, str, bool] | None = None
        self._instead: list[tuple[Callable[[Asked], bool], Callable[[Asked], Reply]]] = []
        self._over = threading.Event()
        stand_in = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _handle(self) -> None:
                parts = urlsplit(self.path)
                asked = Asked(
                    method=self.command,
                    path=unquote(parts.path),
                    query={name: values[0] for name, values in parse_qs(parts.query, keep_blank_values=True).items()},
                    headers={name.lower(): value for name, value in self.headers.items()},
                    body=self.rfile.read(int(self.headers.get("Content-Length") or 0)),
                )
                with stand_in._counting:
                    stand_in.asked.append(asked)
                    stand_in._running += 1
                    stand_in.most_at_once = max(stand_in.most_at_once, stand_in._running)
                try:
                    self._send(stand_in._reply_to(asked))
                finally:
                    with stand_in._counting:
                        stand_in._running -= 1

            def _send(self, reply: Reply) -> None:
                stand_in._over.wait(reply.wait_seconds)
                if reply.lost:
                    self.close_connection = True
                    return
                self.send_response(reply.status)
                for name, value in reply.headers.items():
                    self.send_header(name, value)
                size = len(reply.body) if reply.said_size is None else reply.said_size
                if reply.says_size:
                    self.send_header("Content-Length", str(size))
                else:
                    self.close_connection = True
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(reply.body[: reply.stop_after])
                if reply.stop_after is not None:
                    self.close_connection = True

            do_GET = do_POST = do_PUT = do_HEAD = do_DELETE = _handle

            def log_message(self, format: str, *args: object) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, args=(0.02,), daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        self._over.set()
        self._server.shutdown()
        self._server.server_close()

    def instead(
        self,
        reply: Reply,
        *,
        method: str = "",
        path: str = "",
        words: str = "",
        header: str = "",
        after_handling: bool = False,
    ) -> None:
        """Give `reply` to the next request with this method, this part of a path, these words in its query and this
        header. With `after_handling` the request takes effect first, as when a service does the work and its answer
        is lost."""

        def fits(asked: Asked) -> bool:
            asks_for = "\n".join(asked.query.values())
            return (
                (not method or asked.method == method)
                and path in asked.path
                and words in asks_for
                and (not header or header in asked.headers)
            )

        def give(asked: Asked) -> Reply:
            if after_handling:
                self.answer(asked)
            return reply

        self._instead.append((fits, give))

    @contextmanager
    def always(self, reply: Reply, *, only: str = "", after_handling: bool = False) -> Iterator[None]:
        """Give `reply` to every request in the meantime, or only to those that start a job."""
        self._always = (reply, only, after_handling)
        try:
            yield
        finally:
            self._always = None

    def starts_a_job(self, asked: Asked) -> bool:
        return False

    def _reply_to(self, asked: Asked) -> Reply:
        if self._always is not None and (self._always[1] != "starts" or self.starts_a_job(asked)):
            reply, _, after_handling = self._always
            if after_handling:
                self.answer(asked)
            return reply
        for index, (fits, give) in enumerate(self._instead):
            if fits(asked):
                del self._instead[index]
                return give(asked)
        return self.answer(asked)

    def answer(self, asked: Asked) -> Reply:
        return Reply(404)

    def count(self, method: str, path: str = "") -> int:
        return sum(asked.method == method and path in asked.path for asked in self.asked)


# --- Free footage and music, answering with what the real services said on 2026-12-23

_DATA = Path(__file__).resolve().parents[1] / "fixtures" / "studio"
# The smallest thing that begins like a JPEG. Tools look at the first bytes only.
SMALL_PICTURE = b"\xff\xd8\xff\xe0" + b"\0" * 60


class Wikimedia(StandIn):
    """Wikimedia's listing and its file servers. `listings` maps kind and words to what a search finds."""

    def __init__(self) -> None:
        super().__init__()
        self.listings: dict[str, dict[str, Any]] = json.loads((_DATA / "wikimedia.json").read_text("utf-8"))
        self.files: dict[str, bytes] = {}  # by the end of their path; any other file is missing
        self.given = 0  # how many files were handed out
        self.pictures = True

    def page(self, kind: str, words: str, start: str) -> dict[str, Any]:
        """One found file, to be changed by a test before the tool asks."""
        pages = self.listings[kind][words]["query"]["pages"]
        found: dict[str, Any] = next(page for page in pages if page["title"].startswith("File:" + start))
        return found

    def answer(self, asked: Asked) -> Reply:
        if asked.path == "/w/api.php":
            return self._list(asked.query)
        if "/thumb/" in asked.path:
            return Reply(200, SMALL_PICTURE, {"Content-Type": "image/jpeg"}) if self.pictures else Reply(404)
        for end, content in self.files.items():
            if asked.path.endswith(end):
                self.given += 1
                return Reply(200, content, {"Content-Type": "application/octet-stream"})
        return Reply(404)

    def _list(self, query: dict[str, str]) -> Reply:
        assert (query["action"], query["format"]) == ("query", "json")
        if "generator" not in query:
            return json_reply({"batchcomplete": True})
        assert (query["generator"], query["gsrnamespace"]) == ("search", "6")
        assert query["prop"] in ("imageinfo", "videoinfo")
        words, _, kind = query["gsrsearch"].partition(" filetype:")
        listing = self.listings[kind].get(words, {"batchcomplete": True})
        text = json.dumps(listing)
        for host in ("upload.wikimedia.org", "thumb.wikimedia.org"):
            text = text.replace("https://" + host, self.url)
        return Reply(200, text.encode(), {"Content-Type": "application/json; charset=utf-8"})


class Nasa(StandIn):
    """NASA's image and video library: search, the files of an item, their data and the files themselves."""

    def __init__(self) -> None:
        super().__init__()
        data = json.loads((_DATA / "nasa.json").read_text("utf-8"))
        self.searches: dict[str, Any] = data["search"]
        self.assets: dict[str, Any] = data["asset"]
        self.metadata: dict[str, dict[str, Any]] = data["metadata"]
        self.bytes: dict[str, int | None] = data["bytes"]  # what each file's size is said to be
        self.files: dict[str, bytes] = {}  # by path
        self.given = 0  # how many of them were handed out

    def item(self, words: str, title: str) -> dict[str, Any]:
        items = self.searches[words]["collection"]["items"]
        found: dict[str, Any] = next(item["data"][0] for item in items if item["data"][0]["title"].startswith(title))
        return found

    def answer(self, asked: Asked) -> Reply:
        if asked.path == "/search":
            assert asked.query["media_type"] == "video"
            nothing = {"collection": {"items": [], "metadata": {"total_hits": 0}}}
            return self._listing(self.searches.get(asked.query["q"], nothing))
        if asked.path.startswith("/asset/"):
            asset = self.assets.get(asked.path.removeprefix("/asset/"))
            return Reply(404) if asset is None else self._listing(asset)
        if asked.path.endswith("/metadata.json"):
            return self._listing(self.metadata[asked.path.split("/")[2]])
        if asked.path.endswith(".jpg"):
            return Reply(200, SMALL_PICTURE, {"Content-Type": "image/jpeg"})
        if asked.path in self.files:
            self.given += asked.method == "GET"
            return Reply(200, self.files[asked.path], {"Content-Type": "video/mp4"})
        if asked.method == "HEAD" and self.bytes.get(asked.path) is not None:
            return Reply(200, said_size=self.bytes[asked.path])
        return Reply(404)

    def _listing(self, value: object) -> Reply:
        text = json.dumps(value)
        for scheme in ("http", "https"):
            text = text.replace(scheme + "://images-assets.nasa.gov", self.url)
        return Reply(200, text.encode(), {"Content-Type": "application/json"})


class Pictures(StandIn):
    """NASA's library as it finds pictures, WordPress's directory of photographs and Openverse, on one server, with the
    files of them all. The answers are those of 2026-12-25, with fewer finds."""

    def __init__(self) -> None:
        super().__init__()
        data = json.loads((_DATA / "pictures.json").read_text("utf-8"))
        self.nasa: dict[str, Any] = data["nasa"]  # by the words that were searched for
        self.wordpress: dict[str, list[dict[str, Any]]] = data["wordpress"]
        self.openverse: dict[str, Any] = data["openverse"]
        self.metadata: dict[str, dict[str, Any]] = {}  # by NASA's id, where it says more than the search did
        self.file = b""  # what every original is
        self.refused: set[str] = set()  # ends of originals that are not given out
        self.given = 0

    def find(self, words: str, title: str) -> dict[str, Any]:
        """One of Openverse's finds, to be changed by a test before the tool asks."""
        found: dict[str, Any] = next(one for one in self.openverse[words]["results"] if title in one["title"])
        return found

    def searches(self) -> list[str]:
        return [asked.query["q"] for asked in self.asked if asked.path == "/v1/images/"]

    def answer(self, asked: Asked) -> Reply:
        if asked.path == "/search":
            assert asked.query["media_type"] == "image"
            return self._listing(self.nasa.get(asked.query["q"], {"collection": {"items": []}}))
        if asked.path == "/photos/wp-json/wp/v2/photos":
            assert asked.query.get("_embed") in (None, "author,wp:featuredmedia")
            return self._listing(self.wordpress.get(asked.query["search"], []))
        if asked.path == "/v1/images/stats/":
            return json_reply([])
        if asked.path == "/v1/images/":
            assert set(asked.query["license"].split(",")) == {"pdm", "cc0", "by"}
            assert asked.query["excluded_source"] == "rawpixel"  # its files are small copies, with no author named
            assert int(asked.query["page_size"]) <= 20, "more needs an account"
            return self._listing(self.openverse.get(asked.query["q"], {"results": []}))
        if asked.path.endswith("/metadata.json"):
            return json_reply(self.metadata.get(asked.path.split("/")[2], {}))
        if asked.path.endswith(tuple(self.refused)):
            return Reply(403, b"Please set a user-agent with contact details.")
        if asked.path.endswith(("/thumb/", "~small.jpg", "~thumb.jpg")) or re.search("/500px-|-768x", asked.path):
            return Reply(200, SMALL_PICTURE, {"Content-Type": "image/jpeg"})
        if asked.path.endswith((".jpg", ".png")):
            self.given += asked.method == "GET"
            return Reply(200, self.file, {"Content-Type": "image/jpeg"})
        return Reply(404)

    def _listing(self, value: object) -> Reply:
        text = json.dumps(value)
        for host in ("images-assets.nasa.gov", "api.openverse.org", "upload.wikimedia.org", "live.staticflickr.com", "cdn.stocksnap.io", "pd.w.org"):
            text = text.replace("https://" + host, self.url)
        return Reply(200, text.encode(), {"Content-Type": "application/json"})


# --- Higgsfield, from https://docs.higgsfield.ai/docs (read 2026-12-23): requests, idempotency, errors, rate limits,
# billing, file uploads, cancelling, and the three pages of Seedance 2.5


def _fields(required: list[str], **more: dict[str, Any]) -> dict[str, Any]:
    """The input schema of one Seedance 2.5 endpoint, as its page gives it."""
    return {
        "type": "object",
        "required": required,
        "additionalProperties": False,
        "properties": {
            "prompt": {"type": "string", "minLength": 1},
            "duration": {"type": "integer", "minimum": 4, "maximum": 30},
            "resolution": {"enum": ["480p", "720p", "1080p"]},
            "bitrate_mode": {"enum": ["standard", "high"]},
            "generate_audio": {"type": "boolean"},
            **more,
        },
    }


_ADDRESS = {"type": "string", "pattern": "^https?://"}
_SHAPE = {"enum": ["16:9", "4:3", "1:1", "3:4", "9:16", "21:9"]}
_SEEDANCE = "/bytedance/seedance-2.5/"
_HIGGSFIELD_MODELS = {
    _SEEDANCE + "text-to-video": _fields(["prompt"], aspect_ratio=_SHAPE, output_format={"enum": ["mp4", "mov"]}),
    _SEEDANCE + "image-to-video": _fields(["image_url"], image_url=_ADDRESS, end_image_url=_ADDRESS),
    _SEEDANCE + "reference-to-video": _fields(
        ["image_urls"],  # or videos or sounds, which no tool here sends
        aspect_ratio=_SHAPE,
        image_urls={"type": "array", "items": _ADDRESS, "minItems": 1, "maxItems": 30},
    ),
}


@dataclass
class HiggsfieldJob:
    path: str
    body: Any
    status: str = "queued"
    file: str = "/cdn/clip.mp4"


class Higgsfield(StandIn):
    KEY_ID, KEY_SECRET = "key-id-4711", "key-secret-0815"

    def __init__(self) -> None:
        super().__init__()
        self.jobs: dict[str, HiggsfieldJob] = {}  # by request id; each one is a clip somebody pays for
        self.keys: dict[str, str] = {}
        self.uploads: dict[str, bytes] = {}
        self.usd: str | None = None  # what every estimate says, or None to work it out
        self.clip = b""
        self.files_at = ""  # where uploads and finished clips are, when not here
        self.links_at = ""  # where the addresses of a job lead, when not here

    def starts_a_job(self, asked: Asked) -> bool:
        return "idempotency-key" in asked.headers

    def starts(self) -> int:
        return sum(self.starts_a_job(asked) for asked in self.asked)

    def move(self, status: str, only: str | None = None) -> None:
        """Every job, or only one, goes on to `status`. One that was cancelled stays so."""
        for name, job in self.jobs.items():
            if only in (None, name) and job.status != "canceled":
                job.status = status

    def answer(self, asked: Asked) -> Reply:
        with_key = asked.headers.get("authorization") == f"Key {self.KEY_ID}:{self.KEY_SECRET}"
        if asked.path.startswith(("/storage/", "/cdn/")):
            assert "authorization" not in asked.headers, "a key was sent to a file server"
            return self._file(asked)
        if not with_key:
            return json_reply({"detail": "Invalid credentials"}, 401)
        if asked.path == "/files/generate-upload-url":
            return self._upload_address(asked.json())
        if asked.path.startswith("/requests/"):
            return self._job(asked)
        estimate = asked.path.startswith("/estimate/")
        path = asked.path.removeprefix("/estimate")
        if asked.method != "POST" or path not in _HIGGSFIELD_MODELS:
            return json_reply({"detail": "Not Found"}, 404)
        body = asked.json()
        problems = [error.message for error in Draft202012Validator(_HIGGSFIELD_MODELS[path]).iter_errors(body)]
        if problems:
            return json_reply({"detail": [{"msg": problem} for problem in problems]}, 422)
        if estimate:
            rate = {"480p": 0.05, "720p": 0.1, "1080p": 0.25}[body.get("resolution", "720p")]
            return json_reply({"usd": self.usd if self.usd is not None else f"{rate * body.get('duration', 5):.3f}"})
        return self._start(path, body, asked.headers.get("idempotency-key"))

    def _start(self, path: str, body: object, key: str | None) -> Reply:
        if key is not None and not re.fullmatch(r"[\x21-\x7e]{1,255}", key):
            return json_reply({"detail": "Invalid Idempotency-Key"}, 422)
        name = self.keys.get(key or "")
        if name is None:
            name = str(uuid4())
            self.jobs[name] = HiggsfieldJob(path, body)
            if key is not None:
                self.keys[key] = name
        elif (self.jobs[name].path, self.jobs[name].body) != (path, body):
            detail = "Idempotency-Key was already used with different request parameters"
            return json_reply({"detail": detail}, 422)
        job = f"{self.links_at or self.url}/requests/{name}"
        links = {"status_url": f"{job}/status", "cancel_url": f"{job}/cancel"}
        return json_reply({"status": "queued", "request_id": name, **links, "expires_after": 604800})

    def _job(self, asked: Asked) -> Reply:
        _, _, name, what = asked.path.split("/")
        job = self.jobs.get(name)
        if job is None:
            return json_reply({"detail": "Request not found"}, 404)
        if (asked.method, what) == ("POST", "cancel"):
            if job.status != "queued":
                return json_reply({"detail": "Request can no longer be canceled"}, 400)
            job.status = "canceled"
            return Reply(202)
        assert (asked.method, what) == ("GET", "status")
        state: dict[str, Any] = {"status": job.status, "request_id": name}
        if job.status == "completed":
            state |= {"video": {"url": (self.files_at or self.url) + job.file}}
        if job.status == "failed":
            state |= {"error": "Generation failed"}
        return json_reply(state)

    def _upload_address(self, wanted: dict[str, str]) -> Reply:
        assert wanted["content_type"] in ("image/jpeg", "image/png", "image/webp", "image/gif")
        name = f"/storage/{len(self.uploads)}-{uuid4().hex[:6]}"
        self.uploads[name] = b""
        where = self.files_at or self.url
        headers = {"Content-Type": wanted["content_type"], "x-amz-tagging": "retention=temporary"}
        signed = where + name + "?X-Amz-Signature=signed-part"
        return json_reply(
            {"public_url": where + name, "upload_url": signed, "upload_headers": headers, **wanted},
        )

    def _file(self, asked: Asked) -> Reply:
        if asked.method == "PUT":
            if asked.query.get("X-Amz-Signature") != "signed-part" or "x-amz-tagging" not in asked.headers:
                return Reply(403)
            self.uploads[asked.path] = asked.body
            return Reply(200)
        return Reply(200, self.clip, {"Content-Type": "video/mp4"}) if self.clip else Reply(404)


# --- ElevenLabs, from https://elevenlabs.io/docs (read 2026-12-23, and 2026-12-26 for v4): speech with timing, compose music, get voice, list
# models, errors, authentication


class ElevenLabs(StandIn):
    KEY = "sk_el_secret_2718"
    # One of the service's lasting voices. The docs keep these in the Voice Library, where only professional copies are.
    LIBRARY_NARRATOR = "WQP7cQUF5aAS6Axh5yaa"

    def __init__(self) -> None:
        super().__init__()
        shared = {"status": "copied", "rate": None, "fiat_rate": None, "category": "professional"}
        self.voices: dict[str, dict[str, Any]] = {
            self.LIBRARY_NARRATOR: {
                "name": "Elara - Crisp Pro Narrator",
                "category": "professional",
                "is_owner": False,
                "sharing": shared,
            },
            "OwnDesign1": {"name": "Our narrator", "category": "generated", "is_owner": True, "sharing": None},
            "Copied1": {"category": "cloned", "is_owner": True},
            "Studio1": {"category": "high_quality", "is_owner": True},  # a professional copy of studio quality
            "Library1": {"category": "professional", "is_owner": False, "sharing": shared},
            "Colleague1": {"category": "professional", "is_owner": False, "sharing": None},
            "TheirDesign1": {"category": "generated", "is_owner": False},
            "Taken1": {"category": "premade", "is_owner": False, "sharing": {"status": "copied"}},
            "Dressed1": {"category": "generated", "is_owner": True, "sharing": {"category": "cloned"}},
            "Unsaid1": {"name": "Nothing is said of this one"},
            "Odd1": {"category": "brand_new_kind", "is_owner": True},
        }
        self.paid: list[Any] = []  # the body of every request that made sound
        self.sound = b"ID3\x04" + b"\0" * 160_000  # ten seconds
        self.heard = "It welds a car."  # what its ear hears in every sound
        self.untimed = False  # whether the ear leaves out the time of a word

    def starts_a_job(self, asked: Asked) -> bool:
        return asked.method == "POST"

    def answer(self, asked: Asked) -> Reply:
        if asked.headers.get("xi-api-key") != self.KEY:
            return self._error(401, "authentication_error", "invalid_api_key")
        if (asked.method, asked.path) == ("GET", "/v1/models"):
            names = ("eleven_multilingual_v2", "eleven_v4")
            return json_reply([{"model_id": name, "can_do_text_to_speech": True} for name in names])
        if (asked.method, asked.path) == ("GET", "/v2/voices"):
            return self._list_voices(asked.query)
        if asked.method == "GET" and asked.path.startswith("/v1/voices/"):
            name = asked.path.removeprefix("/v1/voices/")
            if name not in self.voices:
                return self._error(404, "not_found", "voice_not_found")
            return json_reply({"voice_id": name, **self.voices[name]})
        if asked.method == "POST" and asked.path.endswith("/with-timestamps"):
            return self._speak(asked)
        if (asked.method, asked.path) == ("POST", "/v1/music"):
            return self._compose(asked)
        if (asked.method, asked.path) == ("POST", "/v1/speech-to-text"):
            return self._listen(asked)
        return self._error(404, "not_found", "not_found")

    def _list_voices(self, query: dict[str, str]) -> Reply:
        size = int(query.get("page_size", "10"))
        assert 0 < size <= 100
        first = int(query.get("next_page_token", "0"))
        every = [{"voice_id": name, **about} for name, about in self.voices.items()]
        more = first + size < len(every)
        page = {"voices": every[first : first + size], "has_more": more, "total_count": len(every)}
        return json_reply({**page, "next_page_token": str(first + size) if more else None})

    def _speak(self, asked: Asked) -> Reply:
        assert asked.path.split("/")[3] in self.voices
        assert asked.query["output_format"] == "mp3_44100_128"
        body = asked.json()
        allowed = {"text", "model_id", "voice_settings", "seed", "previous_text", "next_text", "language_code"}
        assert set(body) <= allowed and len(body["text"]) <= 10_000
        if body["model_id"] == "eleven_v4":
            assert "speed" not in body.get("voice_settings", {}), "v4 has no speed"
            assert re.fullmatch("[a-z]{2,3}", body["language_code"])
        else:
            assert "language_code" not in body, "this model takes none"
        assert 0.7 <= body.get("voice_settings", {}).get("speed", 1.0) <= 1.2
        self.paid.append(body)
        characters = list(body["text"])  # those of a tag as well, with times of their own
        alignment = {
            "characters": characters,
            "character_start_times_seconds": [round(number * 0.05, 3) for number in range(len(characters))],
            "character_end_times_seconds": [round(number * 0.05 + 0.05, 3) for number in range(len(characters))],
        }
        answer = {
            "audio_base64": base64.b64encode(self.sound).decode(),
            "alignment": alignment,
            "normalized_alignment": alignment,
        }
        return json_reply(answer, headers={"character-cost": str(len(characters)), "request-id": "r-1"})

    def _listen(self, asked: Asked) -> Reply:
        fields, files = form_of(asked)
        assert set(files) == {"file"} and set(fields) <= {
            "model_id", "language_code", "timestamps_granularity", "tag_audio_events", "diarize", "seed", "temperature",
        }  # fmt: skip
        assert fields["model_id"] == "scribe_v3" and fields["timestamps_granularity"] in ("word", "character")
        assert re.fullmatch("[a-z]{2,3}", fields["language_code"])
        assert all(fields.get(name, "false") in ("true", "false") for name in ("tag_audio_events", "diarize"))
        seconds = seconds_in(files["file"][1])
        assert seconds >= 0.1
        self.paid.append(fields)
        words: list[dict[str, Any]] = []
        for at, word in enumerate(self.heard.split()):
            if at:
                words.append({"text": " ", "type": "spacing", "start": at * 0.5 - 0.1, "end": at * 0.5, "logprob": 0})
            words.append({"text": word, "type": "word", "start": at * 0.5, "end": at * 0.5 + 0.4, "logprob": -0.1})
        words.append({"text": "(hum)", "type": "audio_event", "start": 9.0, "end": 9.5, "logprob": -0.1})
        if self.untimed:
            words[0]["start"] = None
        return json_reply({
            "language_code": fields["language_code"], "language_probability": 0.98, "text": self.heard, "words": words,
            "audio_duration_secs": seconds,
        })  # fmt: skip

    def _compose(self, asked: Asked) -> Reply:
        body = asked.json()
        assert set(body) == {"prompt", "music_length_ms", "model_id", "force_instrumental"}
        assert body["model_id"] in ("music_v2", "music_v2_5")  # v1 is about to be removed
        assert isinstance(body["music_length_ms"], int) and 3000 <= body["music_length_ms"] <= 600_000
        self.paid.append(body)
        return Reply(200, self.sound, {"Content-Type": "audio/mpeg", "song-id": "s-1"})

    @staticmethod
    def _error(status: int, kind: str, code: str) -> Reply:
        detail = {"type": kind, "code": code, "message": "Something in English.", "status": code, "request_id": "r-1"}
        return json_reply({"detail": detail}, status)


# --- Runway, from https://docs.dev.runwayml.com (read 2026-12-26): its API description, tasks, errors, task failures,
# outputs and prices. A task that was cancelled or deleted cannot be fetched again.

_SIZES = {
    "happywan": ["480:854", "1280:720", "960:960", "834:1112", "720:1280", "1920:1080", "1440:1440", "1248:1664", "1080:1920"],
    "kling_4_5": ["480:854", "1920:1080", "1440:1440", "1248:1664", "1080:1920"],
    "veo3.1_fast": ["1280:720", "720:1280", "1080:1920", "1920:1080"],
}
_DATA_PICTURE = {"type": "string", "pattern": "^data:image/(png|jpeg|webp);base64,"}
_SOUND = {
    "type": "object", "required": ["type", "uri"], "additionalProperties": False,
    "properties": {"type": {"const": "audio"}, "uri": {"type": "string", "pattern": "^data:audio/(wav|mpeg);base64,"}},
}  # fmt: skip


def _runway(model: str, required: list[str], words: int, **more: dict[str, Any]) -> dict[str, Any]:
    fields = {"model": {"const": model}, "promptText": {"type": "string", "minLength": 1, "maxLength": words}, **more}
    return {"type": "object", "required": ["model", *required], "additionalProperties": False, "properties": fields}


_FRAMES = {
    "type": "array", "minItems": 1, "maxItems": 2,
    "items": {
        "type": "object", "required": ["uri", "position"], "additionalProperties": False,
        "properties": {"uri": _DATA_PICTURE, "position": {"enum": ["first", "last"]}},
    },
}  # fmt: skip
_REFERENCES = {
    "type": "array", "maxItems": 50,
    "items": {"type": "object", "required": ["uri"], "additionalProperties": False, "properties": {"uri": _DATA_PICTURE}},
}  # fmt: skip
_RUNWAY_MODELS = {
    ("/v1/text_to_image", "gen4_image"): _runway("gen4_image", ["promptText", "ratio"], 1000, ratio={"enum": ["1080:1440", "1024:1024"]}),
    ("/v1/text_to_video", "happywan"): _runway(
        "happywan", ["promptText"], 25_000, audio={"type": "boolean"}, ratio={"enum": _SIZES["happywan"]},
        duration={"type": "integer", "minimum": 2, "maximum": 45}, references=_REFERENCES,
        referenceAudio={"type": "array", "maxItems": 10, "items": _SOUND},
    ),
    ("/v1/image_to_video", "happywan"): _runway(
        "happywan", ["promptImage", "promptText"], 25_000, audio={"type": "boolean"},
        ratio={"enum": [*_SIZES["happywan"], "auto_480p", "auto_720p", "auto_1080p"]},
        duration={"type": "integer", "minimum": 2, "maximum": 45}, promptImage=_FRAMES,
    ),
    ("/v1/text_to_video", "kling_4_5"): _runway(
        "kling_4_5", [], 52_000, ratio={"enum": _SIZES["kling_4_5"]}, duration={"type": "integer", "minimum": 3, "maximum": 45},
    ),
    ("/v1/image_to_video", "kling_4_5"): _runway(
        "kling_4_5", ["promptImage"], 52_000, ratio={"enum": ["auto_480p", "auto_1080p"]},
        duration={"type": "integer", "minimum": 3, "maximum": 45}, promptImage=_FRAMES,
    ),
    ("/v1/text_to_video", "veo3.1_fast"): _runway(
        "veo3.1_fast", ["promptText", "ratio"], 1000, ratio={"enum": _SIZES["veo3.1_fast"]}, audio={"type": "boolean"},
        duration={"enum": [4, 6, 8]}, seed={"type": "integer", "minimum": 0, "maximum": 4_294_967_295},
        negativePrompt={"type": "string", "minLength": 1, "maxLength": 1000},
    ),
}  # fmt: skip


@dataclass
class RunwayTask:
    path: str
    body: Any
    status: str = "PENDING"
    failure: str | None = None
    credits: int = 60
    file: str = "/cdn/clip.mp4"


class Runway(StandIn):
    KEY = "key_runway_secret_1618"

    def __init__(self) -> None:
        super().__init__()
        self.tasks: dict[str, RunwayTask] = {}  # each one is a clip somebody pays for
        self.gone: list[str] = []  # tasks that were cancelled or deleted
        self.credits = 5000
        self.clip = b""
        self.files_at = ""

    def starts_a_job(self, asked: Asked) -> bool:
        return asked.method == "POST"

    def move(self, status: str, only: str | None = None, failure: str | None = None) -> None:
        for name, task in self.tasks.items():
            if only in (None, name):
                task.status, task.failure = status, failure

    def answer(self, asked: Asked) -> Reply:
        if asked.path.startswith("/cdn/"):
            assert "authorization" not in asked.headers, "a key was sent to a file server"
            is_picture = self.clip and asked.path.endswith(".png")
            content = SMALL_PICTURE if is_picture else self.clip
            return Reply(200, content, {"Content-Type": "video/mp4"}) if content else Reply(404)
        assert asked.headers.get("x-runway-version") == "2024-11-06"
        if asked.headers.get("authorization") != f"Bearer {self.KEY}":
            return json_reply({"error": "The API key is not valid."}, 401)
        if (asked.method, asked.path) == ("GET", "/v1/organization"):
            return json_reply({"tier": {}, "creditBalance": self.credits, "usage": {}})
        if asked.path.startswith("/v1/tasks/"):
            return self._task(asked.method, asked.path.removeprefix("/v1/tasks/"))
        body = asked.json()
        shape = _RUNWAY_MODELS.get((asked.path, body.get("model")))
        if asked.method != "POST" or shape is None:
            return json_reply({"error": "Not found"}, 404)
        problems = [error.message for error in Draft202012Validator(shape).iter_errors(body)]
        if problems:
            return json_reply({"error": "Validation of body failed", "issues": problems}, 400)
        name = str(uuid4())
        self.tasks[name] = RunwayTask(asked.path, body)
        if asked.path == "/v1/text_to_image":
            self.tasks[name] = RunwayTask(asked.path, body, "SUCCEEDED", credits=8, file="/cdn/face.png")
        return json_reply({"id": name, "estimatedCost": {"credits": 100}})

    def _task(self, method: str, name: str) -> Reply:
        task = self.tasks.get(name)
        if task is None or name in self.gone:
            return json_reply({"error": "Task not found"}, 404)
        if method == "DELETE":
            self.gone.append(name)
            return Reply(204)
        state: dict[str, Any] = {"id": name, "createdAt": "2026-12-26T10:00:00Z", "status": task.status}
        if task.status == "SUCCEEDED":
            state |= {"output": [(self.files_at or self.url) + task.file], "cost": {"credits": task.credits}}
        if task.status == "FAILED":
            state |= {"failure": "Something in English.", "failureCode": task.failure, "cost": {"credits": task.credits}}
        return json_reply(state)


# --- Kling, from https://kling.ai/document-api (read 2026-12-26): authentication, error codes, concurrency, and the pages of
# each model with the ways to make a task and to ask for one. A task is found by Kling's number or by the one that was
# given with it, which has to be unique in the account.

_KLING_PICTURE = {"type": "string", "pattern": "^[A-Za-z0-9+/]+=*$"}  # its own pages forbid a prefix such as data:image/png
_KLING_WIDE = ["21:9", "16:9", "9:16", "1:1", "4:3", "3:4"]
_KLING_THREE = ["16:9", "9:16", "1:1"]


def _kling(kinds: list[str], seconds: int, lines: list[str], shapes: list[str] | None, most: int = 0, **more: Any) -> dict[str, Any]:
    """The body of one way to make a task. Without `kinds` it is words alone."""
    settings = {
        "resolution": {"enum": lines}, "duration": {"type": "integer", "minimum": 3, "maximum": seconds},
        **({"aspect_ratio": {"enum": shapes}} if shapes else {}), **more,
    }  # fmt: skip
    fields: dict[str, Any] = {
        "settings": {"type": "object", "additionalProperties": False, "properties": settings},
        "options": {
            "type": "object", "additionalProperties": False,
            "properties": {"external_task_id": {"type": "string", "minLength": 1}},
        },
    }  # fmt: skip
    if not kinds:
        fields["prompt"] = {"type": "string", "minLength": 1}
    else:
        words = {
            "type": "object", "required": ["type", "text"], "additionalProperties": False,
            "properties": {"type": {"const": "prompt"}, "text": {"type": "string", "minLength": 1}},
        }  # fmt: skip
        shown = {
            "type": "object", "required": ["type", "url"], "additionalProperties": False,
            "properties": {"type": {"enum": kinds}, "url": _KLING_PICTURE, "id": {"type": "string"}},
        }  # fmt: skip
        fields["contents"] = {"type": "array", "minItems": 2, "maxItems": most + 1, "items": {"oneOf": [words, shown]}}
    needed = ["contents" if kinds else "prompt"]
    return {"type": "object", "required": needed, "additionalProperties": False, "properties": fields}


_KLING_QUIET = {"audio": {"enum": ["native", "off"]}, "multi_shot": {"type": "boolean"}}
_KLING_WAYS = {
    "/text-to-video/kling-4.5-preview": _kling([], 45, ["480p", "1080p"], [*_KLING_WIDE, "adaptive"]),
    "/image-to-video/kling-4.5-preview": _kling(["first_frame", "last_frame"], 45, ["480p", "1080p"], None, 2),
    "/text-to-video/kling-4.0": _kling([], 30, ["720p", "1080p", "4k"], _KLING_WIDE),
    "/image-to-video/kling-4.0": _kling(["first_frame", "last_frame"], 30, ["720p", "1080p", "4k"], None, 10),
    "/omni-video/kling-4.0": _kling(["refer_image"], 30, ["720p", "1080p", "4k"], _KLING_WIDE, 10),
    "/text-to-video/kling-4.0-flash": _kling([], 20, ["720p"], _KLING_WIDE),
    "/image-to-video/kling-4.0-flash": _kling(["first_frame"], 20, ["720p"], None, 1),
    "/omni-video/kling-4.0-flash": _kling(["refer_image"], 20, ["720p"], _KLING_WIDE, 10),
    "/text-to-video/kling-3.0-turbo": _kling([], 15, ["720p", "1080p"], _KLING_THREE),
    "/image-to-video/kling-3.0-turbo": _kling(["first_frame"], 15, ["720p", "1080p"], None, 1),
    "/text-to-video/kling-3.0": _kling([], 15, ["720p", "1080p", "4k"], _KLING_THREE, **_KLING_QUIET),
    "/image-to-video/kling-3.0": _kling(["first_frame", "last_frame"], 15, ["720p", "1080p", "4k"], None, 2, **_KLING_QUIET),
    "/omni-video/kling-3.0-omni": _kling(
        ["refer_image"], 15, ["720p", "1080p", "4k"], _KLING_THREE, 7, **_KLING_QUIET
    ),
}


@dataclass
class KlingTask:
    path: str
    body: Any
    status: str = "submitted"
    message: str = ""
    billing: list[dict[str, str]] | None = None
    file: str = "/cdn/clip.mp4"


class Kling(StandIn):
    KEY = "kling_api_key_secret_2718"

    def __init__(self) -> None:
        super().__init__()
        self.tasks: dict[str, KlingTask] = {}  # each one is a clip somebody pays for
        self.clip = b""
        self.files_at = ""

    def starts_a_job(self, asked: Asked) -> bool:
        return asked.method == "POST" and asked.path != "/tasks"

    def move(self, status: str, only: str | None = None, **more: Any) -> None:
        for name, task in self.tasks.items():
            if only in (None, name):
                task.status = status
                for field_name, value in more.items():
                    setattr(task, field_name, value)

    def answer(self, asked: Asked) -> Reply:
        if asked.path.startswith("/cdn/"):
            assert "authorization" not in asked.headers, "a key was sent to a file server"
            return Reply(200, self.clip, {"Content-Type": "video/mp4"}) if self.clip else Reply(404)
        if asked.headers.get("authorization") != f"Bearer {self.KEY}":
            return self.no(401, 1002, "Authorization is invalid")
        if (asked.method, asked.path) == ("GET", "/tasks"):
            return self._tasks(asked.query)
        if (asked.method, asked.path) == ("POST", "/tasks"):
            return self._yes({"result": [], "count": 0, "has_more": False})
        shape = _KLING_WAYS.get(asked.path)
        if asked.method != "POST" or shape is None:
            return self.no(404, 1203, "The requested resource does not exist")
        body = asked.json()
        problems = [error.message for error in Draft202012Validator(shape).iter_errors(body)]
        own = body.get("options", {}).get("external_task_id")
        if problems or (own is not None and own in self._own_names()):
            return self.no(400, 1201, "Invalid parameter")
        name = str(893605946402811985 + len(self.tasks))
        self.tasks[name] = KlingTask(asked.path, body)
        return self._yes({"id": name, "status": "submitted", "create_time": 1781080778802, "external_id": own})

    def _own_names(self) -> dict[str | None, str]:
        return {task.body.get("options", {}).get("external_task_id"): name for name, task in self.tasks.items()}

    def _tasks(self, query: dict[str, str]) -> Reply:
        if len(query) != 1 or not set(query) <= {"task_ids", "external_task_ids"}:
            return self.no(400, 1201, "task_ids and external_task_ids cannot be used together")
        (what, names), found = next(iter(query.items())), []
        for name in names.split(","):
            number = name if what == "task_ids" else self._own_names().get(name, "")
            if number in self.tasks:
                found.append(self._told(number, self.tasks[number]))
        return self._yes(found)

    def _told(self, name: str, task: KlingTask) -> dict[str, Any]:
        told: dict[str, Any] = {"id": name, "status": task.status, "message": task.message, "create_time": 1795572000000}
        if task.status == "succeeded":
            told["outputs"] = [{"type": "video", "id": "v-1", "url": (self.files_at or self.url) + task.file, "duration": "6.041"}]
            told["usage"] = {"input_duration": "0", "output_duration": str(task.body["settings"]["duration"])}
        if task.billing is not None:
            told["billing"] = task.billing
        return told

    def _yes(self, data: object) -> Reply:
        return json_reply({"code": 0, "message": "SUCCEED", "request_id": "r-1", "data": data})

    @staticmethod
    def no(status: int, code: int, message: str) -> Reply:
        return json_reply({"code": code, "message": message, "request_id": "r-1"}, status)


# --- Gemini Omni Flash at Google, from https://aistudio.google.com/docs (read 2026-12-26): omni, background execution, API
# errors, billing, the reference of the Interactions API and that of the models

_OMNI_PICTURE = {
    "type": "object", "required": ["type", "data", "mime_type"], "additionalProperties": False,
    "properties": {
        "type": {"const": "image"}, "data": {"type": "string", "pattern": "^[A-Za-z0-9+/]+=*$"},
        "mime_type": {"enum": ["image/png", "image/jpeg", "image/webp"]},
    },
}  # fmt: skip
_OMNI_WORDS = {
    "type": "object", "required": ["type", "text"], "additionalProperties": False,
    "properties": {"type": {"const": "text"}, "text": {"type": "string", "minLength": 1}},
}  # fmt: skip
_OMNI = {
    "type": "object", "required": ["model", "input"], "additionalProperties": False,
    "properties": {
        "model": {"const": "gemini-omni-1.2-flash"},
        "input": {"type": "array", "minItems": 1, "maxItems": 7, "items": {"oneOf": [_OMNI_PICTURE, _OMNI_WORDS]}},
        "background": {"type": "boolean"}, "store": {"type": "boolean"},
        "response_format": {
            "type": "object", "required": ["type"], "additionalProperties": False,
            "properties": {
                "type": {"const": "video"}, "aspect_ratio": {"enum": ["16:9", "9:16"]}, "delivery": {"enum": ["inline", "uri"]},
                "duration": {"type": "string", "pattern": "^([3-9]|1[0-5])s$"},
                "resolution": {"enum": ["360p", "720p", "1080p", "4k"]},
            },
        },
        "generation_config": {
            "type": "object", "additionalProperties": False,
            "properties": {
                "video_config": {
                    "type": "object", "additionalProperties": False,
                    "properties": {"task": {"enum": ["text_to_video", "image_to_video", "reference_to_video"]}},
                },
            },
        },
    },
}  # fmt: skip
_OMNI_TOKENS = {"360p": 1931, "720p": 5792, "1080p": 8688, "4k": 17376}  # for a second


@dataclass
class OmniJob:
    body: Any
    status: str = "in_progress"
    errors: list[dict[str, str]] = field(default_factory=list)
    usage: dict[str, Any] | None = None


class Omni(StandIn):
    KEY = "gemini_api_key_secret_5772"

    def __init__(self) -> None:
        super().__init__()
        self.jobs: dict[str, OmniJob] = {}  # each one is a clip somebody pays for
        self.clip = b""
        self.gives = "data"  # or "uri", or nothing
        self.moved_to = ""  # where a download is sent on to

    def starts_a_job(self, asked: Asked) -> bool:
        return asked.method == "POST" and asked.path == "/v1beta/interactions"

    def move(self, status: str, only: str | None = None, **more: Any) -> None:
        for name, job in self.jobs.items():
            if only in (None, name) and job.status != "cancelled":
                job.status = status
                for field_name, value in more.items():
                    setattr(job, field_name, value)

    def answer(self, asked: Asked) -> Reply:
        assert "key" not in asked.query, "a key was put into an address"
        if asked.headers.get("x-goog-api-key") != self.KEY:
            return self.no(401, "authentication", "The API key is missing, invalid, or expired.")
        if asked.path == "/v1beta/files/abc-123:download" and asked.query == {"alt": "media"}:
            if self.moved_to:
                return Reply(302, b"", {"Location": self.moved_to})
            return Reply(200, self.clip, {"Content-Type": "video/mp4"})
        if (asked.method, asked.path) == ("GET", "/v1beta/models/gemini-omni-1.2-flash"):
            return json_reply({"name": "models/gemini-omni-1.2-flash", "displayName": "Gemini Omni 1.2 Flash"})
        if self.starts_a_job(asked):
            return self._create(asked.json())
        name, _, what = asked.path.removeprefix("/v1beta/interactions/").partition("/")
        job = self.jobs.get(name)
        if job is None:
            return self.no(404, "not_found", "The requested resource was not found.")
        if (asked.method, what) == ("POST", "cancel"):
            if job.status != "in_progress":
                return self.no(400, "failed_precondition", "The interaction is not running.")
            job.status = "cancelled"
        elif (asked.method, what) != ("GET", ""):
            return self.no(404, "not_found", "The requested resource was not found.")
        return json_reply(self._told(name, job))

    def _create(self, body: Any) -> Reply:
        problems = [error.message for error in Draft202012Validator(_OMNI).iter_errors(body)]
        pictures = sum(one["type"] == "image" for one in body["input"]) if not problems else 0
        wants, task = body.get("response_format", {}), body.get("generation_config", {}).get("video_config", {}).get("task")
        if task == "image_to_video" and (pictures > 2 or (pictures == 2 and int(wants["duration"][:-1]) > 10)):
            problems.append("two frames take at most 10 seconds")
        if body.get("background") and body.get("store") is False:
            problems.append("background needs store")
        if problems:
            return self.no(400, "invalid_request", "; ".join(problems))
        name = f"v1_{uuid4().hex}"
        self.jobs[name] = OmniJob(body)
        return json_reply(self._told(name, self.jobs[name]))

    def _told(self, name: str, job: OmniJob) -> dict[str, Any]:
        told: dict[str, Any] = {"id": name, "object": "interaction", "model": job.body["model"], "status": job.status, "steps": []}
        if job.status == "failed":
            told["errors"] = job.errors
        if job.status == "completed":
            made: dict[str, Any] = {"type": "video", "mime_type": "video/mp4"}
            if self.gives == "data":
                made["data"] = base64.b64encode(self.clip).decode()
            if self.gives == "uri":
                made["uri"] = f"{self.url}/v1beta/files/abc-123:download?alt=media"
            told["steps"] = [
                {"type": "user_input", "content": job.body["input"]},
                {"type": "thought", "content": [{"type": "thought", "text": "..."}]},
                {"type": "model_output", "content": [made] if self.gives else []},
            ]
            wants = job.body["response_format"]
            tokens = int(wants["duration"][:-1]) * _OMNI_TOKENS[wants["resolution"]]
            told["usage"] = {
                "total_input_tokens": 1000, "total_output_tokens": tokens, "total_thought_tokens": 200,
                "output_tokens_by_modality": [{"modality": "video", "tokens": tokens}],
            }  # fmt: skip
        if job.usage is not None:
            told["usage"] = job.usage
        return told

    @staticmethod
    def no(status: int, code: str, message: str = "Something in English.") -> Reply:
        return json_reply({"error": {"code": code, "message": message}}, status)


# --- Google's speech, from https://aistudio.google.com/docs/speech-generation, .../transcribe, .../file-input-methods and
# .../pricing (read 2026-12-26): one turn in, and the finished sound or text with its tokens out


def _exactly(required: list[str], **fields: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "required": required, "additionalProperties": False, "properties": fields}


_STYLED = _exactly(["type", "style"], type={"const": "speech_metadata"}, style={"type": "string", "minLength": 1}, speaker={"type": "string"})
_TURN_TEXT = _exactly(
    ["type", "text"], type={"const": "text"}, text={"type": "string", "minLength": 1}, annotations={"type": "array", "items": _STYLED},
)  # fmt: skip
_TURN = _exactly(["type", "content"], type={"const": "user_input"}, content={"type": "array", "items": _TURN_TEXT, "minItems": 1})
_GOOGLE_VOICES = [
    "Zephyr", "Puck", "Charon", "Kore", "Fenrir", "Leda", "Orus", "Aoede", "Callirrhoe", "Autonoe", "Enceladus", "Iapetus",
    "Umbriel", "Algieba", "Despina", "Erinome", "Algenib", "Rasalgethi", "Laomedeia", "Achernar", "Alnilam", "Schedar",
    "Gacrux", "Pulcherrima", "Achird", "Zubenelgenubi", "Vindemiatrix", "Sadachbia", "Sadaltager", "Sulafat",
]  # fmt: skip
_GOOGLE_SPEECH = {
    "gemini-3.8-flash-tts": _exactly(
        ["model", "input", "response_format"],
        model={"const": "gemini-3.8-flash-tts"},
        store={"type": "boolean"},
        input={"type": "array", "items": _TURN, "minItems": 1},
        response_format=_exactly(
            ["type"], type={"const": "audio"}, mime_type={"enum": ["audio/wav", "audio/l16", "audio/mulaw", "audio/alaw"]},
            sample_rate={"enum": [8000, 16000, 24000]},
        ),
        generation_config=_exactly(
            ["speech_config"],
            speech_config={"type": "array", "minItems": 1, "maxItems": 2, "items": _exactly(["voice"], voice={"enum": _GOOGLE_VOICES})},
        ),
    ),
    "gemini-transcribe-1": _exactly(
        ["model", "input"],
        model={"const": "gemini-transcribe-1"},
        store={"type": "boolean"},
        input={
            "type": "array", "minItems": 1, "maxItems": 1,
            "items": _exactly(
                ["type", "data", "mime_type"], type={"const": "audio"}, data={"type": "string", "minLength": 1},
                mime_type={"enum": ["audio/wav", "audio/mp3", "audio/flac"]},
            ),
        },
        generation_config=_exactly(
            ["transcription_config"],
            transcription_config=_exactly(
                [], language_codes={"type": "array", "items": {"type": "string"}},
                mode=_exactly(["type"], type={"const": "verbatim"}, timestamp_granularities={"enum": [["word"], []]}),
            ),
        ),
    ),
}  # fmt: skip


class GoogleSpeech(StandIn):
    KEY = "gemini_api_key_secret_5772"

    def __init__(self) -> None:
        super().__init__()
        self.paid: list[Any] = []  # the body of every request that was worked on
        self.sound = b""
        self.heard = "It welds a car."
        self.status = "completed"
        self.usage: dict[str, int] | None = {"total_input_tokens": 20, "total_output_tokens": 100}

    def starts_a_job(self, asked: Asked) -> bool:
        return asked.method == "POST"

    def answer(self, asked: Asked) -> Reply:
        if asked.headers.get("x-goog-api-key") != self.KEY:
            return Omni.no(401, "authentication", "The API key is missing, invalid, or expired.")
        model = asked.path.removeprefix("/v1beta/models/")
        if asked.method == "GET" and model in _GOOGLE_SPEECH:
            return json_reply({"name": f"models/{model}"})
        if (asked.method, asked.path) != ("POST", "/v1beta/interactions"):
            return Omni.no(404, "not_found")
        body = asked.json()
        assert body["model"] in _GOOGLE_SPEECH
        problems = [error.message for error in Draft202012Validator(_GOOGLE_SPEECH[body["model"]]).iter_errors(body)]
        if problems:
            return Omni.no(400, "invalid_request", "; ".join(problems))
        self.paid.append(body)
        speaks = body["model"].endswith("tts")
        made = self._said() if speaks else self._written(base64.b64decode(body["input"][0]["data"]))
        told: dict[str, Any] = {"id": "interactions/abc123xyz", "object": "interaction", "status": self.status}
        steps = [{"id": "step_001", "type": "model_output", "content": [made]}] if self.status == "completed" else []
        return json_reply(told | {"steps": steps} | ({"usage": self.usage} if self.usage is not None else {}))

    def _said(self) -> dict[str, Any]:
        return {"type": "audio", "mime_type": "audio/wav", "data": base64.b64encode(self.sound).decode()}

    def _written(self, sound: bytes) -> dict[str, Any]:
        assert seconds_in(sound) > 0
        words = [
            {
                "type": "word_info", "text": word, "language_code": "en", "start_index": 0, "end_index": 1,
                "start_offset": f"{at * 0.5:.3f}s", "end_offset": f"{at * 0.5 + 0.4:.3f}s",
            }
            for at, word in enumerate(self.heard.split())
        ]  # fmt: skip
        return {"type": "text", "text": self.heard, "annotations": words}


# --- Sarvam, from https://docs.sarvam.ai/api-reference/text-to-speech/convert.md and .../speech-to-text/transcribe with the
# page on errors (read 2026-12-26)

_SARVAM_SPEAKS = ["bn-IN", "en-IN", "gu-IN", "hi-IN", "kn-IN", "ml-IN", "mr-IN", "od-IN", "pa-IN", "ta-IN", "te-IN"]
_SARVAM_VOICES = [
    "anand_hi_documentary", "roopa_hi_narration", "shubh_enhi_ads", "shubh_enhi_companion", "shubh_en_narration",
    "chaitra_kn_narration", "mrunal_mr_narration", "debasish_or_narration", "harpreet_pa_narration", "gokul_ta_narration",
    "kavitha_te_narration",
]  # fmt: skip
_SARVAM_SPEECH = _exactly(
    ["text", "language_code"],
    text={"type": "string", "minLength": 1, "maxLength": 2500},
    language_code={"enum": _SARVAM_SPEAKS},
    model={"const": "bulbul:v4-flash"},
    speaker={"enum": _SARVAM_VOICES},
    pace={"type": "number", "minimum": 0.5, "maximum": 2},
    temperature={"type": "number", "minimum": 0.01, "maximum": 1},
    speech_sample_rate={"enum": [8000, 16000, 22050, 24000, 32000, 44100, 48000]},
    output_audio_codec={"enum": ["mp3", "linear16", "mulaw", "alaw", "opus", "flac", "aac", "wav"]},
    enable_preprocessing={"type": "boolean"},
)


class Sarvam(StandIn):
    KEY = "sarvam_secret_key_3141"

    def __init__(self) -> None:
        super().__init__()
        self.paid: list[Any] = []  # what was asked of every request that was worked on
        self.sound = b""
        self.lengths: list[float] = []  # of the sounds that it listened to, in seconds
        self.hears: list[str] = []  # one after the other; the last one stays
        self.untimed = False

    def starts_a_job(self, asked: Asked) -> bool:
        return asked.method == "POST"

    def answer(self, asked: Asked) -> Reply:
        if asked.headers.get("api-subscription-key") != self.KEY:
            return self.no(403, "invalid_api_key_error")
        if (asked.method, asked.path) == ("POST", "/text-to-speech"):
            body = asked.json()
            problems = [error.message for error in Draft202012Validator(_SARVAM_SPEECH).iter_errors(body)]
            if problems:
                return self.no(400, "invalid_request_error", "; ".join(problems))
            self.paid.append(body)
            return json_reply({"request_id": "r-1", "audios": [base64.b64encode(self.sound).decode()]})
        if (asked.method, asked.path) == ("POST", "/speech-to-text"):
            return self._listen(asked)
        return self.no(404, "not_found_error")

    def _listen(self, asked: Asked) -> Reply:
        fields, files = form_of(asked)
        assert set(files) == {"file"} and set(fields) <= {"model", "mode", "language_code", "timestamp_granularity"}
        assert fields["model"] == "saaras:v4" and fields["mode"] in ("transcribe", "codemix", "verbatim", "translit")
        assert re.fullmatch("[a-z]{2,3}-IN|unknown", fields["language_code"])
        seconds = seconds_in(files["file"][1])
        if seconds > 30:
            return self.no(400, "invalid_request_error", "Audio is longer than 30 seconds.")
        self.paid.append(fields)
        self.lengths.append(seconds)
        heard = self.hears.pop(0) if len(self.hears) > 1 else (self.hears or ["यह car है"])[0]
        words = [{"text": word, "start": at * 0.5, "end": at * 0.5 + 0.4} for at, word in enumerate(heard.split())]
        if self.untimed and words:
            words[0] |= {"start": None, "end": None}
        said: dict[str, Any] = {"request_id": "r-1", "transcript": heard, "language_code": fields["language_code"]}
        return json_reply(said | ({"words": words} if fields.get("timestamp_granularity") == "word" else {}))

    @staticmethod
    def no(status: int, code: str, message: str = "Something in English.") -> Reply:
        return json_reply({"error": {"request_id": "r-1", "message": message, "code": code}}, status)


# --- Seedance at BytePlus ModelArk, from https://docs.byteplus.com/en/docs/ModelArk (read 2026-12-26): creating, asking for,
# listing and cancelling video tasks, the tutorial, error codes and prices

_SEEDANCE_MODELS = {
    # seconds, lines, pictures of characters
    "dreamina-seedance-2-6-261215": (30, ["720p", "1080p", "4k"], 30),
    "dreamina-seedance-2-6-flash-261215": (30, ["480p", "720p", "1080p"], 10),
    "dreamina-seedance-2-5-260628": (30, ["480p", "720p", "1080p", "4k"], 30),
    "dreamina-seedance-2-5-flash-261115": (30, ["480p", "720p"], 10),
    "dreamina-seedance-2-0-260128": (15, ["480p", "720p", "1080p", "4k"], 9),
    "dreamina-seedance-2-0-fast-260128": (15, ["480p", "720p"], 9),
    "dreamina-seedance-2-0-mini-260615": (15, ["480p", "720p"], 9),
}
# Sides as they are counted, since the maker's own example of 5 seconds at 1080 lines has 246,840 tokens: 121 pictures of
# 1920 by 1088, and not 120 of 1920 by 1080.
_SEEDANCE_SIDES = {"480p": (480, 864), "720p": (720, 1280), "1080p": (1088, 1920)}


def _seedance(model: str, frames: bool) -> dict[str, Any]:
    seconds, lines, _ = _SEEDANCE_MODELS[model]
    shapes = ["adaptive"] if frames and "-2-0-" not in model else ["16:9", "4:3", "1:1", "3:4", "9:16", "21:9", "adaptive"]
    words = {
        "type": "object", "required": ["type", "text"], "additionalProperties": False,
        "properties": {"type": {"const": "text"}, "text": {"type": "string", "minLength": 1}},
    }  # fmt: skip
    picture = {
        "type": "object", "required": ["type", "image_url", "role"], "additionalProperties": False,
        "properties": {
            "type": {"const": "image_url"}, "role": {"enum": ["first_frame", "last_frame", "reference_image"]},
            "image_url": {"type": "object", "required": ["url"], "additionalProperties": False, "properties": {"url": _DATA_PICTURE}},
        },
    }  # fmt: skip
    sound = {
        "type": "object", "required": ["type", "audio_url", "role"], "additionalProperties": False,
        "properties": {
            "type": {"const": "audio_url"}, "role": {"const": "reference_audio"},
            "audio_url": {
                "type": "object", "required": ["url"], "additionalProperties": False,
                "properties": {"url": {"type": "string", "pattern": "^data:audio/(wav|mpeg);base64,"}},
            },
        },
    }  # fmt: skip
    return {
        "type": "object", "required": ["model", "content"], "additionalProperties": False,
        "properties": {
            "model": {"const": model}, "content": {"type": "array", "minItems": 1, "items": {"oneOf": [words, picture, sound]}},
            "resolution": {"enum": lines}, "ratio": {"enum": shapes}, "generate_audio": {"type": "boolean"},
            "duration": {"type": "integer", "minimum": 4, "maximum": seconds}, "watermark": {"type": "boolean"},
            "seed": {"type": "integer", "minimum": -1, "maximum": 2_147_483_647},
        },
    }  # fmt: skip


@dataclass
class SeedanceTask:
    body: Any
    status: str = "queued"
    error: dict[str, str] | None = None
    file: str = "/cdn/clip.mp4"


class Seedance(StandIn):
    KEY = "ark_api_key_secret_1414"

    def __init__(self) -> None:
        super().__init__()
        self.tasks: dict[str, SeedanceTask] = {}  # each one is a clip somebody pays for
        self.gone: list[str] = []  # tasks whose record was deleted, with their clip
        self.clip = b""
        self.files_at = ""

    def starts_a_job(self, asked: Asked) -> bool:
        return asked.method == "POST"

    def move(self, status: str, only: str | None = None, error: dict[str, str] | None = None) -> None:
        for name, task in self.tasks.items():
            if only in (None, name) and task.status != "cancelled":
                task.status, task.error = status, error

    def answer(self, asked: Asked) -> Reply:
        if asked.path.startswith("/cdn/"):
            assert "authorization" not in asked.headers, "a key was sent to a file server"
            return Reply(200, self.clip, {"Content-Type": "video/mp4"}) if self.clip else Reply(404)
        if asked.headers.get("authorization") != f"Bearer {self.KEY}":
            return self.no(401, "AuthenticationError")
        tasks = "/api/v3/contents/generations/tasks"
        if (asked.method, asked.path) == ("GET", tasks):
            return json_reply({"items": [], "total": 0})
        if (asked.method, asked.path) == ("POST", tasks):
            return self._create(asked.json())
        name = asked.path.removeprefix(f"{tasks}/")
        task = self.tasks.get(name)
        if task is None or name in self.gone:
            return self.no(404, "ResourceNotFound")
        if asked.method == "DELETE":
            return self._delete(name, task)
        return json_reply(self._told(name, task))

    def _create(self, body: Any) -> Reply:
        model, content = body.get("model"), body.get("content", [])
        if model not in _SEEDANCE_MODELS:
            return self.no(404, "InvalidEndpointOrModel.NotFound")
        heard = [one for one in content if one.get("type") == "audio_url"]
        roles = [one["role"] for one in content if "role" in one and one not in heard]
        if heard and ("first_frame" in roles or ("-2-0-" in model and not roles)):
            return self.no(400, "InvalidParameter", "a recording cannot stand there")
        frames = bool({"first_frame", "last_frame"} & set(roles))
        problems = [error.message for error in Draft202012Validator(_seedance(model, frames)).iter_errors(body)]
        if frames and roles not in (["first_frame"], ["first_frame", "last_frame"]):
            problems.append("the ways cannot be combined")
        if len(roles) > _SEEDANCE_MODELS[model][2]:
            problems.append("too many pictures")
        if problems:
            return self.no(400, "InvalidParameter", "; ".join(problems))
        name = f"cgt-20261226-{uuid4().hex[:5]}"
        self.tasks[name] = SeedanceTask(body)
        return json_reply({"id": name})

    def _delete(self, name: str, task: SeedanceTask) -> Reply:
        if task.status == "running":
            return self.no(409, "Conflict")
        if task.status == "queued":
            task.status = "cancelled"
        else:
            self.gone.append(name)
        return json_reply({})

    def _told(self, name: str, task: SeedanceTask) -> dict[str, Any]:
        body = task.body
        told: dict[str, Any] = {
            "id": name, "model": body["model"], "status": task.status, "error": task.error, "created_at": 1765510475,
            "resolution": body["resolution"], "ratio": body["ratio"], "duration": body["duration"], "framespersecond": 24,
        }  # fmt: skip
        if task.status == "succeeded":
            short, long = _SEEDANCE_SIDES[body["resolution"]]
            tokens = short * long * (24 * body["duration"] + 1) // 1024
            told["content"] = {"video_url": (self.files_at or self.url) + task.file}
            told["usage"] = {"completion_tokens": tokens, "total_tokens": tokens}
        return told

    @staticmethod
    def no(status: int, code: str, message: str = "Something in English.") -> Reply:
        return json_reply({"error": {"code": code, "message": message, "param": "", "type": "BadRequest"}}, status)
