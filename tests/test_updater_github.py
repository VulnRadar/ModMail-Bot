"""Downloads keep the token on the API host and stay within limits."""

import io
import traceback
from collections.abc import AsyncGenerator

import pytest
import yarl

from core.updater import UpdateError, github
from tests.updater_helpers import ASSETS, FakeGitHub

TOKEN = "not-a-real-token"  # noqa: S105 (not a real token)


@pytest.fixture
async def server(
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[FakeGitHub]:
    fake = FakeGitHub()
    await fake.start(monkeypatch)
    yield fake
    await fake.stop()


def _local(url: yarl.URL) -> bool:
    return url.host == "127.0.0.1"


def _allow_local(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let the stand-in on this machine act as the asset host."""
    monkeypatch.setattr(github, "asset_location_allowed", _local)


async def _download(number: int = 1, limit: int = 100) -> bytes:
    sink = io.BytesIO()
    await github.download_asset(TOKEN, number, limit, sink.write)
    return sink.getvalue()


def _clean(error: BaseException) -> None:
    """Check the token is nowhere in what would be logged or shown."""
    shown = "".join(traceback.format_exception(error))
    assert TOKEN not in shown + str(error) + repr(error)


async def test_the_latest_release_is_asked_with_the_token(
    server: FakeGitHub,
) -> None:
    found = await github.latest_release(TOKEN)

    assert found == server.release
    _, headers = server.seen[0]
    assert headers["authorization"] == f"Bearer {TOKEN}"


async def test_a_direct_asset_is_downloaded(server: FakeGitHub) -> None:
    server.files[1] = b"contents"

    assert await _download() == b"contents"
    assert server.seen[0][1]["accept"] == "application/octet-stream"


async def test_a_redirect_is_followed_without_the_token(
    server: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    _allow_local(monkeypatch)
    server.redirects[1] = (302, f"{server.base}/cdn/file?sig=a%2Fb")
    server.cdn["file"] = (200, b"from the asset host", {})

    assert await _download() == b"from the asset host"
    (first, with_token), (second, without) = server.seen
    assert first == f"{ASSETS}/1"
    assert second == "/cdn/file"
    assert "authorization" in with_token
    assert "authorization" not in without
    assert "cookie" not in without
    assert TOKEN not in str(without)
    assert server.raw[1] == "/cdn/file?sig=a%2Fb"


async def test_cookies_are_not_carried_to_the_asset_host(
    server: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    _allow_local(monkeypatch)
    server.redirects[1] = (302, f"{server.base}/cdn/file")
    server.cdn["file"] = (200, b"x", {"Set-Cookie": "id=1"})

    await _download()
    await _download()

    assert all("cookie" not in headers for _, headers in server.seen)


@pytest.mark.parametrize(
    "address",
    [
        "https://release-assets.githubusercontent.com/a/b?sig=c%2Fd",
        "https://objects.githubusercontent.com/a",
        "https://objects.githubusercontent.com:443/a",
    ],
)
def test_the_asset_hosts_are_allowed(address: str) -> None:
    assert github.asset_location_allowed(yarl.URL(address, encoded=True))


@pytest.mark.parametrize(
    "address",
    [
        "http://objects.githubusercontent.com/a",
        "https://objects.githubusercontent.com:8443/a",
        "https://example.com/a",
        "https://githubusercontent.com/a",
        "https://evil.objects.githubusercontent.com/a",
        "https://objects.githubusercontent.com.example.com/a",
        "https://raw.githubusercontent.com/a",
        "https://api.github.com/a",
        "https://user:word@objects.githubusercontent.com/a",
        "https://objects.githubusercontent.com@example.com/a",
        "//objects.githubusercontent.com/a",
        "/a",
        "ftp://objects.githubusercontent.com/a",
    ],
)
def test_every_other_address_is_refused(address: str) -> None:
    assert not github.asset_location_allowed(yarl.URL(address, encoded=True))


@pytest.mark.parametrize(
    "location",
    [
        "https://example.com/asset",
        "http://objects.githubusercontent.com/asset",
        "",
    ],
)
async def test_a_redirect_elsewhere_is_refused(
    server: FakeGitHub, location: str, outside_lookups: list[str]
) -> None:
    server.redirects[1] = (302, location)

    with pytest.raises(UpdateError, match="redirect") as caught:
        await _download()

    _clean(caught.value)
    assert len(server.seen) == 1
    assert not outside_lookups


async def test_a_plain_http_redirect_is_refused(server: FakeGitHub) -> None:
    server.redirects[1] = (302, f"{server.base}/cdn/file")
    server.cdn["file"] = (200, b"x", {})

    with pytest.raises(UpdateError, match="redirect"):
        await _download()

    assert len(server.seen) == 1


async def test_a_second_redirect_is_refused(
    server: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    _allow_local(monkeypatch)
    server.redirects[1] = (302, f"{server.base}/cdn/first")
    server.cdn["first"] = (302, b"", {"Location": f"{server.base}/cdn/second"})

    with pytest.raises(UpdateError, match="302") as caught:
        await _download()

    _clean(caught.value)
    assert [path for path, _ in server.seen] == [f"{ASSETS}/1", "/cdn/first"]


@pytest.mark.parametrize("status", [301, 303, 307, 308, 401, 403, 404, 500])
async def test_other_answers_to_an_asset_request_are_refused(
    server: FakeGitHub, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    _allow_local(monkeypatch)
    server.redirects[1] = (status, f"{server.base}/cdn/file")
    server.cdn["file"] = (200, b"x", {})

    with pytest.raises(UpdateError, match=str(status)) as caught:
        await _download()

    _clean(caught.value)
    assert len(server.seen) == 1


@pytest.mark.parametrize(
    ("status", "advice"),
    [
        (401, "GITHUB_UPDATE_TOKEN"),
        (403, "later"),
        (404, "No published release"),
        (302, "302"),
        (500, "500"),
    ],
)
async def test_a_refused_release_request_says_what_to_do(
    server: FakeGitHub, status: int, advice: str
) -> None:
    server.release_status = status

    with pytest.raises(UpdateError, match=advice) as caught:
        await github.latest_release(TOKEN)

    _clean(caught.value)


async def test_a_file_over_its_limit_is_refused(server: FakeGitHub) -> None:
    server.files[1] = b"x" * 101

    with pytest.raises(UpdateError, match="larger") as caught:
        await _download(limit=100)

    _clean(caught.value)


async def test_nothing_past_the_limit_is_written(server: FakeGitHub) -> None:
    server.files[1] = b"x" * 500_000
    sink = io.BytesIO()

    with pytest.raises(UpdateError, match="larger"):
        await github.download_asset(TOKEN, 1, 100_000, sink.write)

    assert len(sink.getvalue()) <= 100_000


@pytest.mark.usefixtures("server")
async def test_a_release_answer_over_the_cap_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(github, "MAX_JSON", 50)

    with pytest.raises(UpdateError, match="larger"):
        await github.latest_release(TOKEN)


async def test_an_answer_that_is_not_json_is_refused(
    server: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    server.cdn["page"] = (200, b"<html>", {})
    monkeypatch.setattr(github, "LATEST_PATH", "/cdn/page")

    with pytest.raises(UpdateError, match="JSON"):
        await github.latest_release(TOKEN)


async def test_an_unreachable_server_gives_a_clean_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeGitHub()
    await fake.start(monkeypatch)
    await fake.stop()

    with pytest.raises(UpdateError, match="GitHub") as caught:
        await github.latest_release(TOKEN)

    _clean(caught.value)
    assert caught.value.__suppress_context__


@pytest.mark.parametrize("token", [None, "", "   "])
async def test_a_missing_token_is_refused_before_any_request(
    server: FakeGitHub, token: str | None
) -> None:
    with pytest.raises(UpdateError, match="GITHUB_UPDATE_TOKEN"):
        await github.latest_release(token)

    assert not server.seen


async def test_a_token_that_cannot_be_sent_is_not_echoed(
    server: FakeGitHub,
) -> None:
    with pytest.raises(UpdateError, match="GITHUB_UPDATE_TOKEN") as caught:
        await github.latest_release(f"{TOKEN}\r\nX: y")

    _clean(caught.value)
    assert not server.seen


@pytest.mark.usefixtures("server")
async def test_proxy_settings_are_ignored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:1")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)

    assert await github.latest_release(TOKEN)


def test_the_fixed_addresses() -> None:
    assert github.API_URL == "https://api.github.com"
    assert github.REPOSITORY == "VulnRadar/ModMail-Bot"
    assert github.TIMEOUT.connect == 10
    assert github.TIMEOUT.sock_read == 30
    assert github.TIMEOUT.total == 300
