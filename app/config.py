from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


# 1 << 25 = GROUP_AND_C2C_EVENT. PaperCourier listens to private and group messages.
DEFAULT_INTENTS = 1 << 25


def _load_dotenv(path: Path) -> None:
    """A deliberately small .env reader; real env vars always win."""

    if not path.is_file():
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return

    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)


def _as_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _as_int(value: str | None, default: int) -> int:
    try:
        parsed = int(value or "")
    except (TypeError, ValueError):
        return default
    return parsed if parsed >= 0 else default


@dataclass(slots=True)
class AppSettings:
    root: Path
    data_dir: Path
    host: str = "0.0.0.0"
    port: int = 8790
    app_id: str = ""
    app_secret: str = ""
    intents: int = DEFAULT_INTENTS
    auto_connect: bool = True
    api_base: str = "https://api.bot.qq.com"
    token_url: str = "https://api.bot.qq.com/app/getAppAccessToken"
    gateway_url: str = ""
    credential_source: str = "none"
    log_level: str = "INFO"
    dry_run: bool = False

    @property
    def db_path(self) -> Path:
        return self.data_dir / "papercourier.db"

    @property
    def files_dir(self) -> Path:
        return self.data_dir / "files"

    @property
    def credentials_path(self) -> Path:
        return self.data_dir / "credentials.json"

    @property
    def settings_path(self) -> Path:
        return self.data_dir / "settings.json"

    @property
    def auth_path(self) -> Path:
        return self.data_dir / "auth.json"

    @property
    def log_path(self) -> Path:
        return self.data_dir / "papercourier.log"

    @property
    def has_env_credentials(self) -> bool:
        return bool(self.app_id.strip() and self.app_secret.strip())

    def ensure_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.files_dir.mkdir(parents=True, exist_ok=True)

    @classmethod
    def load(cls, root: Path | None = None) -> "AppSettings":
        project_root = (root or Path(__file__).resolve().parent.parent).resolve()
        _load_dotenv(project_root / ".env")

        data_override = os.getenv("PAPERCOURIER_DATA_DIR", "").strip()
        data_dir = Path(data_override).expanduser() if data_override else project_root / "data"
        if not data_dir.is_absolute():
            data_dir = (project_root / data_dir).resolve()

        settings = cls(
            root=project_root,
            data_dir=data_dir,
            host=os.getenv("PAPERCOURIER_HOST", "0.0.0.0").strip() or "0.0.0.0",
            port=_as_int(os.getenv("PAPERCOURIER_PORT"), 8790),
            app_id=os.getenv("QQ_APP_ID", "").strip(),
            app_secret=os.getenv("QQ_APP_SECRET", "").strip(),
            intents=_as_int(os.getenv("QQ_INTENTS"), DEFAULT_INTENTS),
            auto_connect=_as_bool(os.getenv("QQ_AUTO_CONNECT"), True),
            api_base=os.getenv("QQ_API_BASE", "https://api.bot.qq.com").rstrip("/"),
            token_url=os.getenv(
                "QQ_TOKEN_URL", "https://api.bot.qq.com/app/getAppAccessToken"
            ).strip(),
            gateway_url=os.getenv("QQ_GATEWAY_URL", "").strip(),
            log_level=os.getenv("PAPERCOURIER_LOG_LEVEL", "INFO").strip().upper() or "INFO",
            dry_run=_as_bool(os.getenv("PAPERCOURIER_DRY_RUN"), False),
        )
        settings.ensure_directories()
        return settings
