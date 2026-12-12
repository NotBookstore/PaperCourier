# PaperCourier

用 QQ 官方机器人把私聊里的文件直接送到打印机。技术栈与 zako-bot 一致：**Python + FastAPI + 原生网页前端 + SQLite**，界面扁平、轻量、默认向局域网开放。

用户在 QQ 私聊里发文件或图片，PaperCourier 会把它们加入一个**所有用户共享的预打印列表**；发送`打印`后，列表里的文件进入打印任务，通过默认打印机逐个打印，并逐条汇报成功或失败。网页端可以查看所有用户的对话、管理预打印列表、上传/删除文件、切换打印机、修改打印设置和聊天关键词。

## 目录与部署

仓库里有两份代码，和 zako-bot 的组织方式一致：

| 目录 | 用途 | 是否进版本库 |
| --- | --- | --- |
| `bot/` | 干净源码，开发、测试都在这里 | 是 |
| `bot-live/` | 用户实际使用的副本，保存真实 `.env`、`data/` 和 `.venv` | 否（已在 `.gitignore`） |

改完 `bot/` 里的代码后，在仓库根目录同步到生产副本：

```bash
./tools/sync-to-live.sh          # Windows: tools\sync-to-live.bat
```

同步只覆盖代码，不会改动 `bot-live/.env`、`bot-live/data/` 和 `bot-live/.venv`。

生产启动：

```bash
cd bot-live
./.venv/bin/python run.py        # Windows: .venv\Scripts\python.exe run.py
```

## 功能

- **QQ 私聊收文件**：接收 `C2C_MESSAGE_CREATE` 事件，下载 `attachments` 里的文件/图片。
- **共享预打印列表**：所有用户共用一个列表，数量上限可配置（默认 20 个）。
- **聊天命令**：查看列表、按序号删除、打印全部、帮助。
- **逐文件汇报**：每成功打印一个文件，私聊回复「已成功打印第 a/b 个文件：文件名」；失败也立即汇报。
- **打印后清理**：打印成功的文件立即从服务器删除；失败的文件保留，可在网页重新加入列表。
- **网页管理台**：
  - 概览：队列数量、默认打印机、QQ 状态、当前任务进度。
  - 会话：查看所有用户的私聊记录。
  - 打印记录：每次任务的文件明细、成功/失败、重新加入失败文件。
  - 设置：QQ 接入、默认打印机、纸张/份数/方向/双面/颜色、文件上限、关键词。
- **CUPS 打印**：通过 `lp` 提交任务，`lpstat` 检测打印机并等待任务完成。
- **WebSocket 实时刷新**：网页无需轮询即可看到新消息和打印进度。
- **演练模式**：`PAPERCOURIER_DRY_RUN=true` 时不调用打印机，便于在没有打印机的机器上调试。

## 聊天命令

默认关键词如下，均可在网页「设置 → 列表与关键词」修改。

| 用户发送 | 机器人行为 |
| --- | --- |
| 文件 / 图片 | 下载并加入预打印列表，回复「预打印列表里面有 n 个文件」 |
| `查看预打印列表` / `预打印列表` / `列表` | 按加入顺序列出全部文件，每个文件名前带序号 |
| `删除 3` | 删除第 3 个文件，并回复剩余数量；支持 `删除3`、`删第 3 个` |
| `打印` | 把预打印列表整体转为打印任务，并逐条汇报结果 |
| `帮助` | 输出使用说明 |

删除命令的数字对应「查看预打印列表」里的序号。

## 目录结构

