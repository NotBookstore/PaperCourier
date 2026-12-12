from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from fastapi import (
    Body,
    FastAPI,
    File,
    HTTPException,
    Request,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import __version__
from .auth import AuthError, AuthService
from .bot import BotService
from .config import AppSettings
from .credentials import CredentialStore
from .db import Database
from .files import FileStore, FileStoreError
from .hub import EventHub
from .logbuf import RING, ShortFormatter
from .messenger import Messenger
from .printer import PrinterError, PrinterService
from .qq import QQAPIError
from .qq_service import QQBotService
from .queue import PrintQueueService, QueueError
from .settings_store import SettingsError, SettingsStore

log = logging.getLogger(__name__)
WEB_DIR = Path(__file__).resolve().parent / "web"


class ConnectBody(BaseModel):
    app_id: str = Field(min_length=1, max_length=64)
    app_secret: str = Field(min_length=1, max_length=512)
    intents: int | None = Field(default=None, ge=0, le=(1 << 31) - 1)
    remember: bool = True

    @field_validator("app_id", "app_secret")
    @classmethod
    def strip_secrets(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("不能为空")
        return value


class PasswordBody(BaseModel):
    password: str = Field(min_length=1, max_length=128)
    remember: bool = True


class ChangePasswordBody(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)


class BlacklistBody(BaseModel):
    user_id: str = Field(min_length=1, max_length=80)
    name: str = Field(default="", max_length=80)


def _set_session_cookie(
    response: Response, request: Request, token: str, remember: bool, ttl: int
) -> None:
    response.set_cookie(
        "pc_session",
        token,
        max_age=ttl if remember else None,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        path="/",
    )


def configure_logging(settings: AppSettings) -> None:
    root = logging.getLogger()
    if getattr(root, "_papercourier_configured", False):
        return
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    level = getattr(logging, settings.log_level, logging.INFO)
    root.setLevel(level)

    formatter = ShortFormatter()
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    root.addHandler(console)

    RING.setFormatter(formatter)
    RING.setLevel(level)
    root.addHandler(RING)

    try:
        rotating = RotatingFileHandler(
            settings.log_path, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        rotating.setFormatter(formatter)
        rotating.setLevel(level)
        root.addHandler(rotating)
    except OSError:
        pass

    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    root._papercourier_configured = True  # type: ignore[attr-defined]


def create_app(app_settings: AppSettings | None = None) -> FastAPI:
    settings = app_settings or AppSettings.load()
    settings.ensure_directories()

    db = Database(settings.db_path)
    auth = AuthService(db, settings.auth_path)
    settings_store = SettingsStore(settings.settings_path)
    files = FileStore(settings.files_dir)
    hub = EventHub()
    printer = PrinterService(dry_run=settings.dry_run)
    credentials = CredentialStore(settings.credentials_path)
    messenger = Messenger(db, hub)
    queue = PrintQueueService(db, settings_store, files, printer, hub, messenger)
    bot = BotService(
        db=db,
        files=files,
        queue=queue,
        messenger=messenger,
        settings=settings_store,
        hub=hub,
    )
    qq = QQBotService(settings, hub, bot.handle_event)
    messenger.set_qq(qq)

    async def auto_connect() -> None:
        saved = credentials.load()
        source = "saved"
        app_id = saved.app_id if saved else settings.app_id
        app_secret = saved.app_secret if saved else settings.app_secret
        intents = saved.intents if saved and saved.intents else settings.intents
        if not app_id or not app_secret:
            return
        try:
            await qq.connect(app_id, app_secret, intents=intents, source=source)
        except Exception as exc:
            log.warning("Auto-connect to QQ failed: %s", exc)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        configure_logging(settings)
        db.prune_jobs(100)
        log.info(
            "PaperCourier %s starting on http://%s:%s (data: %s)",
            __version__,
            settings.host,
            settings.port,
            settings.data_dir,
        )
        task: asyncio.Task[None] | None = None
        if settings.auto_connect and (credentials.load() or settings.has_env_credentials):
            task = asyncio.create_task(auto_connect(), name="papercourier-auto-connect")
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
            await queue.shutdown()
            await qq.disconnect(announce=False)
            log.info("PaperCourier stopped")

    app = FastAPI(
        title="PaperCourier",
        version=__version__,
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.db = db
    app.state.auth = auth
    app.state.store = settings_store
    app.state.files = files
    app.state.hub = hub
    app.state.printer = printer
    app.state.queue = queue
    app.state.messenger = messenger
    app.state.qq = qq
    app.state.credentials = credentials

    @app.middleware("http")
    async def no_cache_api(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.middleware("http")
    async def require_web_password(request, call_next):
        path = request.url.path
        if path.startswith("/api/") and not path.startswith("/api/auth/"):
            if not auth.configured():
                return JSONResponse(
                    {"detail": "首次使用，请先设置网页密码"}, status_code=401
                )
            session = auth.resolve(request.cookies.get("pc_session"))
            if session is None:
                return JSONResponse({"detail": "请先登录网页管理台"}, status_code=401)
        return await call_next(request)

    # ------------------------------------------------------------------ pages
    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/favicon.svg", include_in_schema=False)
    async def favicon() -> FileResponse:
        return FileResponse(WEB_DIR / "favicon.svg")

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, bool]:
        return {"ok": True}

    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    # ------------------------------------------------------------------- auth
    @app.get("/api/auth/status")
    async def auth_status(request: Request) -> dict[str, Any]:
        session = auth.resolve(request.cookies.get("pc_session"))
        configured = auth.configured()
        return {
            "configured": configured,
            "authenticated": session is not None,
            "remember": bool(session and session.get("remember")),
            "expires_at": session.get("expires_at") if session else None,
        }

    @app.post("/api/auth/setup")
    async def auth_setup(
        body: PasswordBody, request: Request, response: Response
    ) -> dict[str, Any]:
        if auth.configured():
            raise HTTPException(status_code=400, detail="网页密码已经设置过了")
        try:
            auth.setup(body.password)
        except AuthError as exc:
            raise HTTPException(status_code=400, detail=exc.message) from exc
        token, ttl, expires_at = auth.create_session(body.remember)
        _set_session_cookie(response, request, token, body.remember, ttl)
        return {"ok": True, "remember": body.remember, "expires_at": expires_at}

    @app.post("/api/auth/login")
    async def auth_login(
        body: PasswordBody, request: Request, response: Response
    ) -> dict[str, Any]:
        if not auth.configured():
            raise HTTPException(status_code=400, detail="请先设置网页密码")
        if not auth.verify(body.password):
            await asyncio.sleep(0.4)
            raise HTTPException(status_code=401, detail="密码不正确")
        auth.revoke(request.cookies.get("pc_session"))
        token, ttl, expires_at = auth.create_session(body.remember)
        _set_session_cookie(response, request, token, body.remember, ttl)
        return {"ok": True, "remember": body.remember, "expires_at": expires_at}

    @app.post("/api/auth/logout")
    async def auth_logout(request: Request, response: Response) -> dict[str, Any]:
        auth.revoke(request.cookies.get("pc_session"))
        response.delete_cookie("pc_session", path="/")
        return {"ok": True}

    @app.get("/api/auth/session")
    async def auth_session(request: Request) -> dict[str, Any]:
        session = auth.resolve(request.cookies.get("pc_session"))
        return {
            "configured": auth.configured(),
            "authenticated": session is not None,
            "remember": bool(session and session.get("remember")),
            "expires_at": session.get("expires_at") if session else None,
        }

    @app.post("/api/auth/password")
    async def auth_change_password(
        body: ChangePasswordBody, request: Request, response: Response
    ) -> dict[str, Any]:
        session = auth.resolve(request.cookies.get("pc_session"))
        if session is None:
            raise HTTPException(status_code=401, detail="请先登录网页管理台")
        try:
            auth.change_password(body.current_password, body.new_password)
        except AuthError as exc:
            raise HTTPException(status_code=400, detail=exc.message) from exc
        remember = bool(session.get("remember"))
        token, ttl, expires_at = auth.create_session(remember)
        _set_session_cookie(response, request, token, remember, ttl)
        return {"ok": True, "remember": remember, "expires_at": expires_at}

    # -------------------------------------------------------------- blacklist
    @app.get("/api/blacklist")
    async def blacklist() -> dict[str, Any]:
        return {"items": db.list_blacklist()}

    @app.post("/api/blacklist")
    async def add_blacklist(body: BlacklistBody) -> dict[str, Any]:
        user_id = body.user_id.strip()
        if not user_id:
            raise HTTPException(status_code=400, detail="用户 ID 不能为空")
        return {"item": db.add_blacklist(user_id, body.name.strip())}

    @app.delete("/api/blacklist/{user_id}")
    async def remove_blacklist(user_id: str) -> dict[str, Any]:
        removed = db.remove_blacklist(user_id)
        if not removed:
            raise HTTPException(status_code=404, detail="黑名单中没有这个用户")
        return {"ok": True}

    # ----------------------------------------------------------------- status
    @app.get("/api/status")
    async def status() -> dict[str, Any]:
        pending = queue.pending_view()
        qq_status = qq.status()
        qq_status["online"] = qq.online
        printers = printer.list_printers()
        return {
            "version": __version__,
            "qq": qq_status,
            "printer": {
                "available": printer.available,
                "printers": printers,
                "default": printer.default_printer(),
                "dry_run": bool(settings.dry_run or settings_store.get()["dry_run"]),
            },
            "pending": {"count": pending["count"], "max": pending["max"]},
            "active_job": queue.active_job(),
        }

    @app.get("/api/logs")
    async def logs(limit: int = 200) -> dict[str, Any]:
        return {"items": RING.snapshot(max(1, min(400, limit)))}

    # ----------------------------------------------------------------- pending
    @app.get("/api/pending")
    async def pending() -> dict[str, Any]:
        return queue.pending_view()

    @app.post("/api/pending/upload")
    async def upload(files_in: list[UploadFile] = File(..., alias="files")) -> dict[str, Any]:
        added = 0
        errors: list[str] = []
        for upload_file in files_in:
            name = upload_file.filename or "file"
            mime = upload_file.content_type or ""
            try:
                await queue.add_upload(upload_file, original_name=name, mime=mime)
                added += 1
            except (QueueError, FileStoreError) as exc:
                errors.append(f"{name}：{exc.message}")
            except Exception as exc:
                log.exception("Web upload failed")
                errors.append(f"{name}：上传失败（{type(exc).__name__}）")
        view = queue.pending_view()
        await hub.broadcast("pending.changed", view)
        return {"added": added, "count": view["count"], "errors": errors}

    @app.delete("/api/pending/{file_id}")
    async def delete_pending(file_id: str) -> dict[str, Any]:
        try:
            return await queue.delete_pending(file_id)
        except QueueError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    @app.get("/api/files/pending/{file_id}")
    async def download_pending(file_id: str) -> FileResponse:
        item = db.get_pending(file_id)
        if item is None:
            raise HTTPException(status_code=404, detail="文件不存在")
        path = files.path_for(item["stored_name"])
        if not path.is_file():
            raise HTTPException(status_code=404, detail="文件已被删除")
        return FileResponse(path, filename=item["original_name"])

    # -------------------------------------------------------------------- jobs
    @app.post("/api/print")
    async def print_pending() -> dict[str, Any]:
        try:
            job = await queue.create_job(
                requester_id="web", requester_name="网页", source="web"
            )
        except QueueError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
        queue.launch(job)
        return {"job": job}

    @app.get("/api/jobs")
    async def jobs(limit: int = 30) -> dict[str, Any]:
        return {"jobs": db.list_jobs(limit)}

    @app.post("/api/jobs/{job_id}/retry")
    async def retry_job(job_id: str) -> dict[str, Any]:
        try:
            return await queue.requeue_failed(job_id)
        except QueueError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    @app.post("/api/jobs/{job_id}/cancel")
    async def cancel_job(job_id: str) -> dict[str, Any]:
        try:
            return {"job": await queue.cancel_job(job_id)}
        except QueueError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    @app.get("/api/files/items/{item_id}")
    async def download_item(item_id: str) -> FileResponse:
        item = db.get_item(item_id)
        if item is None:
            raise HTTPException(status_code=404, detail="文件不存在")
        path = files.path_for(item["stored_name"])
        if not path.is_file():
            raise HTTPException(status_code=404, detail="文件已在打印成功后删除")
        return FileResponse(path, filename=item["original_name"])

    # -------------------------------------------------------------------- chats
    @app.get("/api/conversations")
    async def conversations() -> dict[str, Any]:
        return {"items": db.list_conversations()}

    @app.get("/api/conversations/{conversation_id}/messages")
    async def messages(conversation_id: str, limit: int = 300) -> dict[str, Any]:
        return {
            "conversation": db.get_conversation(conversation_id),
            "items": db.get_messages(conversation_id, limit),
        }

    # ----------------------------------------------------------------- settings
    @app.get("/api/settings")
    async def get_settings() -> dict[str, Any]:
        return settings_store.get()

    @app.put("/api/settings")
    async def update_settings(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
        try:
            updated = settings_store.update(payload)
        except SettingsError as exc:
            raise HTTPException(status_code=400, detail=exc.message) from exc
        await hub.broadcast("settings.changed", updated)
        return updated

    @app.get("/api/printers")
    async def printers() -> dict[str, Any]:
        return {
            "available": printer.available,
            "items": printer.list_printers(),
            "default": printer.default_printer(),
            "dry_run": bool(settings.dry_run or settings_store.get()["dry_run"]),
        }

    @app.post("/api/printer/test")
    async def test_print() -> dict[str, Any]:
        info = files.save_bytes(
            "PaperCourier 打印测试\n\n如果你看到这一页，说明打印机配置正确。\n".encode("utf-8"),
            "papercourier-test.txt",
            "text/plain",
        )
        try:
            result = await asyncio.to_thread(
                printer.print_file,
                files.path_for(info["stored_name"]),
                queue.print_options(),
            )
        except PrinterError as exc:
            raise HTTPException(status_code=502, detail=exc.message) from exc
        finally:
            files.delete(info["stored_name"])
        return result

    # --------------------------------------------------------------------- QQ
    @app.get("/api/qq/status")
    async def qq_status() -> dict[str, Any]:
        data = qq.status()
        data["online"] = qq.online
        return data

    @app.post("/api/qq/connect")
    async def qq_connect(body: ConnectBody) -> dict[str, Any]:
        if body.remember:
            credentials.save(
                body.app_id, body.app_secret, body.intents or settings.intents
            )
        try:
            data = await qq.connect(
                body.app_id,
                body.app_secret,
                intents=body.intents or settings.intents,
                source="saved" if body.remember else "runtime",
            )
        except QQAPIError as exc:
            raise HTTPException(status_code=400, detail=exc.message) from exc
        return data

    @app.post("/api/qq/reconnect")
    async def qq_reconnect() -> dict[str, Any]:
        saved = credentials.load()
        app_id = saved.app_id if saved else settings.app_id
        app_secret = saved.app_secret if saved else settings.app_secret
        if not app_id or not app_secret:
            raise HTTPException(status_code=400, detail="没有已保存的 QQ 凭据，请填写 AppID 和 AppSecret")
        try:
            return await qq.connect(
                app_id,
                app_secret,
                intents=(saved.intents if saved and saved.intents else settings.intents),
                source="saved" if saved else "env",
            )
        except QQAPIError as exc:
            raise HTTPException(status_code=400, detail=exc.message) from exc

    @app.post("/api/qq/disconnect")
    async def qq_disconnect() -> dict[str, Any]:
        await qq.disconnect()
        return qq.status()

    @app.delete("/api/qq/credentials")
    async def qq_forget() -> dict[str, Any]:
        credentials.clear()
        return {"ok": True}

    # ------------------------------------------------------------------ socket
    @app.websocket("/ws")
    async def websocket(websocket: WebSocket) -> None:
        if not auth.configured() or auth.resolve(
            websocket.cookies.get("pc_session")
        ) is None:
            await websocket.close(code=4401)
            return
        await hub.connect(websocket)
        try:
            await hub.send(
                websocket,
                "hello",
                {"version": __version__, "qq": qq.status()},
            )
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        except Exception:
            log.debug("WebSocket closed unexpectedly", exc_info=True)
        finally:
            await hub.disconnect(websocket)

    return app


app = create_app()
