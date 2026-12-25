"""Signing in on the page: a code that works once, a cookie that only this computer's own page can use."""

from __future__ import annotations

from pathlib import Path

import pytest

from salience.api.sessions import CODE_SECONDS, SESSION_DAYS
from support.home_page import FROM_THE_PAGE, HERE, OWNER, PAGE_KEY, TOKEN, House

GOALS = "/v1/base/goals?workspace_id=00000000-0000-4000-8000-000000000001"
STOP = "/v1/base/stop-everything"


@pytest.fixture
def house(tmp_path: Path) -> House:
    return House(tmp_path)


def test_a_code_opens_the_page_and_the_cookie_does_what_the_token_does(house: House) -> None:
    browser = house.browser()
    assert browser.get(GOALS).status_code == 401
    taken = browser.post("/v1/base/session", json={"code": house.code()}, headers=FROM_THE_PAGE)
    key = taken.json().pop("key")
    assert taken.status_code == 200 and list(taken.json()) == ["key"]
    cookie = taken.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Path=/v1/base" in cookie
    assert "Domain" not in cookie and TOKEN not in cookie
    assert key not in cookie and len(key) > 40
    assert browser.get(GOALS, headers={PAGE_KEY: key}).status_code == 200
    assert browser.post(STOP, json={"reason": "Enough"}, headers={**FROM_THE_PAGE, PAGE_KEY: key}).status_code == 200


def test_the_cookie_alone_is_no_way_in(house: House) -> None:
    """A browser sends it to every port of this computer, so another program here can hold it. The key stays in the page."""
    browser = house.signed_in()
    del browser.headers[PAGE_KEY]
    for key in (None, "", "x", next(iter(browser.cookies.values()))):
        headers = {} if key is None else {PAGE_KEY: key}
        assert browser.get(GOALS, headers=headers).status_code == 401
        assert browser.get("/v1/base/home", headers=headers).status_code == 401
        assert browser.post(STOP, json={"reason": "Evil"}, headers=headers).status_code == 401
        assert browser.request("DELETE", "/v1/base/session", headers=headers).status_code == 401
    # Nor is one page's key good with the cookie of another.
    other = house.signed_in()
    assert browser.get(GOALS, headers={PAGE_KEY: other.headers[PAGE_KEY]}).status_code == 401
    # And the key is nothing without the cookie.
    assert house.browser().get(GOALS, headers={PAGE_KEY: other.headers[PAGE_KEY]}).status_code == 401


