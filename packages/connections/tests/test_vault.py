"""The vault seals with the newest key and opens with any configured one, and says which (specs/038 research.md R6)."""
import pytest
from cryptography.fernet import Fernet

from connected_apps.vault import (
    Vault,
    VaultCannotOpenError,
    VaultHasNoKeysError,
    key_id,
)

OLD = Fernet.generate_key().decode()
NEW = Fernet.generate_key().decode()
SECRET = "a-refresh-token-" + "x" * 40


def test_a_sealed_secret_opens_to_what_was_sealed():
    vault = Vault([OLD])

    sealed, sealed_by = vault.seal(SECRET)

    assert SECRET.encode() not in sealed
    assert vault.open(sealed) == (SECRET, sealed_by)
    assert sealed_by == key_id(OLD)


def test_after_a_rotation_the_newest_key_seals_and_the_older_one_still_opens_its_rows():
    sealed_before, by_old = Vault([OLD]).seal(SECRET)
    rotated = Vault([NEW, OLD])

    assert rotated.open(sealed_before) == (SECRET, by_old), "a row sealed before the rotation must still open, and say which key opened it"
    sealed_after, by_new = rotated.seal(SECRET)
    assert by_new == key_id(NEW) != by_old
    assert rotated.newest_key_id == key_id(NEW)
    assert Vault([NEW]).open(sealed_after) == (SECRET, by_new)


def test_a_row_no_configured_key_opens_is_refused_without_repeating_anything():
    sealed, _ = Vault([OLD]).seal(SECRET)

    with pytest.raises(VaultCannotOpenError) as refused:
        Vault([NEW]).open(sealed)

    assert SECRET not in str(refused.value) and OLD not in str(refused.value) and NEW not in str(refused.value)


def test_altered_bytes_are_refused():
    vault = Vault([OLD])
    sealed, _ = vault.seal(SECRET)

    with pytest.raises(VaultCannotOpenError):
        vault.open(sealed[:-2] + b"AA")


def test_no_keys_means_nothing_can_be_sealed():
    with pytest.raises(VaultHasNoKeysError):
        Vault([]).seal(SECRET)
    assert Vault([]).newest_key_id is None


def test_a_key_id_names_the_key_without_giving_it_away():
    identifier = key_id(OLD)

    assert len(identifier) == 12 and identifier not in OLD
    assert key_id(OLD) == identifier != key_id(NEW)
