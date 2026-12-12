from __future__ import annotations

from pathlib import Path

import pytest

from app.printer import PrinterError, PrinterService, build_lp_command


def test_build_lp_command():
    command = build_lp_command(
        Path("/tmp/报告.pdf"),
        {
            "printer_name": "Office",
            "copies": 3,
            "paper_size": "A4",
            "orientation": "landscape",
            "duplex": "long-edge",
            "color_mode": "monochrome",
            "fit_to_page": True,
        },
    )
    assert command[:2] == ["lp", "-d"]
    assert "Office" in command
    assert "-n" in command and "3" in command
    assert "media=A4" in command
    assert "landscape" in command
    assert "sides=two-sided-long-edge" in command
    assert "print-color-mode=monochrome" in command
    assert "fit-to-page" in command
    assert command[-1] == "/tmp/报告.pdf"


def test_dry_run_returns_without_calling_lp(tmp_path):
    source = tmp_path / "test.txt"
    source.write_text("hello", encoding="utf-8")
    service = PrinterService(dry_run=True)
    result = service.print_file(source, {"printer_name": "Any"})
    assert result["ok"] is True
    assert result["job_id"] == "dry-run"


def test_missing_file_raises(tmp_path):
    service = PrinterService(dry_run=True)
    with pytest.raises(PrinterError):
        service.print_file(tmp_path / "missing.pdf", {})
