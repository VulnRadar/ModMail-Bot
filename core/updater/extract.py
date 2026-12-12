"""
Unpack a release archive, refusing anything unusual.

Call this only once the archive's signature, hash and size have passed.
"""

import stat
import tomllib
import zipfile
import zlib
from pathlib import Path
from typing import IO, cast

from core.updater import UpdateError

MAX_ENTRIES = 5000
MAX_TOTAL = 200_000_000
MAX_FILE = 50_000_000
MAX_RATIO = 100
_CHUNK = 64 * 1024

type _Entries = list[tuple[zipfile.ZipInfo, list[str]]]


def _refused(problem: str) -> UpdateError:
    message = f"The release archive was refused: {problem}."
    message += (
        " Build and upload the release files again with tools/release.py."
    )
    return UpdateError(message)


def _check_entry(entry: zipfile.ZipInfo, root: str) -> list[str]:
    """Check one entry and return the parts of its name."""
    # The name as stored. ``filename`` has already been tidied up.
    name = entry.orig_filename
    folder = name.endswith("/")
    parts = name.removesuffix("/").split("/")
    problem = None
    if any(mark in name for mark in ("\\", ":", "\0")) or any(
        part in {"", ".", ".."} for part in parts
    ):
        problem = "unsafe path"
    elif parts[0] != root or (len(parts) == 1 and not folder):
        problem = f"outside {root}/"
    elif stat.S_IFMT(entry.external_attr >> 16) not in {
        0,
        stat.S_IFDIR if folder else stat.S_IFREG,
    }:
        problem = "not a regular file or folder"
    elif entry.flag_bits & 0x1:
        problem = "encrypted"
    elif entry.compress_type not in {
        zipfile.ZIP_STORED,
        zipfile.ZIP_DEFLATED,
    }:
        problem = "unknown compression"
    elif entry.file_size > MAX_FILE:
        problem = "file too large"
    elif entry.file_size > entry.compress_size * MAX_RATIO:
        problem = "compression ratio too high"
    if problem:
        problem = f"{problem} ({name!r})"
        raise _refused(problem)
    return parts


def _check_entries(entries: list[zipfile.ZipInfo], root: str) -> _Entries:
    if len(entries) > MAX_ENTRIES:
        problem = f"more than {MAX_ENTRIES} entries"
        raise _refused(problem)
    checked: _Entries = []
    seen: set[str] = set()
    total = 0
    for entry in entries:
        parts = _check_entry(entry, root)
        # Case is ignored, as some file systems do.
        key = "/".join(parts).casefold()
        if key in seen:
            problem = f"a name appears twice ({entry.orig_filename!r})"
            raise _refused(problem)
        seen.add(key)
        total += entry.file_size
        if total > MAX_TOTAL:
            problem = f"more than {MAX_TOTAL} bytes in total"
            raise _refused(problem)
        checked.append((entry, parts))
    return checked


def copy_limited(reader: IO[bytes], writer: IO[bytes], total: int) -> int:
    """
    Copy one file, counting the bytes that really come out.

    Parameters
    ----------
    reader : IO of bytes
        The entry being unpacked.
    writer : IO of bytes
        The file being written.
    total : int
        The bytes written for earlier files.

    Returns
    -------
    int
        The bytes written so far, including this file.

    Raises
    ------
    UpdateError
        If this file or all files together grow past their limit.
    """
    size = 0
    while chunk := reader.read(_CHUNK):
        size += len(chunk)
        if size > MAX_FILE:
            problem = "file too large"
            raise _refused(problem)
        if total + size > MAX_TOTAL:
            problem = f"more than {MAX_TOTAL} bytes in total"
            raise _refused(problem)
        writer.write(chunk)
    return total + size


def _write(
    archive: zipfile.ZipFile, entries: _Entries, destination: Path
) -> None:
    base = destination.resolve()
    total = 0
    for entry, parts in entries:
        target = base.joinpath(*parts[1:]).resolve()
        if not target.is_relative_to(base):
            problem = f"unsafe path ({entry.orig_filename!r})"
            raise _refused(problem)
        if entry.orig_filename.endswith("/"):
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(entry) as reader, target.open("xb") as writer:
            total = copy_limited(reader, writer, total)
        target.chmod(0o644)
    for folder in (base, *(p for p in base.rglob("*") if p.is_dir())):
        folder.chmod(0o755)


def _check_code(folder: Path, version: str) -> None:
    for name in ("pyproject.toml", "main.py", "requirements.txt"):
        if not (folder / name).is_file():
            problem = f"{name} is missing"
            raise _refused(problem)
    try:
        project = tomllib.loads(
            (folder / "pyproject.toml").read_text(encoding="utf-8")
        )
        stated = cast("dict[str, object]", project["project"])["version"]
    except (ValueError, KeyError, TypeError):
        problem = "pyproject.toml states no version"
        raise _refused(problem) from None
    if stated != version:
        problem = f"pyproject.toml states {stated!r}, not {version}"
        raise _refused(problem)
    for path in sorted(folder.rglob("*.py")):
        name = path.relative_to(folder).as_posix()
        try:
            # Compiled to find broken code. Nothing is imported or run.
            compile(path.read_bytes(), name, "exec", dont_inherit=True)
        except (SyntaxError, ValueError):
            problem = f"{name} does not compile"
            raise _refused(problem) from None


def unpack(archive: Path, destination: Path, version: str) -> None:
    """
    Unpack ``modmail-<version>/`` from the archive and check the code.

    Parameters
    ----------
    archive : Path
        The downloaded zip file.
    destination : Path
        A folder that does not exist yet.
    version : str
        The version the signed manifest names.

    Raises
    ------
    UpdateError
        If anything is wrong. The destination may then be incomplete.
    """
    try:
        destination.mkdir(parents=True)
        with zipfile.ZipFile(archive) as source:
            entries = _check_entries(source.infolist(), f"modmail-{version}")
            _write(source, entries, destination)
        _check_code(destination, version)
    except (
        zipfile.BadZipFile,
        zlib.error,
        OSError,
        EOFError,
        RuntimeError,
        ValueError,
    ) as error:
        message = (
            f"The release archive could not be unpacked ({error}). Build and "
            "upload the release files again with tools/release.py."
        )
        raise UpdateError(message) from error
