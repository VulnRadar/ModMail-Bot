"""Check the OpenSSH signature of a release manifest."""

import base64
import hashlib
from collections.abc import Sequence

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from core.updater import UpdateError

NAMESPACE = "modmail-release"
HASH_ALGORITHM = "sha512"
_KEY_TYPE = b"ssh-ed25519"
_MAGIC = b"SSHSIG"
_VERSION = (1).to_bytes(4)
_BEGIN = b"-----BEGIN SSH SIGNATURE-----"
_END = b"-----END SSH SIGNATURE-----"
_AGAIN = "Build and upload the release files again with tools/release.py."


def _strings(data: bytes, count: int) -> list[bytes]:
    """Split data into exactly ``count`` strings, each after its length."""
    found: list[bytes] = []
    for _ in range(count):
        end = 4 + int.from_bytes(data[:4])
        if len(data) < end:
            message = "the data ends too early"
            raise ValueError(message)
        found.append(data[4:end])
        data = data[end:]
    if data:
        message = "the data is longer than it should be"
        raise ValueError(message)
    return found


def _ed25519(blob: bytes, length: int) -> bytes:
    """Unwrap an SSH Ed25519 key or signature of the given length."""
    kind, value = _strings(blob, 2)
    if kind != _KEY_TYPE or len(value) != length:
        message = "not an Ed25519 value"
        raise ValueError(message)
    return value


def _public_key(line: str) -> bytes | None:
    parts = line.split()
    if parts[:1] != [_KEY_TYPE.decode()] or not parts[1:]:
        return None
    try:
        blob = base64.b64decode(parts[1], validate=True)
        _ed25519(blob, 32)
    except ValueError:
        return None
    return blob


def trusted_keys(signers: Sequence[str]) -> list[bytes]:
    """
    Read the public keys releases may be signed with.

    Parameters
    ----------
    signers : sequence of str
        Public key lines as found in a ``.pub`` file.

    Returns
    -------
    list of bytes
        Each key in SSH wire form.

    Raises
    ------
    UpdateError
        If the list is empty or an entry is not an Ed25519 public key.
    """
    if not signers:
        message = (
            "No trusted key configured, so updating is off. Add the public "
            'line of your release signing key ("ssh-ed25519 AAAA...", from '
            "the .pub file) to UPDATE_SIGNERS in core/config.py, then "
            "restart."
        )
        raise UpdateError(message)
    keys: list[bytes] = []
    for number, line in enumerate(signers, start=1):
        key = _public_key(line)
        if key is None:
            # The entry is not repeated: it might be a private key.
            message = (
                f"UPDATE_SIGNERS entry {number} in core/config.py is not an "
                "ssh-ed25519 public key. Use the single line of the .pub "
                "file, then restart."
            )
            raise UpdateError(message)
        keys.append(key)
    return keys


def _parse(armored: bytes) -> list[bytes]:
    """Return the five fields of an armored SSHSIG signature."""
    lines = [line.strip() for line in armored.strip().splitlines()]
    if lines[:1] != [_BEGIN] or lines[-1:] != [_END]:
        message = "the armor is missing"
        raise ValueError(message)
    blob = base64.b64decode(b"".join(lines[1:-1]), validate=True)
    header = _MAGIC + _VERSION
    if not blob.startswith(header):
        message = "not a version 1 SSH signature"
        raise ValueError(message)
    return _strings(blob[len(header) :], 5)


def verify(message: bytes, signature: bytes, signers: Sequence[str]) -> None:
    """
    Check that a trusted key signed exactly this message.

    Parameters
    ----------
    message : bytes
        The signed file.
    signature : bytes
        The output of ``ssh-keygen -Y sign``.
    signers : sequence of str
        The trusted public key lines.

    Raises
    ------
    UpdateError
        If the signature is not acceptable for any reason.
    """
    keys = trusted_keys(signers)
    try:
        public, namespace, reserved, algorithm, sealed = _parse(signature)
        signed_by = _ed25519(public, 32)
        value = _ed25519(sealed, 64)
    except ValueError:
        text = f"release.json.sig is not a readable SSH signature. {_AGAIN}"
        raise UpdateError(text) from None
    if public not in keys:
        text = (
            "The release was signed by a key that is not in UPDATE_SIGNERS. "
            "Sign it with a trusted key, or add the new public key to "
            "core/config.py and restart."
        )
        raise UpdateError(text)
    if namespace != NAMESPACE.encode():
        text = f"The signature namespace is not {NAMESPACE}. {_AGAIN}"
        raise UpdateError(text)
    if algorithm != HASH_ALGORITHM.encode():
        text = f"The signature does not use {HASH_ALGORITHM}. {_AGAIN}"
        raise UpdateError(text)
    fields = (
        namespace,
        reserved,
        algorithm,
        hashlib.sha512(message).digest(),
    )
    signed = _MAGIC + b"".join(
        len(field).to_bytes(4) + field for field in fields
    )
    try:
        Ed25519PublicKey.from_public_bytes(signed_by).verify(value, signed)
    except InvalidSignature:
        text = f"The signature does not match release.json. {_AGAIN}"
        raise UpdateError(text) from None
