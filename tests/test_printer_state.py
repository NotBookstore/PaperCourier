from __future__ import annotations

from types import SimpleNamespace

import pytest

from app import printer as printer_module
from app.printer import PrinterError, PrinterService


def _fake_run(job_block: str):
    def run(command, *, timeout=20.0):
        if "-l" in command:
            return SimpleNamespace(stdout=job_block, returncode=0, stderr="")
        return SimpleNamespace(stdout="", returncode=0, stderr="")

    return run


def test_wait_for_job_requires_completed_state(monkeypatch):
    block = (
        "Office-42  alice  1024  2026-12-13 10:00:00\n"
        "\t状态：\n"
        "\t警告：job-completed-successfully\n"
        "\t已为 Office 列队\n"
    )
    monkeypatch.setattr(printer_module, "_run", _fake_run(block))
    service = PrinterService()
    service._wait_for_job("Office-42", "Office", timeout=5)


def test_wait_for_job_rejects_cancelled_state(monkeypatch):
    block = (
        "Office-43  alice  1024  2026-12-13 10:00:00\n"
        "\t状态：\n"
        "\t警告：job-canceled-by-user\n"
        "\t已为 Office 列队\n"
    )
    monkeypatch.setattr(printer_module, "_run", _fake_run(block))
    service = PrinterService()
    with pytest.raises(PrinterError) as excinfo:
        service._wait_for_job("Office-43", "Office", timeout=5)
    assert "未成功完成" in excinfo.value.message


def test_wait_for_job_rejects_unknown_state(monkeypatch):
    monkeypatch.setattr(printer_module, "_run", _fake_run(""))
    service = PrinterService()
    with pytest.raises(PrinterError) as excinfo:
        service._wait_for_job("Office-44", "Office", timeout=5)
    assert "无法确认" in excinfo.value.message
