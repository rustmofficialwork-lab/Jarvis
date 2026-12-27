"""Secure credential storage abstraction for JARVIS.

Priority order when storing/reading secrets:
1. OS Keyring (macOS Keychain, Windows Credential Locker, Linux Secret Service) if `keyring` is installed.
2. Local encrypted vault (`data/.vault.json`) using `cryptography.fernet` when installed.
3. Fallback `.env` file with strict POSIX permissions (0o600).

Secrets are never printed or returned unmasked in diagnostics.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Dict, Optional

from config import save_env_key

SERVICE_NAME = "JARVIS-Desktop-Assistant"


def mask_secret(value: str, visible_tail: int = 4) -> str:
    """Return a masked display representation of a secret without leaking it."""
    clean = (value or "").strip()
    if not clean:
        return ""
    if len(clean) <= visible_tail + 2:
        return "•" * len(clean)
    return "•" * min(12, len(clean) - visible_tail) + clean[-visible_tail:]


def _derive_machine_key(salt: bytes) -> bytes:
    """Derive a deterministic per-machine vault key using PBKDF2-HMAC-SHA256."""
    import getpass
    import platform

    material = f"{platform.node()}:{getpass.getuser()}:{SERVICE_NAME}".encode("utf-8", errors="ignore")
    dk = hashlib.pbkdf2_hmac("sha256", material, salt, 200_000, dklen=32)
    return base64.urlsafe_b64encode(dk)


def _restrict_file_permissions(path: Path) -> None:
    """Best-effort owner-only permissions (0o600) on POSIX filesystems."""
    if os.name == "nt":
        return
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


class SecureCredentialStore:
    """Unified secret manager supporting OS keyring, encrypted vault, and .env fallback."""

    def __init__(self, base_dir: Path, prefer_keyring: bool = True):
        self.base_dir = Path(base_dir).resolve()
        self.env_path = self.base_dir / ".env"
        self.vault_path = self.base_dir / "data" / ".vault.json"
        self.prefer_keyring = prefer_keyring
        self._keyring = None
        self._fernet_cls = None
        if prefer_keyring:
            try:
                import keyring  # type: ignore

                self._keyring = keyring
            except Exception:
                self._keyring = None
        try:
            from cryptography.fernet import Fernet  # type: ignore

            self._fernet_cls = Fernet
        except Exception:
            self._fernet_cls = None

    @property
    def backend_name(self) -> str:
        """Report which storage backend is active."""
        if self._keyring is not None:
            return "os-keyring"
        if self._fernet_cls is not None:
            return "encrypted-vault"
        return "dotenv-file"

    def set_secret(self, key: str, value: str, mirror_env: bool = True) -> str:
        """Store a secret using the strongest available backend."""
        clean_key = (key or "").strip()
        clean_val = (value or "").replace("\n", "").replace("\r", "").strip()
        if not clean_key:
            raise ValueError("Secret key name cannot be empty.")

        backend = "dotenv-file"
        if self._keyring is not None:
            try:
                if clean_val:
                    self._keyring.set_password(SERVICE_NAME, clean_key, clean_val)
                else:
                    try:
                        self._keyring.delete_password(SERVICE_NAME, clean_key)
                    except Exception:
                        pass
                backend = "os-keyring"
            except Exception:
                backend = "dotenv-file"

        if backend == "dotenv-file" and self._fernet_cls is not None:
            try:
                self._save_vault_entry(clean_key, clean_val)
                backend = "encrypted-vault"
            except Exception:
                backend = "dotenv-file"

        # Mirror into .env only when requested or when using dotenv fallback
        if mirror_env or backend == "dotenv-file":
            save_env_key(clean_key, clean_val, self.env_path)
            _restrict_file_permissions(self.env_path)
        else:
            os.environ[clean_key] = clean_val
        return backend

    def get_secret(self, key: str, default: str = "") -> str:
        """Retrieve a secret from keyring, encrypted vault, environment, or default."""
        clean_key = (key or "").strip()
        if not clean_key:
            return default

        if self._keyring is not None:
            try:
                val = self._keyring.get_password(SERVICE_NAME, clean_key)
                if val:
                    return str(val).strip()
            except Exception:
                pass

        if self._fernet_cls is not None and self.vault_path.exists():
            try:
                val = self._read_vault_entry(clean_key)
                if val:
                    return val
            except Exception:
                pass

        return os.environ.get(clean_key, default).strip()

    def _load_vault(self) -> Dict[str, object]:
        if not self.vault_path.exists():
            return {}
        try:
            data = json.loads(self.vault_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_vault_entry(self, key: str, value: str) -> None:
        assert self._fernet_cls is not None
        self.vault_path.parent.mkdir(parents=True, exist_ok=True)
        vault = self._load_vault()
        salt_b64 = str(vault.get("salt", ""))
        if not salt_b64:
            salt = os.urandom(16)
            salt_b64 = base64.b64encode(salt).decode("ascii")
            vault["salt"] = salt_b64
        else:
            salt = base64.b64decode(salt_b64.encode("ascii"))
        entries = vault.get("entries")
        if not isinstance(entries, dict):
            entries = {}
        fernet = self._fernet_cls(_derive_machine_key(salt))
        if value:
            entries[key] = fernet.encrypt(value.encode("utf-8")).decode("ascii")
        else:
            entries.pop(key, None)
        vault["entries"] = entries
        tmp = self.vault_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(vault, indent=2), encoding="utf-8")
        tmp.replace(self.vault_path)
        _restrict_file_permissions(self.vault_path)

    def _read_vault_entry(self, key: str) -> Optional[str]:
        assert self._fernet_cls is not None
        vault = self._load_vault()
        salt_b64 = str(vault.get("salt", ""))
        entries = vault.get("entries")
        if not salt_b64 or not isinstance(entries, dict) or key not in entries:
            return None
        salt = base64.b64decode(salt_b64.encode("ascii"))
        fernet = self._fernet_cls(_derive_machine_key(salt))
        token = str(entries[key]).encode("ascii")
        return fernet.decrypt(token).decode("utf-8").strip()

    def diagnostics(self) -> Dict[str, object]:
        """Return non-sensitive metadata about credential storage."""
        return {
            "backend": self.backend_name,
            "keyring_installed": self._keyring is not None,
            "cryptography_installed": self._fernet_cls is not None,
            "vault_exists": self.vault_path.exists(),
            "env_exists": self.env_path.exists(),
        }