```text
PaperCourier/
├─ bot/                  干净源码（本文件所在目录）
│  ├─ app/
│  │  ├─ main.py         FastAPI 路由、WebSocket、静态页面
│  │  ├─ config.py       .env / 运行环境配置
│  │  ├─ db.py           SQLite：会话、消息、预打印列表、打印任务
│  │  ├─ bot.py          QQ 私聊消息与命令处理
│  │  ├─ queue.py        共享预打印队列与串行打印 worker
│  │  ├─ printer.py      CUPS lp/lpstat 封装
│  │  ├─ files.py        文件保存、下载、大小限制
│  │  ├─ qq.py           QQ 开放接口客户端
│  │  ├─ qq_service.py   QQ WebSocket Gateway 接入
│  │  ├─ messenger.py    消息持久化 + 被动回复/主动消息
│  │  ├─ settings_store.py 可热改的打印/关键词设置
│  │  ├─ credentials.py  QQ 凭据（0600 文件）
│  │  └─ web/            原生 HTML/CSS/JS 管理台
│  ├─ tests/             pytest 单元与接口测试
│  ├─ data/              开发时的运行时数据（gitignore）
│  ├─ run.py
│  ├─ requirements.txt
│  ├─ .env.example
│  └─ start.sh / start.bat
├─ bot-live/             生产副本：真实 .env、data、.venv（gitignore）
├─ tools/                同步脚本
└─ README.md             工作区说明
```

## 安装

要求 **Python 3.11+**，以及 CUPS 的 `lp` / `lpstat` 命令。

### Debian / Ubuntu

```bash
sudo apt update
sudo apt install -y cups cups-client cups-filters
# 确认能看到打印机
lpstat -p -d
```

### 启动 PaperCourier

开发／测试用 `bot/`；日常运行建议用 `bot-live/`（见上文「目录与部署」）。

```bash
cd bot
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

cp .env.example .env
# 编辑 .env，至少填写 QQ_APP_ID / QQ_APP_SECRET

.venv/bin/python run.py
```

或者：

```bash
./start.sh
```

Windows：

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
copy .env.example .env
.\.venv\Scripts\python run.py
```

启动后打开：

```text
http://127.0.0.1:8790
局域网设备：http://<本机 IP>:8790
```

默认监听 `0.0.0.0:8790`。只允许本机访问时，把 `.env` 里的 `PAPERCOURIER_HOST` 改成 `127.0.0.1`。

## 接入 QQ 机器人

1. 打开 [QQ 开放平台](https://q.qq.com/)，创建机器人应用。
2. 在「开发设置」里拿到 **AppID** 和 **AppSecret**。
3. 在「事件订阅」中启用私聊消息事件 `C2C_MESSAGE_CREATE`。
4. Intents 使用 `1 << 25`，即 `33554432`（`GROUP_AND_C2C_EVENT`）。
5. 确保机器人有私聊消息权限；开发阶段通常需要在沙箱环境中测试。
6. 把凭据填进 `.env`，或者直接在网页「设置 → QQ 接入」里填写并保存。

机器人上线后，用 QQ 私聊它发送文件即可。默认只处理私聊，不处理群聊。

> QQ 官方接口的附件地址可能有时效性。PaperCourier 在收到消息后立即下载并保存到本地，因此后续打印不依赖 QQ 链接。

## 配置打印机

1. 先在系统里安装并配置 CUPS 打印机：

   ```bash
   lpstat -p -d
   ```

2. 打开网页「设置 → 打印机」，点「重新检测打印机」。
3. 在「默认打印机」里选择打印机；如果系统已有默认打印机，也可以保留「使用系统默认」。
4. 调整份数、纸张、方向、双面、颜色、超时等设置。
5. 点「打印测试页」验证。

PaperCourier 调用的是：

```bash
lp -d <打印机> -n <份数> -o media=A4 ... <文件>
```

实际能否打印某种格式取决于 CUPS 的 filter：

- PDF、PNG/JPEG 等图片、纯文本通常最可靠。
- Office 文件（docx/xlsx/pptx）默认不一定有 filter。建议发送前在客户端导出 PDF。
- 图片默认会加 `fit-to-page`，避免超出纸张。

### 演练模式

没有打印机或只想测试流程时：

```env
PAPERCOURIER_DRY_RUN=true
```

或在网页「设置 → 打印机」勾选「演练模式」。此时不会真的出纸，但队列、通知、网页进度都会正常走完。

## 打印任务生命周期

1. 用户发送文件 → 下载到 `data/files/` → 写入 `pending_files`。
2. 用户发送`打印`：
   - 在一个数据库事务中把预打印列表整体移动到打印任务和任务明细；
   - 预打印列表清空；
   - 后台 worker 按加入顺序逐个打印。
3. 每打印成功一个文件：
   - 删除该文件；
   - 私聊汇报「已成功打印第 a/b 个文件：文件名」；
   - 网页进度实时更新。
4. 失败：
   - 文件保留；
   - 私聊汇报失败原因；
   - 任务结束后可在「打印记录」里点「失败文件重新加入列表」重试。
5. 同一时间只允许一个打印任务。任务进行中再发送`打印`会提示等待。
6. 服务重启时，中断的任务会被标记为「已中断」，未完成的文件可重新加入列表。

## 网页界面

- **概览**：预打印数量 / 上限、默认打印机、QQ 状态、当前任务进度；支持拖拽上传和逐项删除。
- **会话**：左侧所有私聊用户，右侧完整消息记录，包含文件附件标记和发送失败原因。
- **打印记录**：任务级进度、每个文件的状态和错误、失败文件重新入队。
- **设置**：
  - QQ 接入与凭据保存；
  - 打印机与打印参数；
  - 预打印列表数量上限、单文件大小上限；
  - 查看/删除/打印/帮助四组关键词，逗号分隔。

网页通过 `/ws` 接收：

- `pending.changed`
- `jobs.changed`
- `message.created`
- `settings.changed`
- `qq.status`

## 主要配置

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `QQ_APP_ID` | 空 | QQ 机器人 AppID |
| `QQ_APP_SECRET` | 空 | QQ 机器人 AppSecret |
| `QQ_INTENTS` | `33554432` | 事件订阅位，私聊用 `1 << 25` |
| `QQ_AUTO_CONNECT` | `true` | 启动时自动连接已保存/`.env` 凭据 |
| `PAPERCOURIER_HOST` | `0.0.0.0` | 监听地址 |
| `PAPERCOURIER_PORT` | `8790` | 端口 |
| `PAPERCOURIER_DRY_RUN` | `false` | 演练模式 |
| `PAPERCOURIER_DATA_DIR` | `./data` | 数据目录 |
| `PAPERCOURIER_LOG_LEVEL` | `INFO` | 日志级别 |

网页里可热改的设置保存在 `data/settings.json`：

- `max_files`：共享列表上限（1–200）
- `max_file_mb`：单文件大小上限（1–500 MB）
- `printer_name`、`copies`、`paper_size`、`orientation`、`duplex`、`color_mode`
- `fit_to_page`、`wait_for_completion`、`print_timeout`
- `dry_run`
- `keywords.list` / `keywords.delete` / `keywords.print` / `keywords.help`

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

交互式文档：`http://127.0.0.1:8790/api/docs`

