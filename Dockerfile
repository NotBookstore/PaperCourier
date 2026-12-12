FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# lp / lpstat 由 cups-client 提供；真正的打印机由宿主机 CUPS 管理。
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates cups-client \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY bot/requirements.txt /app/requirements.txt
RUN pip install -r /app/requirements.txt

COPY bot/ /app/

RUN mkdir -p /app/data
VOLUME ["/app/data"]

EXPOSE 8790

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8790/api/status', timeout=4)"

CMD ["python", "run.py"]
