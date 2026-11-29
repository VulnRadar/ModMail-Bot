"""
Fetch the latest release and its files from GitHub.

The token is sent to the API host only. Errors carry no addresses and no
headers, and are raised without the original exception, which holds both.
"""

import contextlib
import json
from collections.abc import Callable, Generator
from http import HTTPStatus
from typing import cast

import aiohttp
from yarl import URL

from core.updater import UpdateError

API_URL = "https://api.github.com"
REPOSITORY = "VulnRadar/ModMail-Bot"
LATEST_PATH = f"/repos/{REPOSITORY}/releases/latest"
ASSETS_PATH = f"/repos/{REPOSITORY}/releases/assets"
ASSET_HOSTS = frozenset(
    {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}
)
TIMEOUT = aiohttp.ClientTimeout(total=300, connect=10, sock_read=30)
MAX_JSON = 1024 * 1024
_CHUNK = 64 * 1024
_HTTPS_PORT = 443
_ADVICE = {
    401: "Put a new GITHUB_UPDATE_TOKEN in .env and restart.",
    403: "The token may lack access. If not, try again later.",
    404: "No published release found, or the token cannot see it.",
    429: "Too many requests. Try again later.",
}


def asset_location_allowed(url: URL) -> bool:
    """
    Check where a download may be redirected to.

    Parameters
    ----------
    url : URL
        The address GitHub sent.

    Returns
    -------
    bool
        True for HTTPS on the default port of a GitHub asset host.
    """
    return (
        url.scheme == "https"
        and url.raw_host in ASSET_HOSTS
        and url.port == _HTTPS_PORT
        and url.raw_user is None
        and url.raw_password is None
    )


def _headers(token: str | None, accept: str) -> dict[str, str]:
    cleaned = (token or "").strip()
    if not cleaned:
        message = (
            "GITHUB_UPDATE_TOKEN is not set. Create a fine-grained token "
            "that can read this repository's contents, put it in .env and "
            "restart."
        )
        raise UpdateError(message)
    if not (cleaned.isascii() and cleaned.isprintable()) or " " in cleaned:
        message = (
            "GITHUB_UPDATE_TOKEN in .env holds characters a token cannot "
            "have. Copy it again and restart."
        )
        raise UpdateError(message)
    return {
        "Authorization": f"Bearer {cleaned}",
        "Accept": accept,
        "User-Agent": "modmail-updater",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _session() -> aiohttp.ClientSession:
    # No proxy or netrc settings from the environment, and no cookies.
    return aiohttp.ClientSession(
        trust_env=False, timeout=TIMEOUT, cookie_jar=aiohttp.DummyCookieJar()
    )


def _refused(status: int) -> UpdateError:
    advice = _ADVICE.get(status, "Try again later.")
    return UpdateError(f"GitHub answered {status}. {advice}")


@contextlib.contextmanager
def _talking() -> Generator[None]:
    try:
        yield
    except TimeoutError:
        message = "GitHub did not answer in time. Try again later."
        raise UpdateError(message) from None
    except (aiohttp.ClientError, ValueError) as error:
        message = (
            f"The connection to GitHub failed ({type(error).__name__}). "
            "Try again later."
        )
        raise UpdateError(message) from None


async def _copy(
    reply: aiohttp.ClientResponse,
    limit: int,
    write: Callable[[bytes], object],
) -> None:
    total = 0
    async for chunk in reply.content.iter_chunked(_CHUNK):
        total += len(chunk)
        if total > limit:
            message = (
                f"A file from GitHub is larger than the {limit} bytes "
                "allowed. Check the release."
            )
            raise UpdateError(message)
        write(chunk)


async def latest_release(token: str | None) -> object:
    """
    Ask for the latest published release.

    Parameters
    ----------
    token : str or None
        The GitHub token.

    Returns
    -------
    object
        The decoded answer, still unchecked.

    Raises
    ------
    UpdateError
        If GitHub cannot be asked or does not give an answer.
    """
    headers = _headers(token, "application/vnd.github+json")
    body = bytearray()
    with _talking():
        async with (
            _session() as session,
            session.get(
                API_URL + LATEST_PATH, headers=headers, allow_redirects=False
            ) as reply,
        ):
            if reply.status != HTTPStatus.OK:
                raise _refused(reply.status)
            await _copy(reply, MAX_JSON, body.extend)
    try:
        return cast("object", json.loads(bytes(body)))
    except (ValueError, RecursionError):
        message = "GitHub's answer was not readable JSON. Try again later."
        raise UpdateError(message) from None


async def download_asset(
    token: str | None,
    asset_id: int,
    limit: int,
    write: Callable[[bytes], object],
) -> None:
    """
    Download one file of a release.

    Parameters
    ----------
    token : str or None
        The GitHub token.
    asset_id : int
        The file's ID.
    limit : int
        The most bytes to accept.
    write : callable
        Receives the file in pieces.

    Raises
    ------
    UpdateError
        If the file cannot be fetched safely or is too large.
    """
    headers = _headers(token, "application/octet-stream")
    with _talking():
        async with _session() as session:
            async with session.get(
                f"{API_URL}{ASSETS_PATH}/{asset_id}",
                headers=headers,
                allow_redirects=False,
            ) as reply:
                if reply.status == HTTPStatus.OK:
                    await _copy(reply, limit, write)
                    return
                if reply.status != HTTPStatus.FOUND:
                    raise _refused(reply.status)
                # Kept exactly as sent: the address carries a signature.
                location = URL(reply.headers.get("Location", ""), encoded=True)
            if not asset_location_allowed(location):
                message = (
                    "GitHub sent a redirect to an address that is not "
                    "allowed, so it was not followed. Try again later."
                )
                raise UpdateError(message)
            # No token, no cookies and no further redirect.
            async with session.get(location, allow_redirects=False) as reply:
                if reply.status != HTTPStatus.OK:
                    raise _refused(reply.status)
                await _copy(reply, limit, write)
