"""Throwaway keys, release files and a stand-in for GitHub."""

import base64
import hashlib
import json
import shutil
import subprocess
import zipfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any, final

import pytest
from aiohttp import web

from core.updater import github

NAMESPACE = "modmail-release"
ASSETS = "/repos/VulnRadar/ModMail-Bot/releases/assets"
LATEST = "/repos/VulnRadar/ModMail-Bot/releases/latest"


def ssh_keygen() -> str:
    """Find ssh-keygen, or skip the test that needs it."""
    found = shutil.which("ssh-keygen")
    if found is None:
        pytest.skip("ssh-keygen is not installed")
    return found


def make_key(folder: Path, name: str = "release") -> tuple[Path, str]:
    """Create a throwaway Ed25519 key and return it with its public line."""
    key = folder / name
    subprocess.run(  # noqa: S603 (fixed program, test arguments)
        [ssh_keygen(), "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
        check=True,
        capture_output=True,
    )
    return key, key.with_suffix(".pub").read_text(encoding="utf-8").strip()


def unused_public_line() -> str:
    """Build a public line for a key that signed nothing."""
    kind = b"ssh-ed25519"
    blob = len(kind).to_bytes(4) + kind + (32).to_bytes(4) + bytes(range(32))
    return "ssh-ed25519 " + base64.b64encode(blob).decode()


def sign(
    key: Path,
    message: bytes,
    namespace: str = NAMESPACE,
    options: Iterable[str] = (),
) -> bytes:
    """Sign a message the way the release tool does."""
    done = subprocess.run(  # noqa: S603 (fixed program, test arguments)
        [
            ssh_keygen(),
            "-Y",
            "sign",
            "-n",
            namespace,
            "-f",
            str(key),
            *options,
        ],
        input=message,
        check=True,
        capture_output=True,
    )
    return done.stdout


def manifest_data(version: str = "1.1.0", **changes: object) -> dict[str, Any]:
    """Build the contents of a release.json."""
    data: dict[str, Any] = {
        "name": "modmail",
        "version": version,
        "tag": f"v{version}",
        "asset": f"modmail-{version}.zip",
        "sha256": "0" * 64,
        "size": 1234,
        "min_launcher": 1,
    }
    data.update(changes)
    return data


def release_data(version: str = "1.1.0", **changes: object) -> dict[str, Any]:
    """Build what GitHub says about a release."""
    names = [f"modmail-{version}.zip", "release.json", "release.json.sig"]
    data: dict[str, Any] = {
        "tag_name": f"v{version}",
        "name": f"v{version}",
        "draft": False,
        "prerelease": False,
        "assets": [
            {"id": number, "name": name}
            for number, name in enumerate(names, start=1)
        ],
    }
    data.update(changes)
    return data


def source_files(version: str = "1.1.0") -> dict[str, str]:
    """List the files of a very small release."""
    project = f'[project]\nname = "modmail"\nversion = "{version}"\n'
    return {
        "pyproject.toml": project,
        "main.py": "print('hello')\n",
        "requirements.txt": "# nothing to install\n",
        "core/__init__.py": "",
    }


def build_zip(
    path: Path,
    version: str = "1.1.0",
    extra: Iterable[tuple[str | zipfile.ZipInfo, bytes]] = (),
    files: dict[str, str] | None = None,
) -> Path:
    """Write a release archive, optionally with extra raw entries."""
    contents = source_files(version) if files is None else files
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in contents.items():
            archive.writestr(f"modmail-{version}/{name}", text)
        for entry, data in extra:
            archive.writestr(entry, data)
    return path


def published(
    folder: Path, version: str = "1.1.0"
) -> tuple[dict[str, bytes], str]:
    """Build the three signed assets of a release and its public key."""
    archive = build_zip(folder / "release.zip", version).read_bytes()
    manifest = json.dumps(
        manifest_data(
            version,
            sha256=hashlib.sha256(archive).hexdigest(),
            size=len(archive),
        )
    ).encode()
    key, public = make_key(folder)
    return {
        f"modmail-{version}.zip": archive,
        "release.json": manifest,
        "release.json.sig": sign(key, manifest),
    }, public


@final
class FakeGitHub:
    """The two API addresses the updater uses, plus an asset host."""

    def __init__(self) -> None:
        """Start with no release."""
        self.release: object = release_data()
        self.release_status = 200
        self.files: dict[int, bytes] = {}
        self.redirects: dict[int, tuple[int, str]] = {}
        self.cdn: dict[str, tuple[int, bytes, dict[str, str]]] = {}
        self.seen: list[tuple[str, dict[str, str]]] = []
        self.raw: list[str] = []
        self.base = ""
        self._runner: web.AppRunner | None = None

    def publish(
        self, assets: dict[str, bytes], version: str = "1.1.0"
    ) -> None:
        """Offer these three files as the latest release."""
        self.release = release_data(version)
        names = [f"modmail-{version}.zip", "release.json", "release.json.sig"]
        self.files = {
            number: assets[name] for number, name in enumerate(names, start=1)
        }

    def _note(self, request: web.Request) -> None:
        sent = request.headers.items()
        headers = {name.lower(): value for name, value in sent}
        self.seen.append((request.path, headers))
        self.raw.append(request.raw_path)

    async def _latest(self, request: web.Request) -> web.Response:
        self._note(request)
        return web.json_response(self.release, status=self.release_status)

    async def _asset(self, request: web.Request) -> web.Response:
        self._note(request)
        number = int(request.match_info["number"])
        if number in self.redirects:
            status, location = self.redirects[number]
            return web.Response(status=status, headers={"Location": location})
        if number not in self.files:
            return web.Response(status=404)
        return web.Response(body=self.files[number])

    async def _download(self, request: web.Request) -> web.Response:
        self._note(request)
        status, body, headers = self.cdn[request.match_info["name"]]
        return web.Response(status=status, body=body, headers=headers)

    async def start(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Listen on this machine and point the updater here."""
        app = web.Application()
        app.router.add_get(LATEST, self._latest)
        app.router.add_get(ASSETS + "/{number}", self._asset)
        app.router.add_get("/cdn/{name}", self._download)
        self._runner = web.AppRunner(app, shutdown_timeout=1)
        await self._runner.setup()
        await web.TCPSite(self._runner, "127.0.0.1", 0).start()
        self.base = f"http://127.0.0.1:{self._runner.addresses[0][1]}"
        monkeypatch.setattr(github, "API_URL", self.base)

    async def stop(self) -> None:
        """Stop listening."""
        if self._runner:
            await self._runner.cleanup()
