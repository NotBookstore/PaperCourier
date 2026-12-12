from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from app.printer import PrinterError


class FakePrinter:
    def __init__(self, fail_markers: set[str] | None = None):
        self.calls: list[tuple[Path, dict]] = []
        self.fail_markers = set(fail_markers or ())
        self.dry_run = False

    @property
    def available(self) -> bool:
        return True

    def list_printers(self) -> list[dict]:
        return [{"name": "Fake", "accepting": True, "detail": "Fake accepting"}]

    def default_printer(self) -> str:
        return "Fake"

    def print_file(self, path: Path, options: dict) -> dict:
        self.calls.append((Path(path), dict(options)))
        if any(marker in Path(path).name for marker in self.fail_markers):
            raise PrinterError("模拟打印失败")
        return {"ok": True, "job_id": "fake-1", "detail": "fake ok"}

    def current_job_id(self, printer_name: str) -> str:
        return "fake-1"

    def cancel_job(self, printer_name: str = "", job_id: str = "") -> None:
        return None


class FakeQQ:
    def __init__(self):
        self.online = True
        self.sent: list[dict] = []
        self.group_sent: list[dict] = []

    async def send_text(self, **kwargs):
        self.sent.append(kwargs)
        return {"id": f"fake-{len(self.sent)}"}

    async def send_group_text(self, **kwargs):
        self.group_sent.append(kwargs)
        return {"id": f"fake-group-{len(self.group_sent)}"}


async def add_file(ctx: SimpleNamespace, name: str, content: bytes = b"paper", user: str = "u1") -> dict:
    info = ctx.files.save_bytes(content, name, "application/octet-stream")
    item, _ = await ctx.queue.add_pending(
        user_id=user,
        user_name=f"用户{user}",
        source="qq" if user.startswith("u") else "web",
        file_info=info,
    )
    return item


async def wait_job(ctx: SimpleNamespace, job_id: str) -> dict:
    import asyncio

    for _ in range(200):
        job = ctx.db.get_job(job_id)
        if job and job["status"] != "printing":
            return job
        await asyncio.sleep(0.01)
    raise AssertionError("print job did not finish")
