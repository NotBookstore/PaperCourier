# PaperCourier 工作区

QQ 官方机器人打印工作站。用户在 QQ 私聊里发文件，bot 加入共享预打印列表，收到`打印`指令后通过 CUPS 默认打印机逐份打印，并逐条汇报结果。附扁平化 Web 管理台，默认向局域网开放。

本项目按 zako-bot 的方式组织仓库：**干净源码**和**实际运行副本**分开。

```text
PaperCourier/
├─ bot/                  干净源码（进版本库）
│  ├─ app/               FastAPI 后端 + 原生网页前端
│  ├─ tests/             pytest 测试
│  ├─ data/              开发运行数据（gitignore）
│  ├─ .venv/             开发虚拟环境（gitignore）
│  ├─ run.py
│  ├─ README.md          完整功能、命令、QQ 接入、CUPS 配置说明
│  └─ .env.example
├─ bot-live/             用户实际使用的副本（gitignore，不进版本库）
│  ├─ .env               真实配置（QQ 凭据、监听地址等）
│  ├─ data/              SQLite、上传文件、凭据、日志
│  └─ .venv/             生产虚拟环境
├─ tools/
│  ├─ sync-to-live.sh    把 bot/ 代码同步到 bot-live/
│  └─ sync-to-live.bat   Windows 版
├─ .gitignore
├─ .gitattributes
└─ README.md             本文件
```

## 日常使用

```bash
cd bot-live
./.venv/bin/python run.py       # Windows: .venv\Scripts\python.exe run.py
```

启动后终端会打印本机与局域网地址：

```text
本机    http://127.0.0.1:8790
局域网  http://<本机 IP>:8790
```

同一局域网内的手机、平板、其他电脑直接打开局域网地址即可。默认配置已经是 `PAPERCOURIER_HOST=0.0.0.0`、端口 `8790`。

> 网页没有登录功能，只适合可信局域网。不要直接暴露到公网；需要外网访问时，把 `PAPERCOURIER_HOST` 改成 `127.0.0.1`，再通过带认证的反向代理转发。

## 修改代码后同步

开发、测试都在 `bot/` 里进行：

```bash
cd bot
.venv/bin/python -m pytest -q
```

确认没问题后回到仓库根目录：

```bash
./tools/sync-to-live.sh          # Windows: tools\sync-to-live.bat
```

脚本只同步代码，`bot-live/.env`、`bot-live/data/`、`bot-live/.venv` 都会保留。然后重启 `bot-live` 的服务即可。

## 首次部署新机器

```bash
git clone <仓库地址> PaperCourier
cd PaperCourier

# 1. 生产副本
rsync -a --exclude .venv --exclude data --exclude .env bot/ bot-live/
cd bot-live
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
# 编辑 .env：QQ_APP_ID / QQ_APP_SECRET；监听地址保持 0.0.0.0:8790

# 2. 安装 CUPS 并确认打印机
lpstat -p -d

# 3. 启动
.venv/bin/python run.py
```

没有打印机时可在 `.env` 或网页设置里开启演练模式：

```env
PAPERCOURIER_DRY_RUN=true
```

## 更多文档

功能、聊天命令、QQ 开放平台接入、CUPS 打印参数、HTTP API 和常见问题都在 [`bot/README.md`](bot/README.md)。

## 许可证

[MIT](LICENSE)
