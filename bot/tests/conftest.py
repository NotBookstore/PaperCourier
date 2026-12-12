from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import AppSettings
from app.db import Database
from app.files import FileStore
from app.hub import EventHub
from app.messenger import Messenger
from app.queue import PrintQueueService
from app.settings_store import SettingsStore
from tests.helpers import FakePrinter, FakeQQ


@pytest.fixture()
def ctx(tmp_path: Path) -> SimpleNamespace:
    settings = AppSettings(
        root=tmp_path,
        data_dir=tmp_path / "data",
        auto_connect=False,
        dry_run=True,
    )
    settings.ensure_directories()
    db = Database(settings.db_path)
    store = SettingsStore(settings.settings_path)
    files = FileStore(settings.files_dir)
    hub = EventHub()
    printer = FakePrinter()
    qq = FakeQQ()
    messenger = Messenger(db, hub, qq)
    queue = PrintQueueService(db, store, files, printer, hub, messenger)
    return SimpleNamespace(
        settings=settings,
        db=db,
        store=store,
        files=files,
        hub=hub,
        printer=printer,
        qq=qq,
        messenger=messenger,
        queue=queue,
    )
