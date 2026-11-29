"""A release archive is unpacked only when every entry is harmless."""

import io
import os
import stat
import warnings
import zipfile
from pathlib import Path

import pytest

from core.updater import UpdateError, extract
from tests.updater_helpers import build_zip, source_files

ROOT = "modmail-1.1.0/"


def _unpack(archive: Path, folder: Path) -> Path:
    target = folder / "code"
    extract.unpack(archive, target, "1.1.0")
    return target


def _refused(
    tmp_path: Path,
    *entries: tuple[str | zipfile.ZipInfo, bytes],
    match: str,
) -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        archive = build_zip(tmp_path / "a.zip", extra=entries)

    with pytest.raises(UpdateError, match=match):
        _unpack(archive, tmp_path)

    assert not (tmp_path / "escaped").exists()


def _patched(tmp_path: Path, old: bytes, new: bytes) -> Path:
    """Change a name in a finished archive, keeping its length."""
    assert len(old) == len(new)
    archive = build_zip(
        tmp_path / "a.zip", extra=[(ROOT + old.decode(), b"x")]
    )
    data = archive.read_bytes()
    assert data.count(old) == 2
    archive.write_bytes(data.replace(old, new))
    return archive


def _typed(name: str, mode: int) -> zipfile.ZipInfo:
    entry = zipfile.ZipInfo(name)
    entry.create_system = 3
    entry.external_attr = mode << 16
    return entry


def test_a_good_archive_is_unpacked(tmp_path: Path) -> None:
    folder = zipfile.ZipInfo(ROOT + "docs/")
    archive = build_zip(
        tmp_path / "a.zip",
        extra=[
            (zipfile.ZipInfo(ROOT), b""),
            (folder, b""),
            (ROOT + "docs/a.md", b"text"),
            (_typed(ROOT + "run.sh", stat.S_IFREG | 0o4777), b"echo"),
        ],
    )

    target = _unpack(archive, tmp_path)

    assert (target / "docs" / "a.md").read_bytes() == b"text"
    assert (target / "main.py").read_text() == "print('hello')\n"
    assert (target / "core" / "__init__.py").is_file()
    assert not list(target.rglob("*.pyc"))


@pytest.mark.skipif(os.name == "nt", reason="Windows has no POSIX modes")
def test_modes_do_not_come_from_the_archive(tmp_path: Path) -> None:
    archive = build_zip(
        tmp_path / "a.zip",
        extra=[
            (_typed(ROOT + "a/run.sh", stat.S_IFREG | 0o4777), b"echo"),
            (_typed(ROOT + "locked", stat.S_IFREG), b"x"),
        ],
    )
    old = os.umask(0o077)
    try:
        target = _unpack(archive, tmp_path)
    finally:
        os.umask(old)

    for path in [target, *target.rglob("*")]:
        expected = 0o755 if path.is_dir() else 0o644
        assert stat.S_IMODE(path.stat().st_mode) == expected, path


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("/etc/escaped", "path"),
        ("C:/escaped", "path"),
        (ROOT + "C:escaped", "path"),
        (ROOT + "a//escaped", "path"),
        (ROOT + "../escaped", "path"),
        (ROOT + "a/../../escaped", "path"),
        (ROOT + "./escaped", "path"),
        ("escaped", "outside"),
        ("modmail-1.2.0/escaped", "outside"),
        ("MODMAIL-1.1.0/escaped", "outside"),
        ("modmail-1.1.0", "outside"),
    ],
)
def test_an_unsafe_name_is_refused(
    tmp_path: Path, name: str, reason: str
) -> None:
    _refused(tmp_path, (name, b"x"), match=reason)


def test_a_backslash_is_refused(tmp_path: Path) -> None:
    archive = _patched(tmp_path, b"a_b.txt", b"a\\b.txt")

    with pytest.raises(UpdateError, match="path"):
        _unpack(archive, tmp_path)


def test_a_null_byte_in_a_name_is_refused(tmp_path: Path) -> None:
    archive = _patched(tmp_path, b"a_b.txt", b"a\0b.txt")

    with pytest.raises(UpdateError, match="path"):
        _unpack(archive, tmp_path)


def test_a_symlink_is_refused(tmp_path: Path) -> None:
    link = _typed(ROOT + "link", stat.S_IFLNK | 0o777)

    _refused(tmp_path, (link, b"/etc/passwd"), match="regular")


@pytest.mark.parametrize(
    "kind", [stat.S_IFIFO, stat.S_IFCHR, stat.S_IFBLK, stat.S_IFSOCK]
)
def test_a_special_file_is_refused(tmp_path: Path, kind: int) -> None:
    _refused(
        tmp_path, (_typed(ROOT + "odd", kind | 0o644), b""), match="regular"
    )


def test_a_folder_marked_as_a_link_is_refused(tmp_path: Path) -> None:
    link = _typed(ROOT + "folder/", stat.S_IFLNK | 0o777)

    _refused(tmp_path, (link, b""), match="regular")


