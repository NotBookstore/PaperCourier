from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from .config import AppSettings


ERROR_HINTS = {
    100001: "请求过于频繁，请稍后再试",
    100007: "AppID 无效，或机器人当前状态不可用",
    100016: "AppID 或 AppSecret 不正确",
    10004: "AppID 对应的机器人不存在",
    304103: "被动回复已过期，请稍后再试或发送主动消息",
    40034005: "被动回复已过期，请在收到消息后尽快回复",
    40034105: "没有主动消息权限，请等待用户再次发消息",
    40034128: "被动回复时间或次数超限",
    40054005: "消息被平台去重，请重新发送",
    40054007: "消息内容超出 QQ 限制",
    40054010: "该会话不允许发送链接",
}


class QQAPIError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        code: int | None = None,
        status: int | None = None,
        endpoint: str = "",
        retryable: bool = False,
    ):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status
        self.endpoint = endpoint
        self.retryable = retryable

    def to_dict(self) -> dict[str, Any]:
        return {
            "message": self.message,
            "code": self.code,
            "status": self.status,
            "retryable": self.retryable,
        }


def _friendly_error(code: int | None, message: str) -> str:
    hint = ERROR_HINTS.get(code or -1)
    if hint:
        return hint
    cleaned = (message or "").strip()
    return cleaned[:240] if cleaned else "QQ 开放接口返回了未知错误"


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


@dataclass(slots=True)
class Credentials:
    app_id: str
    app_secret: str
    intents: int = 0


class TokenManager:
    def __init__(self, settings: AppSettings, credentials: Credentials, client: httpx.AsyncClient):
        self.settings = settings
        self.credentials = credentials
        self._client = client
        self._token: str | None = None
        self._expires_at = 0.0
        self._lock = asyncio.Lock()

    async def get(self, force: bool = False) -> str:
        async with self._lock:
            now = time.monotonic()
            if not force and self._token and now < self._expires_at - 90:
                return self._token
            try:
                response = await self._client.post(
                    self.settings.token_url,
                    json={
                        "appId": self.credentials.app_id,
                        "clientSecret": self.credentials.app_secret,
                    },
                )
            except httpx.HTTPError as exc:
                raise QQAPIError(
                    f"无法连接 QQ 鉴权服务：{type(exc).__name__}",
                    endpoint="getAppAccessToken",
                    retryable=True,
                ) from exc

            try:
                data = response.json()
            except ValueError:
                data = {}
            if not isinstance(data, dict):
                data = {}
            token = data.get("access_token")
            if response.status_code >= 400 or not token:
                code = _int_or_none(data.get("code"))
                message = _friendly_error(code, str(data.get("message") or response.reason_phrase))
                raise QQAPIError(
                    message,
                    code=code,
                    status=response.status_code,
                    endpoint="getAppAccessToken",
                    retryable=response.status_code >= 500 or code == 100001,
                )
            expires_in = _int_or_none(data.get("expires_in")) or 7200
            self._token = str(token)
            self._expires_at = time.monotonic() + max(60, expires_in)
            return self._token

    def invalidate(self) -> None:
        self._token = None
        self._expires_at = 0.0


class QQClient:
    def __init__(self, settings: AppSettings, credentials: Credentials):
        self.settings = settings
        self.credentials = credentials
        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(20.0, connect=10.0),
            headers={"User-Agent": "PaperCourier/0.1"},
        )
        self.tokens = TokenManager(settings, credentials, self._http)

    async def close(self) -> None:
        await self._http.aclose()

    async def _authorized(
        self, method: str, path: str, *, json: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        token = await self.tokens.get()
        url = f"{self.settings.api_base}{path}"
        for attempt in range(2):
            try:
                response = await self._http.request(
                    method,
                    url,
                    json=json,
                    headers={"Authorization": f"QQBot {token}"},
                )
            except httpx.HTTPError as exc:
                raise QQAPIError(
                    f"无法连接 QQ 开放接口：{type(exc).__name__}",
                    endpoint=path,
                    retryable=True,
                ) from exc

            try:
                payload = response.json()
            except ValueError:
                payload = {}
            if not isinstance(payload, dict):
                payload = {}

            if response.status_code == 401 and attempt == 0:
                self.tokens.invalidate()
                token = await self.tokens.get(force=True)
                continue

            if response.status_code >= 400 or payload.get("code"):
                code = _int_or_none(payload.get("code"))
                message = _friendly_error(code, str(payload.get("message") or response.reason_phrase))
                raise QQAPIError(
                    message,
                    code=code,
                    status=response.status_code,
                    endpoint=path,
                    retryable=response.status_code >= 500 or code in {100001, 11244},
                )
            return payload
        raise QQAPIError("QQ 鉴权失败，请重新连接", endpoint=path, retryable=True)

    async def get_gateway(self) -> str:
        if self.settings.gateway_url:
            return self.settings.gateway_url
        payload = await self._authorized("GET", "/gateway")
        url = str(payload.get("url") or "").strip()
        if not url:
            raise QQAPIError("QQ 网关没有返回可用地址", endpoint="/gateway", retryable=True)
        if url.startswith(("wss://", "ws://")):
            return url
        if url.startswith("https://"):
            return "wss://" + url[len("https://") :]
        raise QQAPIError("QQ 网关返回了无法识别的地址", endpoint="/gateway")

    async def send_text(
        self,
        *,
        target_id: str,
        content: str,
        msg_id: str | None = None,
        msg_seq: int = 1,
    ) -> dict[str, Any]:
        if not target_id:
            raise QQAPIError("缺少 QQ 用户 OpenID，无法发送消息")
        payload: dict[str, Any] = {"content": content, "msg_type": 0}
        if msg_id:
            payload["msg_id"] = msg_id
            payload["msg_seq"] = max(1, int(msg_seq))
        target = quote(target_id, safe="")
        return await self._authorized("POST", f"/v2/users/{target}/messages", json=payload)

    async def send_group_text(
        self,
        *,
        group_id: str,
        content: str,
        msg_id: str | None = None,
        msg_seq: int = 1,
    ) -> dict[str, Any]:
        if not group_id:
            raise QQAPIError("缺少 QQ 群 OpenID，无法发送消息")
        payload: dict[str, Any] = {"content": content, "msg_type": 0}
        if msg_id:
            payload["msg_id"] = msg_id
            payload["msg_seq"] = max(1, int(msg_seq))
        target = quote(group_id, safe="")
        return await self._authorized("POST", f"/v2/groups/{target}/messages", json=payload)
