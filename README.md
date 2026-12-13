# PaperCourier

把 QQ 里的文件直接送到打印机。

[![license](https://img.shields.io/github/license/NotBookstore/PaperCourier)](LICENSE)
[![python](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/)

用户在 QQ 私聊或群聊里发文件或图片，PaperCourier 把它们加入一个**所有用户共享的预打印列表**；发送`打印`后，通过 CUPS 默认打印机逐份打印，并逐条汇报成功或失败。附带一个带密码保护、可长期记住登录的局域网 Web 管理台。

技术栈：**Python + FastAPI + 原生 HTML/CSS/JS + SQLite**。无需前端构建，单个 Python 进程即可运行。

## 界面

| 概览 | 打印记录 |
| --- | --- |
| ![概览](docs/screenshots/overview.png) | ![打印记录](docs/screenshots/jobs.png) |

![会话](docs/screenshots/chats.png)

![设置](docs/screenshots/settings.png)

## 功能

- **私聊 + 群聊收文件**：订阅 `C2C_MESSAGE_CREATE`、`GROUP_AT_MESSAGE_CREATE` 和全量群消息 `GROUP_MESSAGE_CREATE`，自动下载附件到本地。
- **共享列表**：所有用户共用一个预打印列表，数量上限默认 20，可配置。
- **聊天命令**：查看列表、按序号删除、打印全部、帮助；群聊支持 @机器人 和「接收全部消息」两种模式。
- **自由权限模式**：私聊和群聊都能单独选择黑名单或白名单；黑名单始终优先。
- **群聊全量消息**：开启 QQ 的「获取群内全部消息」后，发文件、发关键词都无需 @机器人；网页会提示正确的群权限组合。
- **逐文件汇报**：每打印成功一个文件立即通知；失败、超时、取消和任务异常也会通知发起人（群聊发起则发到群里）。
- **打印结果核验**：等待 CUPS 任务真正完成，缺纸、卡纸、取消不会再被误报为「已成功打印」。
- **任务取消**：网页可随时取消正在打印的任务，同时取消 CUPS 队列里的任务。
- **打印后清理**：成功文件立刻从服务器删除；失败或取消的文件保留，可一键重新入队。
- **Web 管理台**：带密码登录、记住此设备；查看会话、待打印文件、打印记录；上传/删除文件；切换打印机；修改参数、关键词、私聊/群聊黑白名单；设置自动保存。
- **实时刷新**：WebSocket 推送队列、打印进度、消息和 QQ 状态。
- **演练模式**：没有打印机时也能完整体验流程。
- **Docker / systemd 部署**：一条命令启动，数据目录可持久化。

## 工作原理

```text
QQ 私聊 / 群聊文件、图片
        │  QQ 官方 Bot WebSocket（事件先入有界队列）
        ▼
下载到 data/files/  →  共享预打印列表（所有用户共用）
        │  发送「打印」
        ▼
串行打印任务  →  CUPS lp  →  默认打印机
        │  lpstat 核验 job-completed-successfully
        ├─ 成功：删除文件 + 回复「已成功打印第 a/b 个文件」
        ├─ 失败/超时/取消：保留文件 + 通知原因，可重新加入列表
        └─ 网页可随时取消任务，并同步 cancel CUPS 任务
```

## 部署

### 方式一：Docker Compose（推荐）

要求：Docker、Docker Compose，以及一台可以被容器访问的 CUPS 服务器（可以是宿主机）。

```bash
git clone https://github.com/NotBookstore/PaperCourier.git
cd PaperCourier

cp .env.example .env
# 编辑 .env：填写 QQ_APP_ID / QQ_APP_SECRET
# 没有打印机时可以先设 PAPERCOURIER_DRY_RUN=true

docker compose up -d --build
docker compose logs -f
```

打开 `http://<服务器 IP>:8790`。数据保存在 `data/`，删除容器不会丢。

容器里的 `lp` 通过 `CUPS_SERVER` 连接 CUPS，默认是 `host.docker.internal:631`。如果打印测试页提示找不到打印机，需要让宿主机的 CUPS 接受来自容器的连接：

```conf
# /etc/cups/cupsd.conf
Listen 0.0.0.0:631
<Location />
  Allow @LOCAL
</Location>
```

然后 `sudo systemctl restart cups`。Linux 下也可以改用 host 网络（编辑 `docker-compose.yml`：删除 `ports`，添加 `network_mode: host`，并设置 `CUPS_SERVER=localhost:631`）。

### 方式二：Linux / macOS 直接运行

要求：Python 3.11+、CUPS 的 `lp` / `lpstat`。

```bash
git clone https://github.com/NotBookstore/PaperCourier.git
cd PaperCourier

./scripts/install.sh          # 创建 .venv、安装依赖、生成 .env
# 编辑 .env：填写 QQ_APP_ID / QQ_APP_SECRET

./start.sh
```

打开 `http://127.0.0.1:8790`，局域网设备打开 `http://<本机 IP>:8790`。

#### 开机自启（systemd）

```bash
sudo useradd --system --home /opt/papercourier --shell /usr/sbin/nologin papercourier
sudo git clone https://github.com/NotBookstore/PaperCourier.git /opt/papercourier
sudo chown -R papercourier:papercourier /opt/papercourier
sudo -u papercourier /opt/papercourier/scripts/install.sh

sudo cp /opt/papercourier/deploy/papercourier.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now papercourier
journalctl -u papercourier -f
```

如果打印机需要额外权限，把服务用户加入 `lp` 组：`sudo usermod -aG lp papercourier`。

### 方式三：Windows

```powershell
git clone https://github.com/NotBookstore/PaperCourier.git
cd PaperCourier
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
# 编辑 .env
start.bat
```

Windows 本身没有 `lp` / `lpstat`，Web 管理和 QQ 收发可以运行，但实际打印建议部署在 Linux/macOS 或通过可访问的 CUPS 服务器完成。

## 接入 QQ 机器人

1. 打开 [QQ 开放平台](https://q.qq.com/)，创建机器人应用。
2. 在「开发设置」中获取 **AppID** 和 **AppSecret**。
3. 在「事件订阅」启用私聊事件 `C2C_MESSAGE_CREATE`；需要群聊时同时启用 `GROUP_AT_MESSAGE_CREATE` 和群全量消息 `GROUP_MESSAGE_CREATE`。
4. Intents 使用 `1 << 25`，即 `33554432`（`GROUP_AND_C2C_EVENT`）。
5. 确保机器人有私聊和群聊权限。开发阶段通常需要在沙箱环境中测试，正式上线前确认机器人已发布。
6. 把凭据填进 `.env`，也可以启动后在网页「设置 → QQ 接入」里填写。

> **群聊必须同时满足 QQ 客户端里的两个权限**：在手机 QQ 打开群 → 点机器人头像 → 设置，把「机器人可获取的群聊消息范围」设为**获取群内全部消息**，并打开**允许机器人主动在群聊内发言**。只有「接收全部消息 + 主动发言」这一组合能稳定接收群文件、关键词并正常回复。仅 @ 模式可能收不到文件，关闭主动发言时群回复也可能发送失败。

PaperCourier 使用 WebSocket 长连接接收事件，不需要公网回调地址。附件会在收到消息后立即下载到本地，因此后续打印不依赖 QQ 的临时链接。

## 配置打印机

1. 安装并配置 CUPS：

   ```bash
   sudo apt update
   sudo apt install -y cups cups-client cups-filters
   lpstat -p -d        # 确认能看到打印机
   ```

2. 在网页「设置 → 打印机」点「重新检测打印机」。
3. 选择默认打印机。也可以保留「使用系统默认」，或执行 `lpoptions -d <打印机名>` 设置系统默认。
4. 调整份数、纸张、方向、双面、颜色等参数，点「打印测试页」验证。

PaperCourier 调用的是：

```bash
lp -d <打印机> -n <份数> -o media=A4 -o fit-to-page <文件>
```

实际支持哪些格式取决于 CUPS filter：

- PDF、PNG/JPEG、纯文本通常最可靠。
- Office 文件（docx/xlsx/pptx）默认不一定有 filter，建议在发送前导出 PDF。
- 图片默认加 `fit-to-page`，避免超出纸张。

没有打印机时，在 `.env` 或网页设置中开启演练模式：

```env
PAPERCOURIER_DRY_RUN=true
```

## 聊天命令

默认关键词如下，均可在网页「设置 → 列表与关键词」修改。

| 用户发送 | 机器人行为 |
| --- | --- |
| 文件 / 图片 | 下载并加入预打印列表，回复「预打印列表里面有 n 个文件」 |
| `查看预打印列表` / `预打印列表` / `列表` | 按加入顺序列出全部文件，每个文件名前带序号 |
| `删除 3` | 删除第 3 个文件，并回复剩余数量；支持 `删除3`、`删第 3 个` |
| `打印` | 把预打印列表整体转为打印任务，并逐条汇报结果 |
| `帮助` | 输出使用说明 |

序号对应「查看预打印列表」中的顺序。

群聊默认关闭，需在网页「设置 → QQ 群聊」开启。开启后可以选择黑名单或白名单模式：白名单模式只响应名单中的成员，黑名单模式响应除黑名单外的所有群成员；名单为空时白名单模式不会响应任何群命令。被加入黑名单的用户（私聊或群成员）始终不会得到回复，也不会操作列表。

群聊有两种接收方式：

- **全量模式（推荐）**：QQ 群设置「获取群内全部消息」+「允许主动发言」，直接发文件或关键词即可，无需 @机器人。
- **仅 @ 模式**：群设置「仅获取 @机器人 的消息」，此时仍需 @机器人 再发命令；文件消息无法携带 @，所以建议使用全量模式。

群成员的 OpenID 会显示在网页「会话」的消息记录里，右侧有复制按钮，可直接粘贴到白名单。私聊也可以选择黑名单或白名单模式。

## Web 管理台

- **概览**：队列数量 / 上限、默认打印机、QQ 状态、当前任务进度；拖拽上传、逐项删除、取消打印。
- **会话**：所有私聊和群聊记录，包含附件标记、发送失败原因；可一键把私聊用户加入黑名单。
- **打印记录**：每次任务的逐文件状态、错误信息；失败或取消的文件可重新加入列表。
- **设置**：QQ 接入、打印机与打印参数、文件数量/大小上限、四组聊天关键词、私聊/群聊黑白名单、黑名单、网页密码。所有普通设置修改后自动保存。

默认监听 `0.0.0.0:8790`，同一局域网内的手机、平板、其他电脑都可以访问。

> **首次打开网页会要求设置密码**，之后用密码登录；勾选「记住此设备」可一年免登录。仍建议只把服务暴露在可信局域网内。

## 配置项

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `QQ_APP_ID` | 空 | QQ 机器人 AppID |
| `QQ_APP_SECRET` | 空 | QQ 机器人 AppSecret |
| `QQ_INTENTS` | `33554432` | 事件订阅位，私聊 + 群聊用 `1 << 25` |
| `QQ_AUTO_CONNECT` | `true` | 启动时自动连接已保存或 `.env` 中的凭据 |
| `PAPERCOURIER_HOST` | `0.0.0.0` | 监听地址；只允许本机时改成 `127.0.0.1` |
| `PAPERCOURIER_PORT` | `8790` | 端口 |
| `PAPERCOURIER_DRY_RUN` | `false` | 演练模式，不实际调用打印机 |
| `PAPERCOURIER_DATA_DIR` | `./data` | 数据目录 |
| `PAPERCOURIER_LOG_LEVEL` | `INFO` | `DEBUG` / `INFO` / `WARNING` / `ERROR` |
| `CUPS_SERVER` | 空 | Docker 部署时指向 CUPS 服务器，如 `host.docker.internal:631` |

网页里可热改的设置保存在 `data/settings.json`：打印机名、份数、纸张、方向、双面、颜色、缩放、超时、列表上限、单文件大小上限、演练模式、私聊/群聊权限模式与名单、黑名单、关键词。网页密码保存在 `data/auth.json`（权限 `0600`），登录会话保存在数据库中。

## 数据与备份

```text
data/
├─ papercourier.db      会话、消息、预打印列表、打印任务、黑名单、网页登录会话
├─ files/               待打印文件和失败/取消文件
├─ credentials.json     QQ 凭据（0600）
├─ auth.json            网页密码哈希（0600）
├─ settings.json        网页里修改的设置
└─ papercourier.log     运行日志
```

备份整个 `data/` 即可迁移。成功打印的文件会被立即删除，失败或取消的文件会保留以便重试。Docker 部署时同样挂载到 `./data`。

## 更新

```bash
git pull
```

- 直接运行：重启 `./start.sh` 或 `systemctl restart papercourier`。
- Docker：`docker compose up -d --build`。

数据库 schema 会在启动时自动迁移，`data/` 不需要重建。

## 项目结构

```text
PaperCourier/
├─ app/
│  ├─ main.py            FastAPI 路由、WebSocket、静态页面
│  ├─ config.py          .env / 运行环境配置
│  ├─ db.py              SQLite：会话、消息、预打印列表、打印任务、黑名单
│  ├─ auth.py            网页密码哈希、登录会话与「记住此设备」
│  ├─ bot.py             QQ 私聊/群聊消息、全量群消息、权限与命令处理
│  ├─ queue.py           共享预打印队列、串行打印 worker、取消与重新入队
│  ├─ printer.py         CUPS lp/lpstat/cancel 封装与打印结果核验
│  ├─ files.py           文件保存、下载、大小限制
│  ├─ qq.py              QQ 开放接口客户端（私聊 + 群聊）
│  ├─ qq_service.py      QQ WebSocket Gateway 接入与事件队列
│  ├─ messenger.py       消息持久化 + 被动回复/主动消息（私聊 + 群聊）
│  ├─ settings_store.py  可热改的打印/关键词/黑白名单设置
│  ├─ credentials.py     QQ 凭据（0600 文件）
│  └─ web/               原生 HTML/CSS/JS 管理台
├─ tests/                pytest 单元与接口测试
├─ data/                 运行时数据（gitignore）
├─ scripts/              安装脚本
├─ deploy/               systemd 服务模板
├─ docs/screenshots/     README 截图
├─ run.py
├─ requirements*.txt
├─ Dockerfile
├─ docker-compose.yml
└─ start.sh / start.bat
```

## 开发与测试

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
```

测试使用 fake printer / fake QQ，不依赖真实打印机和 QQ 凭据，覆盖队列上限、消息去重、成功删除、失败重入、关键词解析、设置校验、Web API、网页登录、群聊权限、黑名单、任务取消和 CUPS 终态核验。

前端在 `app/web/`，无构建步骤，修改后刷新页面即可。

## 安全说明

PaperCourier 首次打开网页时会要求设置密码，之后的 API、文件下载和 WebSocket 都需要登录。登录可选「记住此设备」，令牌以 HttpOnly Cookie 保存一年。仍然建议：

- 只在可信局域网内运行；
- 或用防火墙限制 8790 端口的来源；
- 需要公网访问时，把 `PAPERCOURIER_HOST` 改成 `127.0.0.1`，通过 HTTPS 反向代理暴露；
- 不要把 8790 端口直接暴露到公网。

QQ AppSecret 只保存在本机 `data/credentials.json`（权限 `0600`），浏览器不会拿到已保存的 Secret。网页密码只保存 scrypt 哈希（`data/auth.json`，权限 `0600`），登录令牌只保存 SHA-256 摘要。上传文件在成功打印后会删除，失败或取消的文件会保留。

## 常见问题

**网页显示「未检测到 CUPS」**
安装 `cups-client`，确认 `which lp lpstat` 有输出。

**有打印机但默认打印机为空**
在网页「设置 → 打印机」手动选择，或执行 `lpoptions -d <打印机>` 设置系统默认。

**Docker 里打印测试页失败**
确认宿主机 CUPS 正在运行、监听 631 端口并允许容器访问；检查 `docker compose config` 里的 `CUPS_SERVER`。也可以先设 `PAPERCOURIER_DRY_RUN=true` 验证其余流程。

**QQ 显示在线但私聊没反应**
检查事件订阅是否包含 `C2C_MESSAGE_CREATE`、Intents 是否为 `33554432`、机器人是否有私聊权限，以及是否在沙箱/正式环境对应范围内测试。

**群里 @机器人 没反应**
依次检查：网页「设置 → QQ 群聊」是否开启；白名单模式下列表是否包含该成员 OpenID；该用户是否在黑名单；QQ 群设置是否允许机器人主动发言。只允许「仅获取 @机器人 的消息」时，必须 @机器人；文件消息无法携带 @，建议改为全量模式。

**群里发消息网页能看到，但机器人不回复**
查看「设置 → QQ 群聊」的访问模式和名单，并确认 QQ 群设置允许机器人**主动在群聊内发言**。只开启被动回复权限时，部分群聊回复会发送失败。

**开启「接收全部消息」后网页仍看不到群消息**
确认 QQ 开放平台已订阅 `GROUP_MESSAGE_CREATE`（和 `GROUP_AT_MESSAGE_CREATE`），在手机 QQ 群设置中重新确认「获取群内全部消息」，然后重启一次机器人。群权限修改后需要重新连接才能生效。

**怎么复制群成员 OpenID**
打开网页「会话」→ 选择群聊，消息发送者 OpenID 右侧有「复制」按钮；也可以在当前会话标题旁点「复制 OpenID」。

**忘记网页密码**
停止服务，删除 `data/auth.json`，重新启动后会再次进入首次设置密码页面。`data/` 里的其他数据不受影响。

**打印失败「没有 filter」**
该格式缺少 CUPS filter。把 Office 文件转成 PDF，或安装对应的转换 filter。

**打印后文件还在**
只有成功打印的文件会删除；失败文件会保留，并出现在打印记录里。

**列表满了**
默认上限 20 个，所有用户共享。先执行`打印`，或在网页删除不需要的文件。

**端口被占用**
修改 `PAPERCOURIER_PORT`，Docker 部署同时修改 `docker-compose.yml` 的端口映射。

## 许可证

[MIT](LICENSE)
