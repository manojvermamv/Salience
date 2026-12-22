"""How the studio's tools talk to the outside: only where they may, within limits, and never half a file."""

import asyncio
import errno
import gzip
import os
import socket
import ssl
import time
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from cryptography.x509.oid import NameOID

from salience.studio.contracts import ToolBroken
from salience.studio.tools.http import Manners, Web, WebProblem, kind_of, retry_after, save_first
from tests.support.studio_services import Asked, Reply, StandIn, json_reply


class Files(StandIn):
    """Serves whatever is in `files`, by path."""

    def __init__(self) -> None:
        super().__init__()
        self.files: dict[str, Reply] = {}

    def answer(self, asked: Asked) -> Reply:
        return self.files.get(asked.path, Reply(404))


@pytest.fixture
def server():
    with Files() as running:
        yield running


@pytest_asyncio.fixture
async def web(server):
    web = Web("The Archive", ("files.example.org",), test_url=server.url)
    yield web
    await web.aclose()


async def problem(call) -> WebProblem:
    with pytest.raises(WebProblem) as caught:
        await call
    assert isinstance(caught.value, ToolBroken)
    return caught.value


@pytest.mark.parametrize(
    "url",
    [
        "http://files.example.org/clip.webm",  # not encrypted
        "https://files.example.org:8443/clip.webm",  # another door on the same host
        "https://elsewhere.example.org/clip.webm",
        "https://files.example.org.evil.example/clip.webm",
        "https://user:word@files.example.org/clip.webm",
        "file:///etc/hosts",
        "https:///clip.webm",
        "not an address",
    ],
)
@pytest.mark.asyncio
async def test_an_address_outside_the_tools_hosts_is_never_asked(url, monkeypatch) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: pytest.fail("it looked the host up"))
    web = Web("The Archive", ("files.example.org",))

    for call in (web.read(url), web.ask("POST", url, json={}), web.size(url)):
        assert (await problem(call)).kind == "not_allowed"
    await web.aclose()


@pytest.mark.parametrize(
    "address", ["127.0.0.1", "10.1.2.3", "169.254.169.254", "192.168.1.1", "100.64.0.1", "::1", "fd00::1", "224.0.0.1"]
)
@pytest.mark.asyncio
async def test_a_host_that_leads_to_a_private_address_is_refused(address, monkeypatch) -> None:
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    found = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", 443)),
        (family, socket.SOCK_STREAM, 6, "", (address, 443)),
    ]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: found)
    web = Web("The Archive", ("files.example.org",))

    assert (await problem(web.read("https://files.example.org/x"))).kind == "not_allowed"
    await web.aclose()


