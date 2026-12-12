from __future__ import annotations

import mimetypes
import os
import re
import uuid
from pathlib import Path
from typing import Any

import httpx

DOWNLOAD_CHUNK = 256 * 1024
UPLOAD_CHUNK = 1024 * 1024


class FileStoreError(ValueError):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def sanitize_filename(name: str, mime: str = "") -> str:
    raw = str(name or "").strip().replace("\\", "/")
    raw = raw.rsplit("/", 1)[-1]
    raw = re.sub(r"[\x00-\x1f<>:\"/\\|?*]", "_", raw)
    raw = raw.strip(" .")
    if not raw:
        raw = "file"
    stem, ext = os.path.splitext(raw)
    if len(ext) > 12:
        stem, ext = raw, ""
    stem = stem[:100].rstrip(" .") or "file"
    if not ext:
        guessed = mimetypes.guess_extension((mime or "").split(";")[0].strip())
        if guessed and len(guessed) <= 12:
            ext = guessed
    return f"{stem}{ext}"


def human_size(size: int) -> str:
    value = float(max(0, int(size or 0)))
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


class FileStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ paths
    def path_for(self, stored_name: str) -> Path:
        name = os.path.basename(str(stored_name or ""))
        if not name or name in {".", ".."}:
            raise FileStoreError("文件记录不合法")
        path = (self.root / name).resolve()
        if path.parent != self.root.resolve():
            raise FileStoreError("文件路径越界")
        return path

    def exists(self, stored_name: str) -> bool:
        try:
            return self.path_for(stored_name).is_file()
        except FileStoreError:
            return False

    def delete(self, stored_name: str) -> None:
        try:
            self.path_for(stored_name).unlink(missing_ok=True)
        except OSError:
            pass

    def _stored_name(self, original_name: str) -> str:
        return f"{uuid.uuid4().hex[:12]}_{sanitize_filename(original_name)}"

    # ------------------------------------------------------------------ writes
    def save_bytes(self, data: bytes, original_name: str, mime: str = "", *, max_bytes: int = 0) -> dict[str, Any]:
        if max_bytes and len(data) > max_bytes:
            raise FileStoreError(f"文件超过大小上限（{max_bytes // (1024 * 1024)} MB）")
        if not data:
            raise FileStoreError("文件内容是空的")
        original = sanitize_filename(original_name, mime)
        stored = self._stored_name(original)
        target = self.path_for(stored)
        target.write_bytes(data)
        return {
            "original_name": original,
            "stored_name": stored,
            "size": len(data),
            "mime": mime or mimetypes.guess_type(original)[0] or "application/octet-stream",
        }

    async def save_upload(self, upload: Any, original_name: str, mime: str, *, max_bytes: int) -> dict[str, Any]:
        original = sanitize_filename(original_name, mime)
        stored = self._stored_name(original)
        target = self.path_for(stored)
        temporary = target.with_suffix(target.suffix + ".part")
        total = 0
        try:
            with temporary.open("wb") as handle:
                while True:
                    chunk = await upload.read(UPLOAD_CHUNK)
                    if not chunk:
                        break
                    total += len(chunk)
                    if max_bytes and total > max_bytes:
                        raise FileStoreError(f"文件超过大小上限（{max_bytes // (1024 * 1024)} MB）")
                    handle.write(chunk)
            if total == 0:
                raise FileStoreError("文件内容是空的")
            temporary.replace(target)
        except Exception:
            temporary.unlink(missing_ok=True)
            target.unlink(missing_ok=True)
            raise
        return {
            "original_name": original,
            "stored_name": stored,
            "size": total,
            "mime": mime or mimetypes.guess_type(original)[0] or "application/octet-stream",
        }

    async def download(self, url: str, original_name: str, mime: str, *, max_bytes: int) -> dict[str, Any]:
        if not url:
            raise FileStoreError("QQ 附件没有下载地址")
        original = sanitize_filename(original_name, mime)
        stored = self._stored_name(original)
        target = self.path_for(stored)
        temporary = target.with_suffix(target.suffix + ".part")
        total = 0
        try:
            async with httpx.AsyncClient(
                follow_redirects=True,
                timeout=httpx.Timeout(60.0, connect=15.0),
                headers={"User-Agent": "PaperCourier/0.1"},
            ) as client:
                async with client.stream("GET", url) as response:
                    response.raise_for_status()
                    length = int(response.headers.get("content-length") or 0)
                    if max_bytes and length and length > max_bytes:
                        raise FileStoreError(
                            f"文件超过大小上限（{max_bytes // (1024 * 1024)} MB）"
                        )
                    with temporary.open("wb") as handle:
                        async for chunk in response.aiter_bytes(DOWNLOAD_CHUNK):
                            total += len(chunk)
                            if max_bytes and total > max_bytes:
                                raise FileStoreError(
                                    f"文件超过大小上限（{max_bytes // (1024 * 1024)} MB）"
                                )
                            handle.write(chunk)
            if total == 0:
                raise FileStoreError("下载到的文件是空的")
            temporary.replace(target)
        except FileStoreError:
            temporary.unlink(missing_ok=True)
            raise
        except httpx.HTTPError as exc:
            temporary.unlink(missing_ok=True)
            raise FileStoreError(f"下载文件失败：{type(exc).__name__}") from exc
        except OSError as exc:
            temporary.unlink(missing_ok=True)
            raise FileStoreError(f"保存文件失败：{exc.strerror or exc}") from exc
        return {
            "original_name": original,
            "stored_name": stored,
            "size": total,
            "mime": mime or mimetypes.guess_type(original)[0] or "application/octet-stream",
        }
