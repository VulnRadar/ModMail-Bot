"""Rules a release must meet before any of its code is downloaded."""

import json
import re
from dataclasses import dataclass
from typing import cast

from core.updater import UpdateError
from launcher import parse_version

NAME = "modmail"
MANIFEST = "release.json"
SIGNATURE = "release.json.sig"
MAX_ARCHIVE = 50 * 1024 * 1024
_SHA256 = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class Manifest:
    """
    The signed description of a release.

    Attributes
    ----------
    version : str
        The version released.
    asset : str
        The name of the code archive.
    sha256 : str
        The archive's hash.
    size : int
        The archive's size in bytes.
    min_launcher : int
        The oldest launcher that can run it.
    """

    version: str
    asset: str
    sha256: str
    size: int
    min_launcher: int


def asset_names(version: str) -> tuple[str, str, str]:
    """
    Name the three files of a release.

    Parameters
    ----------
    version : str
        The version released.

    Returns
    -------
    tuple of str
        The archive, the manifest and the signature.
    """
    return f"{NAME}-{version}.zip", MANIFEST, SIGNATURE


_AGAIN = "Build and upload the release files again with tools/release.py."


def _refused(problem: str) -> UpdateError:
    return UpdateError(f"{problem} {_AGAIN}")


def _object(value: object, what: str) -> dict[str, object]:
    if not isinstance(value, dict):
        problem = f"{what} is not an object."
        raise _refused(problem)
    return cast("dict[str, object]", value)


def parse(data: bytes) -> Manifest:
    """
    Read ``release.json``. Its signature must have been checked first.

    Parameters
    ----------
    data : bytes
        The file.

    Returns
    -------
    Manifest
        What it says.

    Raises
    ------
    UpdateError
        If any rule is broken.
    """
    try:
        loaded = cast("object", json.loads(data))
    except (ValueError, RecursionError):
        problem = "release.json is not readable JSON."
        raise _refused(problem) from None
    fields = _object(loaded, MANIFEST)
    version = fields.get("version")
    if not isinstance(version, str) or parse_version(version) is None:
        problem = "release.json has no version such as 1.2.3."
        raise _refused(problem)
    asset = asset_names(version)[0]
    for name, expected in (
        ("name", NAME),
        ("tag", f"v{version}"),
        ("asset", asset),
    ):
        if fields.get(name) != expected:
            problem = f'"{name}" in release.json must be "{expected}".'
            raise _refused(problem)
    sha256 = fields.get("sha256")
    if not isinstance(sha256, str) or not _SHA256.fullmatch(sha256):
        problem = '"sha256" in release.json is not a SHA-256.'
        raise _refused(problem)
    size = fields.get("size")
    if type(size) is not int or not 0 < size <= MAX_ARCHIVE:
        problem = f'"size" in release.json must be 1 to {MAX_ARCHIVE} bytes.'
        raise _refused(problem)
    min_launcher = fields.get("min_launcher")
    if type(min_launcher) is not int or min_launcher < 1:
        problem = '"min_launcher" in release.json must be 1 or more.'
        raise _refused(problem)
    return Manifest(version, asset, sha256, size, min_launcher)


def tagged_version(data: object) -> str:
    """
    Read the version from a release's tag, before checking anything else.

    Parameters
    ----------
    data : object
        The decoded API answer.

    Returns
    -------
    str
        The version.

    Raises
    ------
    UpdateError
        If the tag is not like v1.2.3.
    """
    tag = _object(data, "GitHub's answer").get("tag_name")
    if (
        not isinstance(tag, str)
        or not tag.startswith("v")
        or parse_version(tag[1:]) is None
    ):
        problem = "The latest release is not tagged like v1.2.3."
        raise _refused(problem)
    return tag[1:]


def read_release(data: object) -> tuple[str, dict[str, int]]:
    """
    Check what GitHub says about a release.

    Parameters
    ----------
    data : object
        The decoded API answer.

    Returns
    -------
    str
        The version, taken from the tag.
    dict
        The asset ID of each of the three files.

    Raises
    ------
    UpdateError
        If the release is not a finished release with exactly those files.
    """
    version = tagged_version(data)
    tag = f"v{version}"
    fields = _object(data, "GitHub's answer")
    if fields.get("name") != tag:
        problem = f"The title of release {tag} must be {tag}."
        raise _refused(problem)
    if not (
        fields.get("draft") is False and fields.get("prerelease") is False
    ):
        problem = f"Release {tag} is a draft or a prerelease."
        raise _refused(problem)
    names = asset_names(version)
    listed = fields.get("assets")
    entries = cast("list[object]", listed) if isinstance(listed, list) else []
    found: dict[str, int] = {}
    for entry in entries:
        asset = _object(entry, "An asset")
        name, number = asset.get("name"), asset.get("id")
        if isinstance(name, str) and type(number) is int:
            found[name] = number
    if len(entries) != len(names) or set(found) != set(names):
        problem = f"Release {tag} must have exactly {', '.join(names)}."
        raise _refused(problem)
    return version, found


def is_newer(version: str, running: str) -> bool:
    """
    Check that a version is strictly higher than the running one.

    Parameters
    ----------
    version : str
        The version offered.
    running : str
        The version running now.

    Returns
    -------
    bool
        True if it is higher.

    Raises
    ------
    UpdateError
        If either is not a version such as 1.2.3.
    """
    offered, current = parse_version(version), parse_version(running)
    if offered is None or current is None:
        message = (
            f"Cannot compare {version!r} with {running!r}. The version in "
            "pyproject.toml must look like 1.2.3."
        )
        raise UpdateError(message)
    return offered > current
