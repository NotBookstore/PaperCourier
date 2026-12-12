from __future__ import annotations

import logging
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

CUPS_ENV = {"LC_ALL": "C", "LANG": "C"}
JOB_REASON = re.compile(r"job-[a-z][a-z0-9-]*")
SUCCESS_REASONS = {"job-completed-successfully", "job-completed-with-warnings"}
FAILURE_REASONS = {
    "job-canceled-by-user",
    "job-canceled-by-operator",
    "job-canceled-by-system",
    "job-aborted-by-system",
    "job-completed-with-errors",
}


class PrinterError(RuntimeError):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _run(command: list[str], *, timeout: float = 20.0) -> subprocess.CompletedProcess[str]:
    import os

    env = os.environ.copy()
    env.update(CUPS_ENV)
    try:
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            check=False,
        )
    except FileNotFoundError as exc:
        raise PrinterError(f"找不到命令 {command[0]}，请先安装 CUPS 打印系统") from exc
    except subprocess.TimeoutExpired as exc:
        raise PrinterError(f"命令 {command[0]} 执行超时") from exc


def build_lp_command(path: Path, options: dict[str, Any]) -> list[str]:
    command = ["lp"]
    printer = str(options.get("printer_name") or "").strip()
    if printer:
        command += ["-d", printer]

    copies = int(options.get("copies") or 1)
    if copies > 1:
        command += ["-n", str(copies)]

    paper_size = str(options.get("paper_size") or "").strip()
    if paper_size:
        command += ["-o", f"media={paper_size}"]

    if str(options.get("orientation") or "portrait") == "landscape":
        command += ["-o", "landscape"]

    duplex = str(options.get("duplex") or "none")
    if duplex == "long-edge":
        command += ["-o", "sides=two-sided-long-edge"]
    elif duplex == "short-edge":
        command += ["-o", "sides=two-sided-short-edge"]

    if str(options.get("color_mode") or "color") == "monochrome":
        command += ["-o", "print-color-mode=monochrome"]

    if options.get("fit_to_page", True):
        command += ["-o", "fit-to-page"]

    command += ["-o", f"job-name=PaperCourier-{path.stem[:40]}"]
    command.append(str(path))
    return command


