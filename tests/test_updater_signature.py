"""Only a release signed by a trusted key is accepted."""

import base64
from pathlib import Path

import pytest

from core.updater import UpdateError, signature
from tests.updater_helpers import make_key, sign, unused_public_line

FIXTURE = Path(__file__).parent / "fixtures" / "signing"
MESSAGE = (FIXTURE / "release.json").read_bytes()
SIGNATURE = (FIXTURE / "release.json.sig").read_bytes()
SIGNER = (FIXTURE / "release.pub").read_text(encoding="utf-8").strip()


def _armored(blob: bytes) -> bytes:
    body = base64.b64encode(blob)
    return (
        b"-----BEGIN SSH SIGNATURE-----\n"
        + body
        + b"\n-----END SSH SIGNATURE-----\n"
    )


def _blob(armored: bytes) -> bytes:
    return base64.b64decode(b"".join(armored.split(b"\n")[1:-2]))


def test_the_committed_signature_verifies() -> None:
    signature.verify(MESSAGE, SIGNATURE, [SIGNER])


def test_windows_line_ends_in_the_signature_file_are_accepted() -> None:
    signature.verify(MESSAGE, SIGNATURE.replace(b"\n", b"\r\n"), [SIGNER])


def test_a_second_listed_key_verifies() -> None:
    signature.verify(MESSAGE, SIGNATURE, [unused_public_line(), SIGNER])


def test_a_changed_message_fails() -> None:
    with pytest.raises(UpdateError, match="does not match"):
        signature.verify(MESSAGE + b" ", SIGNATURE, [SIGNER])


def test_another_key_fails() -> None:
    with pytest.raises(UpdateError, match="not in UPDATE_SIGNERS"):
        signature.verify(MESSAGE, SIGNATURE, [unused_public_line()])


def test_an_empty_signer_list_fails_and_says_what_to_add() -> None:
    with pytest.raises(UpdateError) as caught:
        signature.verify(MESSAGE, SIGNATURE, [])

    message = str(caught.value)
    assert "No trusted key configured" in message
    assert "UPDATE_SIGNERS" in message
    assert "ssh-ed25519" in message


@pytest.mark.parametrize(
    "entry",
    [
        "",
        "ssh-ed25519",
        "ssh-ed25519 !!!!",
        "ssh-rsa AAAAB3NzaC1yc2E",
        "-----BEGIN OPENSSH PRIVATE KEY-----\nsecretsecret\n",
        "ssh-ed25519 " + base64.b64encode(b"short").decode(),
    ],
)
def test_a_signer_that_is_no_public_key_is_refused(entry: str) -> None:
    with pytest.raises(UpdateError, match="UPDATE_SIGNERS entry 2") as caught:
        signature.verify(MESSAGE, SIGNATURE, [SIGNER, entry])

    assert "secretsecret" not in str(caught.value)


@pytest.mark.parametrize(
    "broken",
    [
        b"",
        b"not a signature",
        b"\xff\xfe",
        _armored(b""),
        _armored(b"SSHSIG"),
        _armored(b"NOTSIG" + _blob(SIGNATURE)[6:]),
        _armored(_blob(SIGNATURE)[:-10]),
        _armored(_blob(SIGNATURE) + b"x"),
        _armored(_blob(SIGNATURE)[:6] + b"\0\0\0\2" + _blob(SIGNATURE)[10:]),
        SIGNATURE.replace(b"U1NI", b"!!!!"),
        SIGNATURE.replace(b"-----END SSH SIGNATURE-----", b""),
    ],
)
def test_broken_signature_text_fails(broken: bytes) -> None:
    with pytest.raises(UpdateError):
        signature.verify(MESSAGE, broken, [SIGNER])


def test_a_fresh_ssh_keygen_signature_verifies(tmp_path: Path) -> None:
    key, public = make_key(tmp_path)

    signature.verify(b"message\n", sign(key, b"message\n"), [public])


def test_the_wrong_namespace_fails(tmp_path: Path) -> None:
    key, public = make_key(tmp_path)

    with pytest.raises(UpdateError, match="namespace"):
        signature.verify(b"m", sign(key, b"m", namespace="file"), [public])


def test_the_wrong_hash_algorithm_fails(tmp_path: Path) -> None:
    key, public = make_key(tmp_path)
    signed = sign(key, b"m", options=["-O", "hashalg=sha256"])

    with pytest.raises(UpdateError, match="sha512"):
        signature.verify(b"m", signed, [public])


def test_a_signature_by_a_different_real_key_fails(tmp_path: Path) -> None:
    key, _ = make_key(tmp_path, "first")
    _, trusted = make_key(tmp_path, "second")

    with pytest.raises(UpdateError, match="not in UPDATE_SIGNERS"):
        signature.verify(b"m", sign(key, b"m"), [trusted])
