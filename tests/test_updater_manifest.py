"""What a release must say before anything is downloaded."""

import json
from typing import Any

import pytest

from core.updater import UpdateError, manifest
from tests.updater_helpers import manifest_data, release_data


def _encoded(data: object) -> bytes:
    return json.dumps(data).encode()


def test_a_good_manifest_is_read() -> None:
    found = manifest.parse(_encoded(manifest_data()))

    assert found.version == "1.1.0"
    assert found.asset == "modmail-1.1.0.zip"
    assert found.sha256 == "0" * 64
    assert found.size == 1234
    assert found.min_launcher == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"name": "other"},
        {"version": "1.1"},
        {"version": "01.1.0", "tag": "v01.1.0", "asset": "modmail-01.1.0.zip"},
        {"version": "1.1.0-rc1"},
        {
            "version": "1.1.0/..",
            "tag": "v1.1.0/..",
            "asset": "modmail-1.1.0/...zip",
        },
        {"version": 110},
        {"tag": "1.1.0"},
        {"tag": "v1.2.0"},
        {"asset": "other.zip"},
        {"asset": "../modmail-1.1.0.zip"},
        {"sha256": "0" * 63},
        {"sha256": "G" * 64},
        {"sha256": None},
        {"size": 0},
        {"size": -1},
        {"size": 50 * 1024 * 1024 + 1},
        {"size": "1234"},
        {"size": True},
        {"min_launcher": 0},
        {"min_launcher": "1"},
        {"min_launcher": True},
    ],
)
def test_a_manifest_breaking_a_rule_is_refused(
    changes: dict[str, Any],
) -> None:
    with pytest.raises(UpdateError):
        manifest.parse(_encoded(manifest_data(**changes)))


@pytest.mark.parametrize("missing", list(manifest_data()))
def test_a_missing_field_is_refused(missing: str) -> None:
    data = manifest_data()
    del data[missing]

    with pytest.raises(UpdateError):
        manifest.parse(_encoded(data))


@pytest.mark.parametrize(
    "text", [b"", b"[]", b'"text"', b"{", b"\xff", b"[" * 100_000]
)
def test_text_that_is_no_manifest_is_refused(text: bytes) -> None:
    with pytest.raises(UpdateError):
        manifest.parse(text)


def test_a_good_release_gives_the_version_and_asset_ids() -> None:
    version, assets = manifest.read_release(release_data())

    assert version == "1.1.0"
    assert assets == {
        "modmail-1.1.0.zip": 1,
        "release.json": 2,
        "release.json.sig": 3,
    }


def _assets(*names: str) -> list[dict[str, Any]]:
    return [{"id": number, "name": name} for number, name in enumerate(names)]


@pytest.mark.parametrize(
    "changes",
    [
        {"tag_name": "1.1.0", "name": "1.1.0"},
        {"tag_name": "latest", "name": "latest"},
        {"tag_name": None},
        {"name": "Release 1.1.0"},
        {"name": None},
        {"draft": True},
        {"prerelease": True},
        {"draft": None},
        {"assets": []},
        {"assets": None},
        {"assets": _assets("modmail-1.1.0.zip", "release.json")},
        {
            "assets": _assets(
                "modmail-1.1.0.zip",
                "release.json",
                "release.json.sig",
                "extra.txt",
            )
        },
        {"assets": _assets("modmail.zip", "release.json", "release.json.sig")},
        {
            "assets": _assets(
                "release.json", "release.json", "release.json.sig"
            )
        },
        {
            "assets": [
                {"id": "1", "name": "modmail-1.1.0.zip"},
                {"id": 2, "name": "release.json"},
                {"id": 3, "name": "release.json.sig"},
            ]
        },
        {"assets": ["modmail-1.1.0.zip", "release.json", "release.json.sig"]},
    ],
)
def test_a_release_breaking_a_rule_is_refused(changes: dict[str, Any]) -> None:
    with pytest.raises(UpdateError):
        manifest.read_release(release_data(**changes))


def test_a_reply_that_is_no_release_is_refused() -> None:
    with pytest.raises(UpdateError):
        manifest.read_release(["not", "a", "release"])


@pytest.mark.parametrize(
    ("version", "running", "newer"),
    [
        ("1.0.1", "1.0.0", True),
        ("1.10.0", "1.9.0", True),
        ("2.0.0", "1.99.99", True),
        ("1.0.0", "1.0.0", False),
        ("0.9.9", "1.0.0", False),
    ],
)
def test_only_a_strictly_higher_version_is_newer(
    version: str, running: str, newer: bool
) -> None:
    assert manifest.is_newer(version, running) is newer


def test_a_running_version_that_cannot_be_compared_is_refused() -> None:
    with pytest.raises(UpdateError, match="pyproject"):
        manifest.is_newer("1.1.0", "1.0.0.dev1")
