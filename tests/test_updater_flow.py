"""From the latest release to a trial recorded for the launcher."""

import asyncio
import hashlib
import json
import shutil
from collections.abc import AsyncGenerator, Callable
from pathlib import Path
from typing import Any

import pytest

import launcher
from core.updater import UpdateError, flow, github
from tests.launcher_helpers import add_release, make_home, set_state
from tests.updater_helpers import (
    FakeGitHub,
    manifest_data,
    published,
    release_data,
    sign,
    source_files,
    unused_public_line,
)

ROOT = Path(__file__).resolve().parent.parent
TOKEN = "not-a-real-token"  # noqa: S105 (not a real token)


@pytest.fixture
async def server(
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[FakeGitHub]:
    fake = FakeGitHub()
    await fake.start(monkeypatch)
    yield fake
    await fake.stop()


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """Make a server folder with a launcher and nothing left to install."""
    folder = make_home(tmp_path)
    shutil.copy(ROOT / "launcher.py", folder / "launcher.py")
    listed = tmp_path / "listed.txt"
    listed.write_bytes(source_files()["requirements.txt"].encode())
    digest = launcher.packages_digest(listed)
    # An existing packages folder is reused, so no pip and no network.
    (folder / "updater" / "deps" / digest).mkdir(parents=True)
    return folder


def _release(
    tmp_path: Path, server: FakeGitHub, version: str = "1.1.0"
) -> tuple[dict[str, bytes], str]:
    folder = tmp_path / "published"
    folder.mkdir(exist_ok=True)
    assets, public = published(folder, version)
    server.publish(assets, version)
    return assets, public


def _staging(home: Path) -> list[Path]:
    return list((home / "updater" / "staging").glob("*"))


async def test_a_newer_signed_release_is_found(
    tmp_path: Path, server: FakeGitHub
) -> None:
    _, public = _release(tmp_path, server)

    found = await flow.find_update(TOKEN, [public], "1.0.0")

    assert found is not None
    assert found.manifest.version == "1.1.0"
    assert found.asset_id == 1


@pytest.mark.parametrize("running", ["1.1.0", "1.2.0"])
async def test_nothing_is_downloaded_when_up_to_date(
    tmp_path: Path, server: FakeGitHub, running: str
) -> None:
    _, public = _release(tmp_path, server)

    assert await flow.find_update(TOKEN, [public], running) is None

    assert len(server.seen) == 1


async def test_an_older_release_without_files_is_simply_not_newer(
    server: FakeGitHub,
) -> None:
    server.release = release_data("1.0.0", assets=[])

    found = await flow.find_update(TOKEN, [unused_public_line()], "1.0.0")

    assert found is None


async def test_without_a_trusted_key_nothing_is_asked(
    server: FakeGitHub,
) -> None:
    with pytest.raises(UpdateError, match="No trusted key configured"):
        await flow.find_update(TOKEN, [], "1.0.0")

    assert not server.seen


async def test_a_changed_manifest_is_refused(
    tmp_path: Path, server: FakeGitHub
) -> None:
    _, public = _release(tmp_path, server)
    server.files[2] = server.files[2].replace(b'"size": ', b'"size": 1')

    with pytest.raises(UpdateError, match="does not match"):
        await flow.find_update(TOKEN, [public], "1.0.0")


async def test_an_older_manifest_under_a_newer_tag_is_refused(
    tmp_path: Path, server: FakeGitHub
) -> None:
    assets, public = _release(tmp_path, server)
    renamed = dict(assets)
    renamed["modmail-1.2.0.zip"] = renamed.pop("modmail-1.1.0.zip")
    server.publish(renamed, "1.2.0")

    with pytest.raises(UpdateError, match=r"1\.1\.0"):
        await flow.find_update(TOKEN, [public], "1.0.0")


async def test_an_install_ends_with_a_trial_recorded(
    tmp_path: Path, server: FakeGitHub, home: Path
) -> None:
    _, public = _release(tmp_path, server)
    found = await flow.find_update(TOKEN, [public], "1.0.0")
    assert found

    await flow.install(home, found, TOKEN, 1)

    state = json.loads((home / "updater" / "state.json").read_text())
    assert state["trial"] == {"version": "1.1.0", "attempts": 0}
    assert state["current"] is None
    release = home / "updater" / "releases" / "1.1.0"
    assert (release / "main.py").read_text() == "print('hello')\n"
    assert (release / "meta.json").is_file()
    assert not _staging(home)


def _other_bytes(data: bytes) -> bytes:
    return data[:-1] + b"x"


def _shorter(data: bytes) -> bytes:
    return data[:-1]


def _longer(data: bytes) -> bytes:
    return data + b"x"


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (_other_bytes, "SHA-256"),
        (_shorter, "size"),
        (_longer, "larger"),
    ],
)
async def test_a_download_that_differs_from_the_manifest_is_refused(
    tmp_path: Path,
    server: FakeGitHub,
    home: Path,
    change: Callable[[bytes], bytes],
    reason: str,
) -> None:
    _, public = _release(tmp_path, server)
    found = await flow.find_update(TOKEN, [public], "1.0.0")
    assert found
    server.files[1] = change(server.files[1])

    with pytest.raises(UpdateError, match=reason):
        await flow.install(home, found, TOKEN, 1)

    assert not (home / "updater" / "state.json").exists()
    assert not (home / "updater" / "releases").exists()
    assert not _staging(home)