@pytest.mark.asyncio
async def test_each_host_must_show_its_own_certificate(tmp_path, monkeypatch) -> None:
    """Two hosts at one address, of which only the first has a certificate there."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "one.example.org")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("one.example.org")]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    shown = tmp_path / "shown.pem"
    shown.write_bytes(
        certificate.public_bytes(Encoding.PEM)
        + key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    )
    seen: list[str] = []

    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        while request := await reader.readuntil(b"\r\n\r\n"):
            seen.append(request.decode().lower())
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")
            await writer.drain()

    async def quietly(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with suppress(asyncio.IncompleteReadError, OSError):
            await answer(reader, writer)

    server_side = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_side.load_cert_chain(shown)
    monkeypatch.setattr(httpx, "create_ssl_context", lambda **_: ssl.create_default_context(cafile=str(shown)))
    server = await asyncio.start_server(quietly, "127.0.0.1", 0, ssl=server_side)
    port = server.sockets[0].getsockname()[1]

    class OnThisMachine(Web):
        def _check(self, url: httpx.URL) -> None:
            assert url.host in self._hosts

        async def _public_addresses(self, url: httpx.URL) -> list[str]:
            return ["127.0.0.1"]

    web = OnThisMachine("The Archive", ("one.example.org", "two.example.org"))
    key_header = {"Authorization": "Key abc"}
    assert (await web.ask("GET", f"https://one.example.org:{port}/", headers=key_header)).status == 200
    refused = await problem(web.ask("GET", f"https://two.example.org:{port}/", headers=key_header))

    assert (refused.kind, refused.sent) == ("unreachable", False)
    assert not any("two.example.org" in request for request in seen), "a request went out on the other's connection"
    assert (await web.ask("GET", f"https://one.example.org:{port}/")).status == 200
    await web.aclose()
    server.close()


@pytest.mark.parametrize("url", ["https://files.example.org", "http://10.0.0.4:80", "http://127.0.0.1.evil.example"])
def test_a_test_address_must_be_this_machine(url) -> None:
    with pytest.raises(ValueError):
        Web("The Archive", (), test_url=url)


@pytest.mark.asyncio
async def test_a_redirect_leads_only_to_an_allowed_address(server, web) -> None:
    server.files["/old"] = Reply(302, headers={"Location": "/new"})
    server.files["/new"] = json_reply({"found": True})
    server.files["/away"] = Reply(302, headers={"Location": "https://elsewhere.example.org/x"})
    server.files["/round"] = Reply(302, headers={"Location": "/round"})
    server.files["/broken"] = Reply(302, headers={"Location": "http://[::1"})

    assert (await web.read(server.url + "/old")).json() == {"found": True}
    assert (await problem(web.read(server.url + "/away"))).kind == "not_allowed"
    assert (await problem(web.read(server.url + "/round"))).kind == "not_allowed"
    assert (await problem(web.read(server.url + "/broken"))).kind == "not_allowed"


@pytest.mark.asyncio
async def test_a_request_with_a_key_follows_no_redirect(server, web) -> None:
    server.files["/old"] = Reply(302, headers={"Location": "/new"})

    answer = await web.ask("GET", server.url + "/old", headers={"Authorization": "Key abc"})

    assert answer.status == 302
    assert server.count("GET", "/new") == 0


@pytest.mark.asyncio
async def test_every_request_has_the_same_plain_identity(server, web) -> None:
    server.files["/x"] = json_reply({})
    await web.read(server.url + "/x")
    await web.ask("POST", server.url + "/x", json={"a": 1})

    for asked in server.asked:
        assert asked.headers["user-agent"] == "MediaFinder/1.0 (automated; free-licence media search)"
        assert "cookie" not in asked.headers


@pytest.mark.asyncio
async def test_an_installation_can_name_itself_to_services(server) -> None:
    server.files["/x"] = json_reply({})
    web = Web("The Archive", (), test_url=server.url, identity="Finder/2.0 (https://finder.example)")
    await web.read(server.url + "/x")
    assert server.asked[0].headers["user-agent"] == "Finder/2.0 (https://finder.example)"
    await web.aclose()


def polite(server: Files, manners: Manners) -> Web:
    return Web("The Archive", (), test_url=server.url, manners={"127.0.0.1": manners})


@pytest.mark.asyncio
async def test_no_more_requests_run_at_once_than_a_source_allows(server) -> None:
    server.files["/x"] = Reply(200, b"{}", wait_seconds=0.05)
    together = Manners(at_once=2)
    webs = [polite(server, together), polite(server, together)]  # two tools that use one source

    await asyncio.gather(*(webs[number % 2].read(server.url + "/x") for number in range(8)))

    assert server.most_at_once == 2
    for web in webs:
        await web.aclose()


@pytest.mark.asyncio
async def test_no_more_requests_are_sent_in_a_minute_than_a_source_allows(server) -> None:
    server.files["/x"] = json_reply({})
    web = polite(server, Manners(at_once=5, a_minute=3, minute=0.6))
    began = time.monotonic()

    first = await asyncio.gather(*(web.read(server.url + "/x") for _ in range(3)))
    quick = time.monotonic() - began
    await web.read(server.url + "/x")

    assert len(first) == 3 and quick < 0.5
    assert time.monotonic() - began >= 0.6
    await web.aclose()


@pytest.mark.asyncio
async def test_a_source_that_took_long_is_given_a_rest(server) -> None:
    server.files["/x"] = json_reply({})
    web = polite(server, Manners(at_once=1, slow=0.1, rest_after_slow=0.4))
    server.instead(Reply(200, b"{}", wait_seconds=0.15))
    await web.read(server.url + "/x")
    began = time.monotonic()
    await web.read(server.url + "/x")
    rested = time.monotonic()
    await web.read(server.url + "/x")
    assert rested - began >= 0.35 and time.monotonic() - rested < 0.2
    await web.aclose()


@pytest.mark.asyncio
async def test_files_come_no_faster_than_a_source_allows(server, tmp_path) -> None:
    server.files["/clip"] = Reply(200, b"m" * 300_000)
    web = polite(server, Manners(at_once=2, bytes_a_second=500_000))
    began = time.monotonic()
    await asyncio.gather(
        *(web.fetch(server.url + "/clip", tmp_path / f"{number}.mp4", limit=1_000_000) for number in range(2))
    )
    assert time.monotonic() - began >= 1.0  # 600 kB in all
    await web.aclose()


@pytest.mark.asyncio
async def test_a_busy_service_is_left_alone_for_as_long_as_it_asks(server, web) -> None:
    server.files["/x"] = json_reply({"ok": 1})
    server.instead(Reply(429, headers={"Retry-After": "0"}))
    assert (await web.read(server.url + "/x")).json() == {"ok": 1}

    server.instead(Reply(429, headers={"Retry-After": "120"}))
    busy = await problem(web.read(server.url + "/x"))
    asked_so_far = len(server.asked)
    still = await problem(web.read(server.url + "/x"))

    assert busy.kind == still.kind == "busy"
    assert busy.wait_seconds == 120
    assert still.wait_seconds is not None and 100 < still.wait_seconds <= 120
    assert len(server.asked) == asked_so_far, "it asked again before the time was over"
    assert str(busy) == "The Archive is busy and asks to be left alone for 2 minutes."


def test_the_time_to_wait_may_be_a_number_or_a_date() -> None:
    later = format_datetime(datetime.now(UTC) + timedelta(seconds=90), usegmt=True)
    assert retry_after({"Retry-After": "12"}) == 12
    assert 85 < (retry_after({"Retry-After": later}) or 0) <= 90
    assert retry_after({"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"}) == 0
    for nothing in ({}, {"Retry-After": "soon"}, {"Retry-After": "-5"}):
        assert retry_after(nothing) is None


@pytest.mark.asyncio
async def test_a_busy_service_that_names_no_time_is_left_alone_for_five_seconds(server, web, monkeypatch) -> None:
    server.files["/x"] = json_reply({"ok": 1})
    pauses = []

    async def pause(seconds: float) -> None:
        pauses.append(seconds)

    monkeypatch.setattr("salience.studio.tools.http.asyncio.sleep", pause)
    for status in (429, 503):
        server.instead(Reply(status))
        assert (await web.read(server.url + "/x")).json() == {"ok": 1}
    assert pauses == [5.0, 5.0]


@pytest.mark.asyncio
async def test_a_free_question_is_asked_again_after_a_hiccup(server, web) -> None:
    server.files["/x"] = json_reply({"ok": 1})
    server.instead(Reply(lost=True))
    server.instead(Reply(502))

    assert (await web.read(server.url + "/x")).json() == {"ok": 1}


@pytest.mark.asyncio
async def test_a_question_that_may_cost_something_is_sent_once(server, web) -> None:
    server.instead(Reply(lost=True))

    lost = await problem(web.ask("POST", server.url + "/x", json={}))

    assert lost.sent
    assert len(server.asked) == 1


@pytest.mark.asyncio
async def test_a_service_that_is_not_there_was_not_asked(server) -> None:
    web = Web("The Archive", (), test_url="http://127.0.0.1:9")
    gone = await problem(web.ask("POST", "http://127.0.0.1:9/x", json={}))

    assert (gone.kind, gone.sent) == ("unreachable", False)
    assert str(gone) == "The Archive could not be reached."
    await web.aclose()


@pytest.mark.asyncio
async def test_an_answer_that_takes_too_long_is_given_up(server, web) -> None:
    server.instead(Reply(200, wait_seconds=5))

    slow = await problem(web.ask("GET", server.url + "/x", seconds=0.2))

    assert (slow.kind, slow.sent) == ("lost", True)


@pytest.mark.asyncio
async def test_an_answer_that_is_too_big_is_given_up(server, web) -> None:
    server.files["/x"] = Reply(200, b"x" * 5000)
    assert (await problem(web.read(server.url + "/x", limit=1000))).kind == "too_big"


@pytest.mark.asyncio
async def test_a_file_is_there_whole_or_not_at_all(server, web, tmp_path) -> None:
    clip = b"\0\0\0\x18ftypmp42" + b"m" * 200_000
    server.files["/clip"] = Reply(200, clip)
    target = tmp_path / "clip.mp4"

    server.instead(Reply(200, clip, stop_after=90_000))
    cut = await problem(web.fetch(server.url + "/clip", target, limit=1_000_000))
    assert cut.kind == "cut_short"
    assert list(tmp_path.iterdir()) == []

    assert (await problem(web.fetch(server.url + "/clip", target, limit=100_000))).kind == "too_big"
    server.instead(Reply(200, clip, says_size=False))
    assert (await problem(web.fetch(server.url + "/clip", target, limit=100_000))).kind == "too_big"
    assert (await problem(web.fetch(server.url + "/none", target, limit=1_000_000))).status == 404
    assert list(tmp_path.iterdir()) == []

    await web.fetch(server.url + "/clip", target, limit=1_000_000)
    assert target.read_bytes() == clip
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.asyncio
async def test_a_file_that_does_not_say_how_long_it_is_must_have_its_known_size(server, web, tmp_path) -> None:
    clip = b"\0\0\0\x18ftypmp42" + b"m" * 200_000
    target = tmp_path / "clip.mp4"

    async def fetch(sent: int, size: int | None) -> None:
        server.instead(Reply(200, clip, says_size=False, stop_after=sent))
        await web.fetch(server.url + "/clip", target, limit=1_000_000, size=size)

    for sent, size in ((90_000, len(clip)), (90_000, None), (len(clip), None)):
        assert (await problem(fetch(sent, size))).kind == "cut_short"
        assert list(tmp_path.iterdir()) == []
    await fetch(len(clip), len(clip))
    assert target.read_bytes() == clip


@pytest.mark.asyncio
async def test_a_packed_file_that_says_how_long_it_is_is_whole(server, web, tmp_path) -> None:
    clip = b"\0\0\0\x18ftypmp42" + b"m" * 5000
    server.instead(Reply(200, gzip.compress(clip), headers={"Content-Encoding": "gzip"}))
    await web.fetch(server.url + "/clip", tmp_path / "clip.mp4", limit=100_000)
    assert (tmp_path / "clip.mp4").read_bytes() == clip


@pytest.mark.asyncio
async def test_a_file_that_cannot_be_unpacked_is_not_a_crash(server, web, tmp_path) -> None:
    server.instead(Reply(200, b"not packed", headers={"Content-Encoding": "gzip"}))
    broken = await problem(web.fetch(server.url + "/clip", tmp_path / "clip.mp4", limit=1000))
    assert broken.kind == "cut_short" and list(tmp_path.iterdir()) == []


def test_a_disk_that_cannot_link_files_is_not_a_crash(tmp_path, monkeypatch) -> None:
    def no_links(*_: object) -> None:
        raise OSError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr(os, "link", no_links)
    with pytest.raises(WebProblem, match="The file could not be written to the disk."):
        save_first(tmp_path / "request.json", b"one")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_a_full_disk_is_said_and_leaves_nothing_behind(server, web, tmp_path, monkeypatch) -> None:
    server.files["/clip"] = Reply(200, b"m" * 200_000)
    monkeypatch.setattr("salience.studio.tools.http.shutil.disk_usage", lambda _: (10**12, 10**12, 1000))

    full = await problem(web.fetch(server.url + "/clip", tmp_path / "clip.mp4", limit=1_000_000))

    assert str(full) == "There is not enough room left on the disk."
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("start", "kind"),
    [
        (b"\0\0\0\x20ftypisom", "video/mp4"),
        (b"\x1a\x45\xdf\xa3", "video/webm"),
        (b"OggS\0\x02" + b"\0" * 22 + b"\x01\x2a\x80theora", "video/ogg"),
        (b"OggS\0\x02" + b"\0" * 22 + b"\x01\x1e\x01vorbis", "audio/ogg"),
        (b"\0\0\x01\xba", "video/mpeg"),
        (b"ID3\x04", "audio/mpeg"),
        (b"\xff\xfb\x90\0", "audio/mpeg"),
        (b"fLaC", "audio/flac"),
        (b"RIFF\x24\0\0\0WAVEfmt ", "audio/wav"),
        (b"\xff\xd8\xff\xe0", "image/jpeg"),
        (b"\x89PNG\r\n\x1a\n", "image/png"),
        (b"RIFF\x24\0\0\0WEBPVP8 ", "image/webp"),
        (b"<!DOCTYPE html>", None),
        (b"", None),
    ],
)
def test_a_file_is_known_by_what_is_in_it(start, kind, tmp_path) -> None:
    file = tmp_path / "file.mp4"
    file.write_bytes(start.ljust(64, b"\0") if start else b"")
    assert kind_of(file) == kind


def test_the_first_of_two_writers_is_kept(tmp_path: Path) -> None:
    file = tmp_path / "request.json"
    assert save_first(file, b"one") and not save_first(file, b"two")
    assert file.read_bytes() == b"one" and list(tmp_path.iterdir()) == [file]
