"""
Find a release, check it and hand it to the launcher.

Only ``launcher.py`` writes the update state. This module reads it and asks
the launcher in the server folder to make changes.
"""

import asyncio
import contextlib
import hashlib
import logging
import os
import secrets
import shutil
import sys
from collections.abc import AsyncGenerator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import launcher
from core.updater import UpdateError, extract, github, manifest, signature
from core.updater.manifest import Manifest

__all__ = (
    "Manifest",
    "Release",
    "find_update",
    "install",
    "read_state",
    "rollback",
)

_logger: logging.Logger = logging.getLogger(__name__)

# Longer than the launcher gives pip.
LAUNCHER_TIMEOUT: float = launcher.PIP_TIMEOUT + 60
_MAX_MANIFEST = 64 * 1024
_MAX_SIGNATURE = 16 * 1024
_busy = asyncio.Lock()


def _without_secrets(environment: Mapping[str, str]) -> dict[str, str]:
    # The launcher and pip have no use for secrets or the bot's packages.
    return {
        name: value
        for name, value in environment.items()
        if name != "PYTHONPATH"
        and not any(word in name.upper() for word in launcher.SECRET_WORDS)
    }


@dataclass(frozen=True)
class Release:
    """
    A newer release whose signature has been checked.

    Attributes
    ----------
    manifest : Manifest
        The signed description.
    asset_id : int
        Where to download the code.
    """

    manifest: Manifest
    asset_id: int


async def _small_file(token: str | None, asset_id: int, limit: int) -> bytes:
    data = bytearray()
    await github.download_asset(token, asset_id, limit, data.extend)
    return bytes(data)


async def find_update(
    token: str | None, signers: Sequence[str], running: str
) -> Release | None:
    """
    Look for a newer release and check its signed manifest.

    Parameters
    ----------
    token : str or None
        The GitHub token.
    signers : sequence of str
        The trusted public key lines.
    running : str
        The running version.

    Returns
    -------
    Release or None
        The newer release, or None if the running version is the newest.

    Raises
    ------
    UpdateError
        If there is no trusted key or the release cannot be accepted.
    """
    # Say what is missing before asking GitHub anything.
    signature.trusted_keys(signers)
    latest = await github.latest_release(token)
    # An older release is nothing to install, whatever files it has.
    if not manifest.is_newer(manifest.tagged_version(latest), running):
        return None
    version, assets = manifest.read_release(latest)
    archive, described, signed = manifest.asset_names(version)
    data = await _small_file(token, assets[described], _MAX_MANIFEST)
    seal = await _small_file(token, assets[signed], _MAX_SIGNATURE)
    signature.verify(data, seal, signers)
    found = manifest.parse(data)
    if found.version != version:
        message = (
            f"release.json is for version {found.version}, but the release "
            f"is tagged v{version}. Build and upload its files again with "
            "tools/release.py."
        )
        raise UpdateError(message)
    return Release(found, assets[archive])


def read_state(home: Path) -> launcher.State:
    """
    Read what the launcher is set to run.

    Parameters
    ----------
    home : Path
        The server folder.

    Returns
    -------
    launcher.State
        The state.

    Raises
    ------
    UpdateError
        If the state file cannot be used.
    """
    try:
        return launcher.read_state(home)
    except launcher.LauncherError as error:
        raise UpdateError(str(error)) from error


@contextlib.asynccontextmanager
async def _one_at_a_time() -> AsyncGenerator[None]:
    if _busy.locked():
        message = "An update is already running. Wait for it to finish."
        raise UpdateError(message)
    async with _busy:
        yield