async def test_an_unsafe_archive_changes_nothing(
    tmp_path: Path, server: FakeGitHub, home: Path
) -> None:
    assets, _ = _release(tmp_path, server)
    bad = b"not a zip"
    manifest = json.dumps(
        manifest_data(sha256=hashlib.sha256(bad).hexdigest(), size=len(bad))
    ).encode()
    key = tmp_path / "published" / "release"
    assets.update(
        {
            "modmail-1.1.0.zip": bad,
            "release.json": manifest,
            "release.json.sig": sign(key, manifest),
        }
    )
    server.publish(assets)
    public = key.with_suffix(".pub").read_text()
    found = await flow.find_update(TOKEN, [public], "1.0.0")
    assert found

    with pytest.raises(UpdateError, match="could not"):
        await flow.install(home, found, TOKEN, 1)

    assert not (home / "updater" / "state.json").exists()
    assert not _staging(home)


def _offer(**changes: object) -> flow.Release:
    values: dict[str, Any] = {
        "version": "1.1.0",
        "asset": "modmail-1.1.0.zip",
        "sha256": "0" * 64,
        "size": 1,
        "min_launcher": 1,
    }
    values.update(changes)
    return flow.Release(flow.Manifest(**values), 1)


async def test_a_release_needing_a_newer_launcher_is_refused(
    home: Path, server: FakeGitHub
) -> None:
    with pytest.raises(UpdateError, match=r"launcher\.py"):
        await flow.install(home, _offer(min_launcher=2), TOKEN, 1)

    assert not server.seen


async def test_nothing_is_installed_while_a_trial_waits(
    home: Path, server: FakeGitHub
) -> None:
    set_state(home, trial="1.0.5")

    with pytest.raises(UpdateError, match="trial"):
        await flow.install(home, _offer(), TOKEN, 1)

    assert not server.seen


