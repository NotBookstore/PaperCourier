from __future__ import annotations

import copy
import json
import re
import threading
from pathlib import Path
from typing import Any


DEFAULTS: dict[str, Any] = {
    "max_files": 20,
    "max_file_mb": 50,
    "printer_name": "",
    "copies": 1,
    "paper_size": "A4",
    "orientation": "portrait",
    "duplex": "none",
    "color_mode": "color",
    "fit_to_page": True,
    "wait_for_completion": True,
    "print_timeout": 180,
    "dry_run": False,
    "private_access_mode": "blacklist",
    "private_allowed_members": [],
    "group_enabled": False,
    "group_access_mode": "whitelist",
    "group_allowed_members": [],
    "keywords": {
        "list": ["查看预打印列表", "预打印列表", "列表"],
        "delete": ["删除", "删"],
        "print": ["打印"],
        "help": ["帮助", "使用说明", "help"],
    },
}

KEYWORD_GROUPS = ("list", "delete", "print", "help")
ACCESS_MODES = {"blacklist", "whitelist"}
MAX_KEYWORD_LENGTH = 30
MAX_KEYWORDS_PER_GROUP = 20


class SettingsError(ValueError):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _clean_member_list(value: Any, label: str = "成员") -> list[str]:
    if isinstance(value, str):
        value = re.split(r"[,，\n]", value)
    if not isinstance(value, list):
        raise SettingsError(f"{label} OpenID 必须是列表")
    result: list[str] = []
    for item in value:
        text = str(item or "").strip()
        if not text:
            continue
        if len(text) > 80 or re.search(r"[\x00-\x1f]", text):
            raise SettingsError(f"{label} OpenID 格式不正确")
        if text not in result:
            result.append(text)
    if len(result) > 200:
        raise SettingsError(f"{label} OpenID 最多 200 个")
    return result


def _clean_keyword_list(value: Any, label: str) -> list[str]:
    if isinstance(value, str):
        value = re.split(r"[,，\n]", value)
    if not isinstance(value, list):
        raise SettingsError(f"{label}必须是关键词列表")
    result: list[str] = []
    for item in value:
        text = str(item or "").strip()
        if not text:
            continue
        if len(text) > MAX_KEYWORD_LENGTH:
            raise SettingsError(f"关键词「{text[:20]}…」过长（最多 {MAX_KEYWORD_LENGTH} 字）")
        if text not in result:
            result.append(text)
    if not result:
        raise SettingsError(f"{label}至少需要一个关键词")
    if len(result) > MAX_KEYWORDS_PER_GROUP:
        raise SettingsError(f"{label}最多 {MAX_KEYWORDS_PER_GROUP} 个关键词")
    return result


def normalize(patch: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    """Validate a partial settings patch and return the merged settings."""

    result = copy.deepcopy(base)

    if "max_files" in patch:
        try:
            value = int(patch["max_files"])
        except (TypeError, ValueError) as exc:
            raise SettingsError("文件数量上限必须是整数") from exc
        if not 1 <= value <= 200:
            raise SettingsError("文件数量上限需在 1 到 200 之间")
        result["max_files"] = value

    if "max_file_mb" in patch:
        try:
            value = int(patch["max_file_mb"])
        except (TypeError, ValueError) as exc:
            raise SettingsError("单文件大小上限必须是整数") from exc
        if not 1 <= value <= 500:
            raise SettingsError("单文件大小上限需在 1 到 500 MB 之间")
        result["max_file_mb"] = value

    if "printer_name" in patch:
        value = str(patch["printer_name"] or "").strip()
        if len(value) > 120 or re.search(r"[\x00-\x1f]", value):
            raise SettingsError("打印机名称不合法")
        result["printer_name"] = value

    if "copies" in patch:
        try:
            value = int(patch["copies"])
        except (TypeError, ValueError) as exc:
            raise SettingsError("打印份数必须是整数") from exc
        if not 1 <= value <= 99:
            raise SettingsError("打印份数需在 1 到 99 之间")
        result["copies"] = value

    if "paper_size" in patch:
        value = str(patch["paper_size"] or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_. -]{0,24}", value):
            raise SettingsError("纸张规格不合法")
        result["paper_size"] = value

    if "orientation" in patch:
        value = str(patch["orientation"] or "").strip()
        if value not in {"portrait", "landscape"}:
            raise SettingsError("方向只能是纵向或横向")
        result["orientation"] = value

    if "duplex" in patch:
        value = str(patch["duplex"] or "").strip()
        if value not in {"none", "long-edge", "short-edge"}:
            raise SettingsError("双面模式不合法")
        result["duplex"] = value

    if "color_mode" in patch:
        value = str(patch["color_mode"] or "").strip()
        if value not in {"color", "monochrome"}:
            raise SettingsError("颜色模式只能是彩色或黑白")
        result["color_mode"] = value

    for key in ("fit_to_page", "wait_for_completion", "dry_run", "group_enabled"):
        if key in patch:
            result[key] = bool(patch[key])

    for key, label in (
        ("private_access_mode", "私聊权限模式"),
        ("group_access_mode", "群聊权限模式"),
    ):
        if key in patch:
            value = str(patch[key] or "").strip()
            if value not in ACCESS_MODES:
                raise SettingsError(f"{label}只能是黑名单或白名单")
            result[key] = value

    if "private_allowed_members" in patch:
        result["private_allowed_members"] = _clean_member_list(
            patch["private_allowed_members"], "私聊成员"
        )

    if "group_allowed_members" in patch:
        result["group_allowed_members"] = _clean_member_list(
            patch["group_allowed_members"], "群成员"
        )

    if "print_timeout" in patch:
        try:
            value = int(patch["print_timeout"])
        except (TypeError, ValueError) as exc:
            raise SettingsError("打印超时必须是整数秒") from exc
        if not 5 <= value <= 1800:
            raise SettingsError("打印超时需在 5 到 1800 秒之间")
        result["print_timeout"] = value

    if "keywords" in patch:
        incoming = patch["keywords"]
        if not isinstance(incoming, dict):
            raise SettingsError("关键词配置格式不正确")
        keywords = copy.deepcopy(result["keywords"])
        for group in KEYWORD_GROUPS:
            if group in incoming:
                label = {
                    "list": "查看列表关键词",
                    "delete": "删除关键词",
                    "print": "打印关键词",
                    "help": "帮助关键词",
                }[group]
                keywords[group] = _clean_keyword_list(incoming[group], label)
        result["keywords"] = keywords

    return result


class SettingsStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._data = self._load()

    def _load(self) -> dict[str, Any]:
        data = copy.deepcopy(DEFAULTS)
        if self.path.is_file():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                loaded = None
            if isinstance(loaded, dict):
                try:
                    data = normalize(loaded, data)
                except SettingsError:
                    data = copy.deepcopy(DEFAULTS)
        return data

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self.path)

    def get(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            merged = normalize(patch, self._data)
            self._data = merged
            self._save()
            return copy.deepcopy(self._data)
