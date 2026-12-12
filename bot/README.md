# PaperCourier 开发文档

面向二次开发和贡献者。安装、Docker、QQ 接入、CUPS 配置和聊天命令请看仓库根目录的 [README](../README.md)。

## 技术栈

- 后端：Python 3.11+、FastAPI、uvicorn
- 存储：SQLite（标准库 `sqlite3`）、本地文件目录
- 前端：原生 HTML/CSS/JS，无构建步骤
- 实时推送：WebSocket（`/ws`）
- 打印：CUPS `lp` / `lpstat`
- QQ：官方 Bot API，WebSocket Gateway + 被动回复

## 目录结构

```text
bot/
├─ app/
│  ├─ main.py            FastAPI 路由、WebSocket、静态文件
│  ├─ config.py          .env 读取与运行配置
│  ├─ db.py              SQLite schema、迁移、队列/任务/消息读写
│  ├─ bot.py             QQ 事件解析、命令处理、附件入库
│  ├─ queue.py           共享预打印队列、串行打印 worker、失败重入
│  ├─ printer.py         lp/lpstat 封装与参数构造
│  ├─ files.py           安全文件名、保存、大小限制
│  ├─ qq.py              QQ HTTP API 客户端
│  ├─ qq_service.py      QQ WebSocket Gateway、重连、Token 刷新
│  ├─ messenger.py       消息持久化、被动回复/主动消息
│  ├─ settings_store.py  可热改设置与校验
│  ├─ credentials.py     QQ 凭据存储（0600）
│  ├─ hub.py             WebSocket 事件广播
│  └─ web/               管理台前端
├─ tests/                pytest
├─ data/                 开发运行数据（gitignore）
├─ run.py                启动入口
├─ requirements*.txt
├─ pytest.ini
└─ start.sh / start.bat
```

## 架构要点

### 启动

`run.py` 调用 `AppSettings.load()` 读取 `bot/.env` 和真实环境变量，然后由 uvicorn 加载 `app.main:app`。`create_app()` 负责组装数据库、设置、文件存储、打印服务、QQ 服务和后台任务，并在 shutdown 时停止 QQ 连接与打印 worker。

### QQ 消息

`qq_service.py` 维持 Gateway WebSocket 连接，收到事件后交给 `bot.BotService`：

1. 按事件 ID 去重，写入 `messages`。
2. 下载 `attachments` 到 `data/files/`，写入预打印列表。
3. 解析命令：列表、删除、打印、帮助。
4. 通过 `messenger` 回复，被动回复失败时退化为主动消息。

### 打印

`queue.py` 是唯一的打印入口：

- `create_job()` 在数据库事务中把 `pending_files` 整体移动到 `print_jobs` / `print_items`，并清空预打印列表。
- 同一时间只允许一个活动任务；`launch()` 启动后台 worker。
- worker 逐个调用 `PrinterService.print_file()`，每个文件完成后更新计数并私聊汇报。
- 成功的文件立即删除；失败的文件保留，任务结束后可通过 `requeue_failed()` 重新加入预打印列表。
- 服务启动时，未完成的任务会被标记为 `interrupted`，相关文件可重新入队。

### 数据库

主要表：

| 表 | 说明 |
| --- | --- |
| `pending_files` | 共享预打印列表，按加入顺序排序 |
| `print_jobs` | 一次打印任务，含状态、成功/失败计数、设置快照 |
| `print_items` | 任务中的每个文件、状态和错误 |
| `conversations` | 私聊会话、被动回复上下文 |
| `messages` | 双方消息、附件、发送状态 |

`db.py` 在启动时执行幂等迁移，新增字段会自动补列。

### 前端

`app/web/` 为纯静态文件：

- `index.html` 四个视图：概览、会话、打印记录、设置。
- `app.js` 通过 `/api/*` 拉取数据，`/ws` 接收 `pending.changed`、`jobs.changed`、`message.created`、`settings.changed`、`qq.status`。
- 支持 `#overview`、`#chats`、`#jobs`、`#settings` 直接打开对应视图。
- 没有前端构建，修改后刷新即可。

## HTTP API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/status` | QQ、打印机、队列、当前任务状态 |
| GET | `/api/pending` | 预打印列表 |
| POST | `/api/pending/upload` | 网页上传（multipart 字段名 `files`） |
| DELETE | `/api/pending/{id}` | 删除预打印文件 |
| POST | `/api/print` | 打印整个预打印列表 |
| GET | `/api/jobs` | 打印记录 |
| POST | `/api/jobs/{id}/retry` | 失败文件重新加入预打印列表 |
| GET | `/api/conversations` | 所有私聊会话 |
| GET | `/api/conversations/{id}/messages` | 某个会话的消息 |
| GET/PUT | `/api/settings` | 读取/更新设置（PUT 支持部分字段） |
| GET | `/api/printers` | CUPS 打印机列表与默认打印机 |
| POST | `/api/printer/test` | 打印测试页 |
| POST | `/api/qq/connect` | 保存并连接 QQ |
| POST | `/api/qq/reconnect` | 使用已保存凭据重连 |
| POST | `/api/qq/disconnect` | 断开 QQ |
| DELETE | `/api/qq/credentials` | 清除本机保存的 QQ 凭据 |

启动后可访问 `/api/docs` 查看交互式文档。

## 本地开发

```bash
cd bot
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python run.py
```

测试：

```bash
.venv/bin/python -m pytest -q
```

测试使用 fake printer / fake QQ，不依赖真实打印机和 QQ 凭据。覆盖队列上限、消息去重、成功删除、失败重入、关键词解析、设置校验和 Web API。

## bot/ 与 bot-live/

仓库根目录的两份代码：

| 目录 | 用途 | 版本库 |
| --- | --- | --- |
| `bot/` | 干净源码，开发与测试 | 是 |
| `bot-live/` | 实际运行副本，保存真实 `.env`、`data/`、`.venv` | 否 |

同步代码（保留生产配置和数据）：

```bash
./tools/sync-to-live.sh          # Windows: tools\sync-to-live.bat
```

这是维护者自用的工作流，普通部署不需要。

## 贡献

- 保持原生前端、无构建依赖。
- 新增行为请补 pytest；涉及前端时至少手动走一遍四个视图。
- 提交前运行 `python -m pytest -q`。
- CI 会在 Python 3.11 / 3.12 / 3.13 上跑测试，并构建 Docker 镜像。
