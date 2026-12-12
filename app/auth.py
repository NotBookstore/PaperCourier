from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
from pathlib import Path
from typing import Any

from .db import Database
from .timeutil import iso_after, parse_iso, utc_now

log = logging.getLogger(__name__)

PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128
REMEMBER_SECONDS = 365 * 24 * 3600
SESSION_SECONDS = 12 * 3600
SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1


class AuthError(ValueError):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _validate_password(password: str) -> str:
    value = str(password or "")
    if len(value) < PASSWORD_MIN_LENGTH:
        raise AuthError(f"密码至少需要 {PASSWORD_MIN_LENGTH} 位")
    if len(value) > PASSWORD_MAX_LENGTH:
        raise AuthError(f"密码最多 {PASSWORD_MAX_LENGTH} 位")
    if "\x00" in value:
        raise AuthError("密码包含非法字符")
    return value


class AuthService:
    """Password hashing and login sessions for the LAN web console."""

    def __init__(self, db: Database, path: Path):
        self.db = db
        self.path = Path(path)
        self._lock = threading.RLock()

    def configured(self) -> bool:
        return self.path.is_file()

    def _read(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        temporary.replace(self.path)

    @staticmethod
    def _hash(password: str, salt: bytes) -> bytes:
        return hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=SCRYPT_N,
            r=SCRYPT_R,
            p=SCRYPT_P,
            dklen=32,
        )

    def setup(self, password: str) -> None:
        value = _validate_password(password)
        with self._lock:
            if self.path.is_file():
                raise AuthError("网页密码已经设置过了")
            salt = os.urandom(16)
            digest = self._hash(value, salt)
            self._write(
                {
                    "version": 1,
                    "algorithm": "scrypt",
                    "n": SCRYPT_N,
                    "r": SCRYPT_R,
                    "p": SCRYPT_P,
                    "salt": salt.hex(),
                    "hash": digest.hex(),
                    "created_at": iso_after(0),
                }
            )
            self.db.delete_all_web_sessions()

    def verify(self, password: str) -> bool:
        if not self.path.is_file():
            return False
        data = self._read()
        try:
            salt = bytes.fromhex(str(data.get("salt") or ""))
            expected = bytes.fromhex(str(data.get("hash") or ""))
        except ValueError:
            log.error("网页密码文件格式不正确：%s", self.path)
            return False
        if not salt or not expected:
            return False
        actual = self._hash(str(password or ""), salt)
        return hmac.compare_digest(actual, expected)

    def change_password(self, current_password: str, new_password: str) -> None:
        if not self.verify(current_password):
            raise AuthError("当前密码不正确")
        value = _validate_password(new_password)
        with self._lock:
            salt = os.urandom(16)
            digest = self._hash(value, salt)
            self._write(
                {
                    "version": 1,
                    "algorithm": "scrypt",
                    "n": SCRYPT_N,
                    "r": SCRYPT_R,
                    "p": SCRYPT_P,
                    "salt": salt.hex(),
                    "hash": digest.hex(),
                    "created_at": iso_after(0),
                }
            )
            self.db.delete_all_web_sessions()

    def create_session(self, remember: bool) -> tuple[str, int, str]:
        token = secrets.token_urlsafe(32)
        session_id = hashlib.sha256(token.encode("utf-8")).hexdigest()
        ttl = REMEMBER_SECONDS if remember else SESSION_SECONDS
        expires_at = iso_after(ttl)
        self.db.create_web_session(
            session_id, expires_at=expires_at, remember=bool(remember)
        )
        return token, ttl, expires_at

    def resolve(self, token: str | None) -> dict[str, Any] | None:
        if not token or not self.configured():
            return None
        session_id = hashlib.sha256(str(token).encode("utf-8")).hexdigest()
        session = self.db.get_web_session(session_id)
        if session is None:
            return None
        expires = parse_iso(session.get("expires_at"))
        if expires is None or expires <= utc_now():
            return None
        return session

    def revoke(self, token: str | None) -> None:
        if not token:
            return
        session_id = hashlib.sha256(str(token).encode("utf-8")).hexdigest()
        self.db.delete_web_session(session_id)

    def revoke_all(self) -> None:
        self.db.delete_all_web_sessions()
