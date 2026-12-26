"""Seals and opens a stored credential (specs/038 research.md R6).

Fernet: AES-128-CBC with an HMAC, a timestamp and a version byte, from `cryptography`. The keys are `CONNECTED_APPS_KEYS`, newest first.
The newest seals; any of them opens what it sealed. That is what `MultiFernet` does, but it does not say WHICH key opened a token, and the
row's `secret_key_id` exists so an operator can see what still waits for a reseal after a rotation. So this tries the keys in the same order
itself and reports the one that worked.

A key's id is the first 12 hex digits of its SHA-256: enough to tell keys apart in a column, and nothing that helps recover the key.
The plaintext never leaves this module except as the return value of `open`, and no exception here carries it or the sealed bytes.
"""
import hashlib
from collections.abc import Sequence

from cryptography.fernet import Fernet, InvalidToken

from connected_apps.settings import ConnectedAppsSettings


class VaultError(Exception):
    pass


class VaultHasNoKeysError(VaultError):
    def __init__(self) -> None:
        super().__init__("CONNECTED_APPS_KEYS is empty: nothing can be sealed, so no app can be connected")


class VaultCannotOpenError(VaultError):
    """No configured key opens this credential: the key that sealed it was removed, or the bytes were changed. The connection needs a
    reconnect; the error says so and carries neither the bytes nor any key."""

    def __init__(self) -> None:
        super().__init__("no configured key opens this credential (the key that sealed it was removed, or it was altered): reconnect the account")


def key_id(key: str) -> str:
    return hashlib.sha256(key.encode("ascii")).hexdigest()[:12]


class Vault:
    def __init__(self, keys: Sequence[str]) -> None:
        # Fernet() raises ValueError on a malformed key; the settings validator already refused one, so this is a programming error.
        self._keys = [(key_id(key), Fernet(key)) for key in keys]

    @classmethod
    def from_settings(cls, settings: ConnectedAppsSettings) -> "Vault":
        return cls(settings.keys)

    @property
    def newest_key_id(self) -> str | None:
        return self._keys[0][0] if self._keys else None

    def seal(self, plaintext: str) -> tuple[bytes, str]:
        """(sealed bytes, the id of the key that sealed them), always with the newest key."""
        if not self._keys:
            raise VaultHasNoKeysError
        identifier, fernet = self._keys[0]
        return fernet.encrypt(plaintext.encode("utf-8")), identifier

    def open(self, sealed: bytes) -> tuple[str, str]:
        """(plaintext, the id of the key that opened it). Raises VaultCannotOpenError when none does."""
        for identifier, fernet in self._keys:
            try:
                return fernet.decrypt(sealed).decode("utf-8"), identifier
            except InvalidToken:
                continue
        raise VaultCannotOpenError