class PrinterService:
    """Thin wrapper around CUPS' lp/lpstat/cancel command line tools."""

    def __init__(self, dry_run: bool = False):
        self.dry_run = bool(dry_run)
        self._lock = threading.Lock()
        self._active_jobs: dict[str, str] = {}

    @property
    def available(self) -> bool:
        return bool(shutil.which("lp") and shutil.which("lpstat"))

    def list_printers(self) -> list[dict[str, Any]]:
        if not self.available:
            return []
        result = _run(["lpstat", "-a"])
        printers: list[dict[str, Any]] = []
        for line in result.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            parts = line.split()
            name = parts[0]
            printers.append(
                {
                    "name": name,
                    "accepting": "accepting" in line.lower(),
                    "detail": line,
                }
            )
        return printers

    def default_printer(self) -> str:
        if not self.available:
            return ""
        result = _run(["lpstat", "-d"])
        line = result.stdout.strip()
        lowered = line.lower()
        if "no system default" in lowered:
            return ""
        for separator in (":", "："):
            if separator in line:
                value = line.split(separator, 1)[1].strip()
                return value.split()[0] if value else ""
        return ""

    # --------------------------------------------------------------- job state
    def _set_active(self, printer_name: str, job_id: str) -> None:
        with self._lock:
            self._active_jobs[printer_name] = job_id

    def _clear_active(self, printer_name: str, job_id: str) -> None:
        with self._lock:
            if self._active_jobs.get(printer_name) == job_id:
                self._active_jobs.pop(printer_name, None)

    def current_job_id(self, printer_name: str) -> str:
        with self._lock:
            return self._active_jobs.get(printer_name, "")

    def _job_reasons(self, job_id: str, printer_name: str) -> list[str]:
        result = _run(
            ["lpstat", "-l", "-W", "all", "-o", printer_name], timeout=10.0
        )
        reasons: list[str] = []
        inside = False
        for line in (result.stdout or "").splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if not line[0].isspace():
                if inside:
                    break
                inside = stripped.split()[0] == job_id
                continue
            if inside:
                reasons.extend(JOB_REASON.findall(stripped))
        return reasons

    def _wait_for_job(
        self,
        job_id: str,
        printer_name: str,
        timeout: int,
        cancel_event: threading.Event | None = None,
    ) -> None:
        deadline = time.monotonic() + max(5, timeout)
        unknown_attempts = 0
        while time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                raise PrinterError("打印已取消")
            result = _run(
                ["lpstat", "-W", "not-completed", "-o", printer_name], timeout=10.0
            )
            remaining = result.stdout or ""
            if job_id in remaining:
                unknown_attempts = 0
                time.sleep(0.5)
                continue

            reasons = self._job_reasons(job_id, printer_name)
            if any(reason in SUCCESS_REASONS for reason in reasons):
                return
            if any(reason in FAILURE_REASONS for reason in reasons):
                text = "、".join(dict.fromkeys(reasons))
                raise PrinterError(f"打印任务未成功完成：{text}")
            if reasons:
                text = "、".join(dict.fromkeys(reasons))
                raise PrinterError(f"打印任务状态异常：{text}")
            # CUPS may briefly report neither queue membership nor a final
            # state reason while the job transitions. Retry before failing.
            if unknown_attempts < 3:
                unknown_attempts += 1
                time.sleep(0.3)
                continue
            raise PrinterError("打印任务已从队列消失，无法确认打印结果")

        self.cancel_job(printer_name, job_id)
        raise PrinterError(f"等待打印完成超时（{timeout} 秒），已取消打印任务")

    def cancel_job(self, printer_name: str = "", job_id: str = "") -> None:
        if self.dry_run:
            return
        if not self.available:
            raise PrinterError("未找到 CUPS 的 lp/lpstat 命令，请先安装并配置打印机")
        target = str(job_id or "").strip()
        if not target:
            target = self.current_job_id(printer_name)
        if target:
            command = ["cancel", target]
        elif printer_name:
            command = ["cancel", "-a", printer_name]
        else:
            raise PrinterError("没有正在打印的 CUPS 任务")
        result = _run(command, timeout=20.0)
        if result.returncode != 0:
            message = (result.stderr or result.stdout or "cancel 命令执行失败").strip()
            raise PrinterError(message[:300] or "取消打印任务失败")

    # ------------------------------------------------------------------- print
    def print_file(self, path: Path, options: dict[str, Any]) -> dict[str, Any]:
        source = Path(path)
        if not source.is_file():
            raise PrinterError("待打印文件不存在")
        if self.dry_run or options.get("dry_run"):
            log.info("[dry-run] would print %s with %s", source.name, options)
            return {"ok": True, "job_id": "dry-run", "detail": "演练模式：未实际发送到打印机"}

        if not self.available:
            raise PrinterError("未找到 CUPS 的 lp/lpstat 命令，请先安装并配置打印机")

        printer_name = str(options.get("printer_name") or "").strip() or self.default_printer()
        if not printer_name:
            raise PrinterError("没有设置默认打印机，请在网页设置中选择打印机")

        cancel_event = options.get("_cancel_event")
        if isinstance(cancel_event, threading.Event) and cancel_event.is_set():
            raise PrinterError("打印已取消")

        command = build_lp_command(source, {**options, "printer_name": printer_name})
        result = _run(command, timeout=30.0)
        output = (result.stdout or "") + (result.stderr or "")
        if result.returncode != 0:
            message = (result.stderr or result.stdout or "lp 命令执行失败").strip()
            raise PrinterError(message[:300] or "lp 命令执行失败")

        match = re.search(r"request id is (\S+)", result.stdout or "", re.IGNORECASE)
        job_id = match.group(1).rstrip(")") if match else ""
        if not job_id:
            return {"ok": True, "job_id": "", "detail": "打印任务已提交"}

        if options.get("wait_for_completion", True):
            timeout = int(options.get("print_timeout") or 180)
            self._set_active(printer_name, job_id)
            try:
                self._wait_for_job(job_id, printer_name, timeout, cancel_event)
            finally:
                self._clear_active(printer_name, job_id)
            return {"ok": True, "job_id": job_id, "detail": f"打印任务 {job_id} 已完成"}

        return {"ok": True, "job_id": job_id, "detail": f"打印任务 {job_id} 已提交"}