def test_an_encrypted_entry_is_refused(tmp_path: Path) -> None:
    archive = build_zip(tmp_path / "a.zip")
    data = bytearray(archive.read_bytes())
    central = data.index(b"PK\x01\x02")
    data[central + 8] |= 1
    archive.write_bytes(data)

    with pytest.raises(UpdateError, match="encrypted"):
        _unpack(archive, tmp_path)


@pytest.mark.parametrize(
    "names",
    [
        ("twice", "twice"),
        ("Twice", "twice"),
        ("main.py", "MAIN.py"),
        ("thing", "thing/"),
    ],
)
def test_a_repeated_name_is_refused(
    tmp_path: Path, names: tuple[str, str]
) -> None:
    _refused(tmp_path, *[(ROOT + name, b"") for name in names], match="twice")


def test_a_file_used_as_a_folder_is_refused(tmp_path: Path) -> None:
    _refused(
        tmp_path,
        (ROOT + "thing", b""),
        (ROOT + "thing/inside", b""),
        match="could not",
    )


def test_too_many_entries_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert extract.MAX_ENTRIES == 5000
    monkeypatch.setattr(extract, "MAX_ENTRIES", 4)

    _refused(tmp_path, (ROOT + "one-more", b""), match="entries")


def test_too_much_in_total_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert extract.MAX_TOTAL == 200_000_000
    monkeypatch.setattr(extract, "MAX_TOTAL", 200)

    _refused(tmp_path, (ROOT + "big", os.urandom(201)), match="total")


def test_a_file_too_large_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert extract.MAX_FILE == 50_000_000
    monkeypatch.setattr(extract, "MAX_FILE", 200)

    _refused(tmp_path, (ROOT + "big", os.urandom(201)), match="too large")


def test_a_high_compression_ratio_is_refused(tmp_path: Path) -> None:
    assert extract.MAX_RATIO == 100

    _refused(tmp_path, (ROOT + "zeros", bytes(1_000_000)), match="ratio")


@pytest.mark.parametrize(
    ("file_limit", "total_limit", "reason"),
    [(10, 1000, "too large"), (1000, 10, "total")],
)
def test_bytes_are_counted_while_writing(
    monkeypatch: pytest.MonkeyPatch,
    file_limit: int,
    total_limit: int,
    reason: str,
) -> None:
    monkeypatch.setattr(extract, "MAX_FILE", file_limit)
    monkeypatch.setattr(extract, "MAX_TOTAL", total_limit)
    sink = io.BytesIO()

    with pytest.raises(UpdateError, match=reason):
        extract.copy_limited(io.BytesIO(bytes(100)), sink, 0)

    assert len(sink.getvalue()) <= 10


def test_a_damaged_archive_is_refused(tmp_path: Path) -> None:
    archive = tmp_path / "a.zip"
    archive.write_bytes(b"this is not a zip file")

    with pytest.raises(UpdateError, match="could not"):
        _unpack(archive, tmp_path)


def test_damaged_contents_are_refused(tmp_path: Path) -> None:
    archive = tmp_path / "a.zip"
    with zipfile.ZipFile(archive, "w") as writer:
        writer.writestr(ROOT + "data", b"original")
    archive.write_bytes(archive.read_bytes().replace(b"original", b"tampered"))

    with pytest.raises(UpdateError, match="could not"):
        _unpack(archive, tmp_path)


def test_an_existing_destination_is_not_written_into(tmp_path: Path) -> None:
    archive = build_zip(tmp_path / "a.zip")
    (tmp_path / "code").mkdir()
    (tmp_path / "code" / "main.py").write_text("mine")

    with pytest.raises(UpdateError):
        _unpack(archive, tmp_path)

    assert (tmp_path / "code" / "main.py").read_text() == "mine"


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        (
            {"pyproject.toml": '[project]\nversion = "1.2.0"\n'},
            "pyproject",
        ),
        ({"pyproject.toml": "not toml ["}, "pyproject"),
        ({"pyproject.toml": "[tool]\n"}, "pyproject"),
        ({"pyproject.toml": None}, "pyproject"),
        ({"main.py": None}, "main.py"),
        ({"requirements.txt": None}, "requirements.txt"),
        ({"core/broken.py": "def ("}, "broken.py"),
        ({"core/nul.py": "a = 1\0"}, "nul.py"),
    ],
)
def test_the_unpacked_code_is_checked(
    tmp_path: Path, changes: dict[str, str | None], reason: str
) -> None:
    merged = {**source_files(), **changes}
    files = {name: text for name, text in merged.items() if text is not None}
    archive = build_zip(tmp_path / "a.zip", files=files)

    with pytest.raises(UpdateError, match=reason):
        _unpack(archive, tmp_path)


def test_code_is_compiled_but_never_run(tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    files = source_files()
    files["main.py"] = f"open({str(marker)!r}, 'w').close()\n"
    archive = build_zip(tmp_path / "a.zip", files=files)

    _unpack(archive, tmp_path)

    assert not marker.exists()
