from __future__ import annotations

import socket

import uvicorn

from app.config import AppSettings


def _lan_address() -> str:
    """Best-effort primary LAN IPv4 for the startup banner (no packets sent)."""

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "<本机 IP>"
    finally:
        sock.close()


def main() -> None:
    settings = AppSettings.load()
    print(flush=True)
    print("  PaperCourier · QQ 打印收发台", flush=True)
    print(f"  本机    http://127.0.0.1:{settings.port}", flush=True)
    if settings.host in {"0.0.0.0", "::"}:
        print(f"  局域网  http://{_lan_address()}:{settings.port}", flush=True)
    print(f"  数据    {settings.data_dir}", flush=True)
    print(flush=True)
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
        reload=False,
    )


if __name__ == "__main__":
    main()
