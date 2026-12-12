from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .timeutil import iso_now


@dataclass(slots=True)
class SavedCredentials:
    app_id: str
    app_secret: str
    intents: int
    protection: str = "plain"


class CredentialStore:
    """Store QQ AppID/AppSecret in a 0600 JSON file inside the data directory."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> SavedCredentials | None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        app_id = str(data.get("app_id") or "").strip()
        secret = str(data.get("app_secret") or data.get("secret") or "").strip()
        if not app_id or not secret:
            return None
        try:
            intents = int(data.get("intents") or 0)
        except (TypeError, ValueError):
            intents = 0
        return SavedCredentials(app_id=app_id, app_secret=secret, intents=intents)

    def save(self, app_id: str, app_secret: str, intents: int) -> SavedCredentials:
        app_id = str(app_id or "").strip()
        app_secret = str(app_secret or "").strip()
        if not app_id or not app_secret:
            raise ValueError("AppID 与 AppSecret 都不能为空")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "app_id": app_id,
            "app_secret": app_secret,
            "intents": int(intents),
            "saved_at": iso_now(),
        }
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self.path)
        try:
            self.path.chmod(0o600)
        except OSError:
            pass
        return SavedCredentials(app_id=app_id, app_secret=app_secret, intents=intents)

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)