def test_a_picture_and_a_film_need_only_the_cookie_because_a_page_cannot_send_more(house: House) -> None:
    started = house.start()["cycle"]["outputs"]
    browser = house.signed_in()
    del browser.headers[PAGE_KEY]
    path = f"/v1/base/videos/{started['production_id']}"
    assert browser.get(f"{path}/file").status_code == 200
    assert browser.get(f"{path}/captions").status_code == 200
    assert browser.get(f"{path}/file", headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
    for more in ("", "/credits"):
        assert browser.get(f"{path}{more}").status_code == 401
    assert house.browser().get(f"{path}/file").status_code == 401

def test_a_code_works_once(house: House) -> None:
    code = house.code()
    first, second = house.browser(), house.browser()
    assert first.post("/v1/base/session", json={"code": code}, headers=FROM_THE_PAGE).status_code == 200
    again = second.post("/v1/base/session", json={"code": code}, headers=FROM_THE_PAGE)
    assert again.status_code == 401
    assert again.json()["detail"] == (
        "This way in was used already or is older than a minute. Type `content base open` in the terminal once more."
    )
    assert "set-cookie" not in again.headers
    assert second.get(GOALS).status_code == 401


def test_a_code_works_for_one_minute(house: House) -> None:
    in_time, too_late = house.code(), house.code()
    house.env.clock.forward(seconds=CODE_SECONDS - 1)
    assert house.browser().post("/v1/base/session", json={"code": in_time}, headers=FROM_THE_PAGE).status_code == 200
    house.env.clock.forward(seconds=1)
    late = house.browser().post("/v1/base/session", json={"code": too_late}, headers=FROM_THE_PAGE)
    assert late.status_code == 401


@pytest.mark.parametrize("code", ["", "x", "é" * 20, "a" * 5000])
def test_a_made_up_code_opens_nothing(house: House, code: str) -> None:
    refused = house.browser().post("/v1/base/session", json={"code": code}, headers=FROM_THE_PAGE)
    assert refused.status_code in (401, 422)
    assert "set-cookie" not in refused.headers


def test_only_the_token_itself_gives_a_code(house: House) -> None:
    assert house.browser().post("/v1/base/session/code").status_code == 401
    assert house.browser().post("/v1/base/session/code", headers={"Authorization": "Bearer no"}).status_code == 401
    # Not the cookie either: what a page can do ends with its cookie.
    assert house.signed_in().post("/v1/base/session/code").status_code == 401
    # And no agent, which would then look like the person whose token it holds.
    agent = house.browser().post("/v1/base/session/code", headers={**OWNER, "X-Salience-Agent": "scout"})
    assert agent.status_code == 403
    assert agent.json()["detail"] == "Only a person can open the page."


@pytest.mark.parametrize(
    "headers",
    [
        {},  # a change that does not say where it comes from
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
        {"Origin": "http://127.0.0.1:3000"},  # another program on this computer
        {"Origin": "http://localhost:8000"},  # another name than the one that is asked
        {"Origin": "https://127.0.0.1:8000"},
        {"Origin": "http://127.0.0.1:8000.evil.example"},
        {"Origin": HERE, "Sec-Fetch-Site": "cross-site"},
    ],
)
def test_another_website_can_change_nothing_with_the_cookie(house: House, headers: dict[str, str]) -> None:
    browser = house.signed_in()
    del browser.headers["Origin"]
    refused = browser.post(STOP, json={"reason": "Evil"}, headers=headers)
    assert refused.status_code == 403
    assert refused.json()["detail"] == "This can only be done on the page itself, opened on this computer."
    code = house.browser().post("/v1/base/session", json={"code": house.code()}, headers=headers)
    assert code.status_code == 403 and "set-cookie" not in code.headers


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_another_website_can_read_nothing_with_the_cookie(house: House, site: str) -> None:
    browser = house.signed_in()
    del browser.headers["Origin"]
    assert browser.get(GOALS, headers={"Sec-Fetch-Site": site}).status_code == 403
    assert browser.get(GOALS, headers={"Origin": "http://127.0.0.1:3000"}).status_code == 403
    assert browser.get(GOALS, headers={"Sec-Fetch-Site": "same-origin"}).status_code == 200
    assert browser.get(GOALS).status_code == 200  # an older browser does not say it


@pytest.mark.parametrize(
    "host", ["salience.example", "evil.example:8000", "127.0.0.1.evil.example:8000", "192.168.1.5:8000", "[::1]:8000",
             "127.0.0.1:8000@evil.example", "localhost.:8000", "0.0.0.0:8000"]
)
def test_a_wrong_host_gets_no_page_and_no_way_in(house: House, host: str) -> None:
    browser = house.signed_in()
    cookie = browser.cookies.jar.__iter__().__next__()
    said = {"Host": host, "Origin": f"http://{host}", "Cookie": f"{cookie.name}={cookie.value}", PAGE_KEY: browser.headers[PAGE_KEY]}
    plain = house.browser()
    assert plain.get("/", headers={"Host": host}).status_code == 404
    assert plain.get(GOALS, headers=said).status_code in (401, 403)
    assert plain.post(STOP, json={"reason": "Evil"}, headers=said).status_code in (401, 403)
    assert plain.post("/v1/base/session", json={"code": house.code()}, headers=said).status_code == 403


def test_localhost_is_this_computer_too(house: House) -> None:
    browser = house.browser("http://localhost:8000")
    here = {"Origin": "http://localhost:8000"}
    assert browser.get("/").status_code == 200
    taken = browser.post("/v1/base/session", json={"code": house.code()}, headers=here)
    assert browser.get(GOALS, headers={PAGE_KEY: taken.json()["key"]}).status_code == 200


def test_the_token_works_as_before_wherever_it_comes_from(house: House) -> None:
    away = house.browser("http://salience.example")
    assert away.get(GOALS, headers=OWNER).status_code == 200
    assert away.post(STOP, json={"reason": "x"}, headers={**OWNER, "Origin": "https://a.example"}).status_code == 200


def test_a_wrong_token_is_not_made_good_by_a_cookie(house: House) -> None:
    assert house.signed_in().get(GOALS, headers={"Authorization": "Bearer no"}).status_code == 401


def test_leaving_ends_the_cookie_also_for_who_copied_it(house: House) -> None:
    browser, other = house.signed_in(), house.browser()
    other.cookies.update(browser.cookies)
    other.headers[PAGE_KEY] = browser.headers[PAGE_KEY]
    assert other.get(GOALS).status_code == 200
    assert browser.request("DELETE", "/v1/base/session").status_code == 204
    assert browser.get(GOALS).status_code == 401
    assert other.get(GOALS).status_code == 401


def test_a_cookie_ends_by_itself(house: House) -> None:
    browser = house.signed_in()
    house.env.clock.forward(days=SESSION_DAYS - 1)
    assert browser.get(GOALS).status_code == 200
    house.env.clock.forward(days=1)
    assert browser.get(GOALS).status_code == 401


def test_a_reviewer_opens_the_page_as_a_reviewer_and_only_while_invited(house: House) -> None:
    token = house.by_token.post("/v1/base/reviewers", json={"name": "Robin"}).json()["token"]
    robin = house.signed_in({"Authorization": f"Bearer {token}"})
    assert robin.get(GOALS).status_code == 200
    assert robin.post(STOP, json={"reason": "x"}).status_code == 403
    assert house.by_token.post("/v1/base/reviewers/remove", json={"name": "Robin"}).status_code == 200
    assert robin.get(GOALS).status_code == 401


def test_the_cookie_opens_nothing_but_the_base(house: House) -> None:
    browser = house.signed_in()
    scopes = {"X-Salience-Scopes": "control:read,control:write"}
    body = {"slug": "x", "display_name": "x"}
    assert browser.post("/v1/workspaces", json=body, headers=scopes).status_code == 401


def test_two_installations_on_one_computer_keep_their_cookies_apart(house: House) -> None:
    """A browser gives a cookie to every port of a computer."""
    names = set()
    for port in (8000, 8010):
        address = f"http://127.0.0.1:{port}"
        browser = house.browser(address)
        browser.post("/v1/base/session", json={"code": house.code()}, headers={"Origin": address})
        names |= set(browser.cookies.keys())
    assert len(names) == 2


def test_no_page_at_this_address_runs_a_script_from_the_internet(house: House) -> None:
    """It could use the cookie and the key. The description of the routes stays."""
    for path in ("/docs", "/redoc", "/docs/oauth2-redirect"):
        assert house.browser().get(path).status_code == 404, path
    assert "/v1/base/home" in house.browser().get("/openapi.json").json()["paths"]


def test_the_page_brings_nothing_from_elsewhere_and_holds_no_secret(house: House) -> None:
    browser = house.browser()
    for path in ("/", "/page/page.css", "/page/page.js", "/page/icon.svg"):
        shown = browser.get(path)
        assert shown.status_code == 200, path
        assert "default-src 'none'" in shown.headers["content-security-policy"]
        assert "frame-ancestors 'none'" in shown.headers["content-security-policy"]
        assert shown.headers["x-content-type-options"] == "nosniff"
        assert shown.headers["referrer-policy"] == "no-referrer"
        assert TOKEN not in shown.text
        assert "http://" not in shown.text.replace("http://www.w3.org/", "") and "https://" not in shown.text
    assert browser.get("/page/..%2Fapp.py").status_code == 404
    assert browser.get("/page/nothing.js").status_code == 404