## 开发与测试

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
```

测试覆盖：

- 共享列表上限、顺序、删除；
- 消息去重与被动回复序号；
- 打印成功删除文件、逐条通知；
- 打印失败保留文件、失败重入；
- 关键词解析、设置校验；
- 网页上传、打印、下载、设置接口。

## 安全说明

PaperCourier 默认**没有网页登录**，并监听 `0.0.0.0`，方便局域网使用。请只在可信网络里运行，或：

- 把 `PAPERCOURIER_HOST` 改成 `127.0.0.1`，通过带认证的反向代理暴露；
- 用防火墙限制 8790 端口的来源；
- 不要把服务直接暴露到公网。

QQ AppSecret 保存在 `data/credentials.json`，文件权限为 `0600`；浏览器不会拿到已保存的 Secret。上传的原始文件在打印成功后会删除，失败文件会保留以便重试。

## 常见问题

**网页显示「未检测到 CUPS」**
安装 `cups-client`，并确认 `which lp lpstat` 有输出。

**有打印机但默认打印机为空**
在网页「设置 → 打印机」里手动选择打印机，或执行 `lpoptions -d <打印机>` 设置系统默认。

**QQ 显示在线但私聊没反应**
检查事件订阅是否包含 `C2C_MESSAGE_CREATE`、Intents 是否为 `33554432`、机器人是否有私聊权限，以及是否在沙箱/正式环境对应范围内测试。

**打印失败“没有 filter”**
该文件格式缺少 CUPS filter。把 Office 文件转成 PDF，或安装对应的转换 filter。

**打印后没有删文件**
只有成功打印的文件会删除；失败文件会保留，并出现在打印记录里。

**列表满了**
默认上限 20 个，所有用户共享。先执行`打印`，或在网页删除/打印不需要的文件。
