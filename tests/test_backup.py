from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from anylover import backup as backup_mod
from anylover.backup import (
    MAGIC,
    BackupError,
    create_encrypted_backup,
    restore_encrypted_backup,
)
from anylover.config import Settings
from anylover.service import AnyLoverService


def _write_bundle(path: Path, header: dict[str, object], ciphertext: bytes = b"x" * 32) -> Path:
    header_bytes = json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8")
    path.write_bytes(MAGIC + header_bytes + b"\n" + ciphertext)
    return path


def _valid_header(**overrides: object) -> dict[str, object]:
    header: dict[str, object] = {
        "created_at": "2026-12-27T00:00:00Z",
        "cipher": "AES-256-GCM",
        "kdf": "scrypt",
        "n": 32768,
        "r": 8,
        "p": 1,
        "salt": base64.b64encode(b"s" * 16).decode("ascii"),
        "nonce": base64.b64encode(b"n" * 12).decode("ascii"),
        "schema": 1,
    }
    header.update(overrides)
    return header


class BackupTest(unittest.TestCase):
    def test_encrypted_backup_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            root = Path(tempdir)
            source_settings = Settings(data_dir=root / "source", db_path=root / "source.sqlite3")
            source = AnyLoverService(source_settings)
            source.ensure_default_companion()
            source.remember(
                content="周日喜欢去散步",
                kind="preference",
                consent_basis="explicit",
                source_surface="test",
            )

            bundle = create_encrypted_backup(
                source_settings.db_path,
                root / "backup.albackup",
                passphrase="correct horse battery staple",
            )
            self.assertNotIn("周日喜欢去散步".encode(), bundle.read_bytes())

            restored_path = restore_encrypted_backup(
                bundle,
                root / "restored.sqlite3",
                passphrase="correct horse battery staple",
            )
            restored = AnyLoverService(
                Settings(data_dir=root / "restored", db_path=restored_path)
            )
            self.assertEqual(restored.list_memories()[0].content, "周日喜欢去散步")

            with self.assertRaises(BackupError):
                restore_encrypted_backup(
                    bundle,
                    root / "wrong.sqlite3",
                    passphrase="this passphrase is wrong",
                )

    def test_rejects_invalid_kdf_parameters(self) -> None:
        cases = [
            ("n_too_small", {"n": 8192}),
            ("n_too_large", {"n": 2**21}),
            ("n_not_power_of_two", {"n": 20000}),
            ("n_bool", {"n": True}),
            ("n_string", {"n": "32768"}),
            ("r_zero", {"r": 0}),
            ("r_too_large", {"r": 33}),
            ("r_float", {"r": 8.0}),
            ("p_zero", {"p": 0}),
            ("p_too_large", {"p": 17}),
            ("p_bool", {"p": False}),
            ("mem_cap_exceeded", {"n": 2**18, "r": 16, "p": 1}),
            ("mem_cap_max_n_r", {"n": 2**20, "r": 32, "p": 1}),
            ("wrong_kdf", {"kdf": "pbkdf2"}),
            ("wrong_cipher", {"cipher": "AES-128-GCM"}),
            ("wrong_schema", {"schema": 2}),
            ("schema_bool", {"schema": True}),
        ]
        with tempfile.TemporaryDirectory() as tempdir:
            root = Path(tempdir)
            for name, overrides in cases:
                with self.subTest(name=name):
                    bundle = _write_bundle(root / f"{name}.albackup", _valid_header(**overrides))
                    with self.assertRaises(ValueError):
                        restore_encrypted_backup(
                            bundle,
                            root / f"{name}.sqlite3",
                            passphrase="correct horse battery staple",
                        )

    def test_rejects_invalid_salt_nonce_and_short_ciphertext(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            root = Path(tempdir)
            short_salt = _write_bundle(
                root / "short_salt.albackup",
                _valid_header(salt=base64.b64encode(b"s" * 8).decode("ascii")),
            )
            with self.assertRaises(ValueError):
                restore_encrypted_backup(
                    short_salt,
                    root / "out1.sqlite3",
                    passphrase="correct horse battery staple",
                )

            long_nonce = _write_bundle(
                root / "long_nonce.albackup",
                _valid_header(nonce=base64.b64encode(b"n" * 16).decode("ascii")),
            )
            with self.assertRaises(ValueError):
                restore_encrypted_backup(
                    long_nonce,
                    root / "out2.sqlite3",
                    passphrase="correct horse battery staple",
                )

            short_ct = _write_bundle(
                root / "short_ct.albackup",
                _valid_header(),
                ciphertext=b"tiny",
            )
            with self.assertRaises(ValueError):
                restore_encrypted_backup(
                    short_ct,
                    root / "out3.sqlite3",
                    passphrase="correct horse battery staple",
                )

    def test_rejects_oversized_ciphertext_and_header(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            root = Path(tempdir)
            bundle = _write_bundle(
                root / "oversized_ct.albackup",
                _valid_header(),
                ciphertext=b"x" * 128,
            )
            with patch.object(backup_mod, "MAX_CIPHERTEXT_BYTES", 64):
                with patch.object(backup_mod, "MAX_BUNDLE_BYTES", 1024 * 1024):
                    with self.assertRaises(ValueError):
                        restore_encrypted_backup(
                            bundle,
                            root / "out1.sqlite3",
                            passphrase="correct horse battery staple",
                        )

            big_header_bundle = _write_bundle(
                root / "oversized_hdr.albackup",
                _valid_header(pad="a" * 2048),
                ciphertext=b"x" * 32,
            )
            with patch.object(backup_mod, "MAX_HEADER_BYTES", 256):
                with patch.object(backup_mod, "MAX_BUNDLE_BYTES", 1024 * 1024):
                    with self.assertRaises(ValueError):
                        restore_encrypted_backup(
                            big_header_bundle,
                            root / "out2.sqlite3",
                            passphrase="correct horse battery staple",
                        )

            with patch.object(backup_mod, "MAX_BUNDLE_BYTES", 32):
                with self.assertRaises(ValueError):
                    restore_encrypted_backup(
                        bundle,
                        root / "out3.sqlite3",
                        passphrase="correct horse battery staple",
                    )

    def test_direct_derive_key_enforces_bounds(self) -> None:
        with self.assertRaises(ValueError):
            backup_mod._derive_key(
                "correct horse battery staple",
                b"s" * 16,
                _valid_header(n=2**21),
            )
        with self.assertRaises(ValueError):
            backup_mod._derive_key(
                "correct horse battery staple",
                b"short",
                _valid_header(),
            )


if __name__ == "__main__":
    unittest.main()