async def test_only_one_update_runs_at_a_time(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started, release = asyncio.Event(), asyncio.Event()

    async def slow(*_: object) -> None:
        started.set()
        await release.wait()
        message = "stopped by the test"
        raise UpdateError(message)

    monkeypatch.setattr(github, "download_asset", slow)
    first = asyncio.create_task(flow.install(home, _offer(), TOKEN, 1))
    await started.wait()

    with pytest.raises(UpdateError, match="already running"):
        await flow.install(home, _offer(), TOKEN, 1)
    with pytest.raises(UpdateError, match="already running"):
        await flow.rollback(home)

    release.set()
    with pytest.raises(UpdateError, match="stopped by the test"):
        await first
    with pytest.raises(UpdateError, match="stopped by the test"):
        await flow.install(home, _offer(), TOKEN, 1)


_FAILING_LAUNCHER = """\
import json, os, sys
from pathlib import Path
home = Path(__file__).parent
(home / "seen.json").write_text(json.dumps(dict(os.environ)))
if (home / "commit").exists():
    (home / "updater" / "state.json").write_text(json.dumps({
        "schema": 1, "current": None, "previous": None,
        "previous_set": False,
        "trial": {"version": "1.1.0", "attempts": 0},
    }))
print("pip could not find a wheel", file=sys.stderr)
sys.exit(1)
"""


async def _staging_with(
    tmp_path: Path, server: FakeGitHub, home: Path
) -> None:
    _, public = _release(tmp_path, server)
    (home / "launcher.py").write_text(_FAILING_LAUNCHER)
    found = await flow.find_update(TOKEN, [public], "1.0.0")
    assert found
    await flow.install(home, found, TOKEN, 1)


async def test_a_failed_stage_says_why_and_changes_nothing(
    tmp_path: Path,
    server: FakeGitHub,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (
        "DEVELOPER_TOKEN",
        "DB_PASSWORD",
        "GITHUB_UPDATE_TOKEN",
        "SOME_SERVICE_API_KEY",
        "ERROR_DSN",
    ):
        monkeypatch.setenv(name, "must-not-travel")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))

    with pytest.raises(UpdateError, match="find a wheel"):
        await _staging_with(tmp_path, server, home)

    seen = json.loads((home / "seen.json").read_text())
    assert "must-not-travel" not in seen.values()
    assert "PYTHONPATH" not in seen
    assert not (home / "updater" / "state.json").exists()
    assert not _staging(home)


async def test_a_stage_that_committed_counts_as_installed(
    tmp_path: Path, server: FakeGitHub, home: Path
) -> None:
    (home / "commit").write_text("")

    await _staging_with(tmp_path, server, home)

    assert launcher.read_state(home).trial == launcher.Trial("1.1.0", 0)


async def test_a_stage_that_takes_too_long_is_stopped(
    tmp_path: Path,
    server: FakeGitHub,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, public = _release(tmp_path, server)
    (home / "launcher.py").write_text("import time\ntime.sleep(120)\n")
    monkeypatch.setattr(flow, "LAUNCHER_TIMEOUT", 0.5)
    found = await flow.find_update(TOKEN, [public], "1.0.0")
    assert found

    with pytest.raises(UpdateError, match="too long"):
        await flow.install(home, found, TOKEN, 1)

    assert not _staging(home)


async def test_a_missing_launcher_is_explained(
    tmp_path: Path, server: FakeGitHub, home: Path
) -> None:
    _, public = _release(tmp_path, server)
    (home / "launcher.py").unlink()
    found = await flow.find_update(TOKEN, [public], "1.0.0")
    assert found

    with pytest.raises(UpdateError, match=r"launcher\.py"):
        await flow.install(home, found, TOKEN, 1)


async def test_a_rollback_that_was_saved_counts(home: Path) -> None:
    (home / "launcher.py").write_text(_FAILING_LAUNCHER)
    (home / "commit").write_text("")

    await flow.rollback(home)

    assert launcher.read_state(home).trial == launcher.Trial("1.1.0", 0)


async def test_rolling_back_goes_through_the_launcher(home: Path) -> None:
    add_release(home, "1.1.0")
    set_state(home, "1.1.0", None, previous_set=True)

    await flow.rollback(home)

    assert launcher.read_state(home) == launcher.State(
        previous="1.1.0", previous_set=True
    )


async def test_a_refused_rollback_says_why(home: Path) -> None:
    with pytest.raises(UpdateError, match="no previous"):
        await flow.rollback(home)


def test_a_corrupt_state_is_explained(home: Path) -> None:
    (home / "updater" / "state.json").write_text("{")

    with pytest.raises(UpdateError, match=r"state\.json"):
        flow.read_state(home)