async def _run_launcher(home: Path, *arguments: str) -> None:
    program = home / "launcher.py"
    if not program.is_file():
        message = (
            "launcher.py is missing from the server folder. Upload it again."
        )
        raise UpdateError(message)
    command = arguments[0]
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-s",
        "-B",
        str(program),
        *arguments,
        cwd=home,
        env=_without_secrets(os.environ),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        async with asyncio.timeout(LAUNCHER_TIMEOUT):
            output, _ = await process.communicate()
    except TimeoutError:
        process.kill()
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(10):
                await process.wait()
        message = (
            f"launcher.py {command} took too long and was stopped. Try "
            "again, and see the console for details."
        )
        raise UpdateError(message) from None
    text = output.decode(errors="replace").strip()
    _logger.info("launcher.py %s said:\n%s", command, text)
    if process.returncode != 0:
        last = "\n".join(text.splitlines()[-5:])[-1500:]
        message = f"launcher.py {command} failed:\n{last}"
        raise UpdateError(message)


async def _download(
    token: str | None, release: Release, archive: Path
) -> None:
    wanted = release.manifest
    await asyncio.to_thread(archive.parent.mkdir, parents=True)
    digest = hashlib.sha256()
    with await asyncio.to_thread(archive.open, "xb") as file:

        def write(chunk: bytes) -> None:
            file.write(chunk)
            digest.update(chunk)

        await github.download_asset(
            token, release.asset_id, wanted.size, write
        )
        size = file.tell()
    if size != wanted.size:
        message = (
            f"The download has the wrong size ({size} bytes, not "
            f"{wanted.size}). Try again."
        )
        raise UpdateError(message)
    if digest.hexdigest() != wanted.sha256:
        message = (
            "The download's SHA-256 does not match the signed manifest. Try "
            "again, and check the release if it keeps happening."
        )
        raise UpdateError(message)


async def _stage(home: Path, code: Path, version: str) -> None:
    try:
        await _run_launcher(home, "stage", str(code), version)
    except UpdateError:
        # Writing the trial is the commit. If it happened, it is installed.
        trial = read_state(home).trial
        if trial is None or trial.version != version:
            raise


async def install(
    home: Path, release: Release, token: str | None, launcher_version: int
) -> None:
    """
    Download, check and unpack a release, then record it for a trial.

    The bot must restart afterwards for the launcher to try it.

    Parameters
    ----------
    home : Path
        The server folder.
    release : Release
        What :func:`find_update` returned.
    token : str or None
        The GitHub token.
    launcher_version : int
        The version of the running launcher.

    Raises
    ------
    UpdateError
        If the release was not installed. Nothing the launcher runs has
        changed then.
    """
    wanted = release.manifest
    if wanted.min_launcher > launcher_version:
        message = (
            f"Version {wanted.version} needs launcher.py version "
            f"{wanted.min_launcher}, and this server runs "
            f"{launcher_version}. Upload the new launcher.py by hand, "
            "restart, then install again."
        )
        raise UpdateError(message)
    async with _one_at_a_time():
        trial = read_state(home).trial
        if trial is not None:
            message = (
                f"Version {trial.version} is still waiting for its trial. "
                "Wait for it to be confirmed or rolled back."
            )
            raise UpdateError(message)
        staging = home / "updater" / "staging" / secrets.token_hex(8)
        try:
            archive = staging / wanted.asset
            await _download(token, release, archive)
            await asyncio.to_thread(
                extract.unpack, archive, staging / "code", wanted.version
            )
            await _stage(home, staging / "code", wanted.version)
        except OSError as error:
            message = (
                f"A file operation failed ({error}). Check the server's free "
                "disk space and try again."
            )
            raise UpdateError(message) from error
        finally:
            await asyncio.to_thread(shutil.rmtree, staging, ignore_errors=True)


async def rollback(home: Path) -> None:
    """
    Make the previous version current again.

    The bot must restart afterwards.

    Parameters
    ----------
    home : Path
        The server folder.

    Raises
    ------
    UpdateError
        If nothing was changed.
    """
    async with _one_at_a_time():
        before = read_state(home)
        try:
            await _run_launcher(home, "rollback")
        except UpdateError:
            # If the state changed, the rollback was saved and counts.
            if read_state(home) == before:
                raise
