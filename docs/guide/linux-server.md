# Linux Server 无头内核部署指南

如果你有一台 24 小时开机的 **Linux 服务器、家用 NAS、迷你主机、软路由或树莓派**（同时提供原生 **`amd64` / x86_64** 与 **`arm64` / aarch64** 发行包），可以部署纯内核版 `keeper-server`，把官方 `agy` ACP 与全部存档集中托管在这台主机上。

## 为什么选择 Linux 无头内核？

- **告别“想玩还得先开家里主力电脑”**：24 小时常驻在线，随时随地拿起手机或任意电脑就能续玩；
- **彻底消灭多端同步与会话割裂**：所有战役存档、`investigator.xlsx`、核心 NPC 记忆和活着的 ACP Session 集中在一处，手机玩到一半切到电脑浏览器打开，直接接着同一轮上下文继续；
- **原生跑 `agy` 更轻更稳**：无需 Windows + WSL2 虚拟化桥接，自带内置 React 前端、进程内 HTTP MCP 与 Cloudflare 零知识 E2EE 远程中继；
- **零公网端口暴露即可远程访问**：配合自托管 Cloudflare Worker（`RelayHub`），Linux 主机仅需出网即可建立端到端加密隧道，不需要公网 IP、端口映射或内网穿透。

---

## 方式一：单文件二进制部署（推荐）

由于官方 `agy` CLI 直接安装在 Linux 宿主机上最省心，**裸机单文件 + `systemd` 常驻**是最推荐的部署方式。

### 1. 判断架构并下载解压

先在 Linux 终端确认 CPU 架构：

```bash
uname -m
# x86_64  -> 下载 keeper-server-linux-amd64.tar.gz
# aarch64 -> 下载 keeper-server-linux-arm64.tar.gz
```

前往 [GitHub Releases](https://github.com/origin652/keeper-desk/releases) 下载对应压缩包并解压（以 `amd64` 为例）：

```bash
mkdir -p /opt/keeper-desk
tar -xzf keeper-server-linux-amd64.tar.gz --strip-components=1 -C /opt/keeper-desk
cd /opt/keeper-desk
```

压缩包内包含：
- `keeper-server`：单文件可执行程序（内嵌 FastAPI 内核、MCP 服务端、E2EE 中继与完整网页前端）
- `keeper-desk.service`：`systemd` 后台常驻服务模板
- `README-LINUX.txt`：离线速查说明

### 2. 安装并登录官方 `agy` CLI

确保本机已安装官方 Google Antigravity CLI（`agy`），然后使用内置命令检查环境并完成登录：

```bash
# 检查是否已识别到官方 agy（若在自定义路径可先 export AGY_BINARY=/path/to/agy）
./keeper-server --check-acp

# 在当前终端直接唤起官方 agy 登录流程（Keeper Desk 绝不读取或保存你的账号凭证）
./keeper-server --login-acp

# 若网络环境需要代理，可附加 --proxy 参数：
./keeper-server --login-acp --proxy http://127.0.0.1:7890
```

::: tip 关于代理默认值
与 Windows 桌面端不同，Linux 无头内核**默认直连**（不预设本地 `7897` 代理）。只有当你显式传入 `--proxy` 或设置环境变量 `KEEPER_DESK_PROXY` / `HTTPS_PROXY` 时才会走代理。
:::

### 3. 一键生成或导入配对凭证并启动（默认对外零端口暴露）

先按 [端到端加密云同步](/guide/cloud-sync) 部署好你的自托管 Cloudflare Worker（拿到 `https://keeper-desk-sync.<xxx>.workers.dev`）：

- **全新从 Linux 起步（尚未生成过同步密钥）**：一条命令即可在 Linux 端自动生成高强度随机密钥、初始化云端保险库并打印出 `KDSYNC1:...` 配对码，直接复制给电脑桌面端和手机 App 粘贴即可：

```bash
./keeper-server \
  --data-dir ~/.local/share/KeeperDesk \
  --device-name "Home-Linux-Core" \
  --init-pairing \
  --worker-url "https://keeper-desk-sync.xxx.workers.dev"
```

- **若已在其他电脑端生成过配对码**：直接导入已有 `KDSYNC1:...` 即可：

```bash
./keeper-server \
  --data-dir ~/.local/share/KeeperDesk \
  --device-name "Home-Linux-Core" \
  --pairing-code "KDSYNC1:..."
```

- **默认纯中继隐身模式（对外 0 端口、不占 8765）**：`keeper-server` 默认**不监听任何外部网卡、不占用固定端口 8765、也不挂载静态网页**——仅在 `127.0.0.1` 内部申请一个随机临时回环口供本机 `agy` 子进程回调毫秒级 HTTP MCP，全部外部访问仅通过出站 Cloudflare E2EE 加密隧道完成，服务器防火墙无需放行任何入站端口；
- 首次执行 `--init-pairing` 或传入 `--pairing-code` 后，配置会自动加密保存至数据目录下的 `sync_config.json`（POSIX 权限自动设为 `0600`），并自动开启 `remoteRelayEnabled`；之后重启直接运行 `./keeper-server` 即可；
- **按需开启局域网网页端口**：如果你确实希望在局域网或反向代理后直接用浏览器打开内置前端，只需显式加上 `--host 0.0.0.0 --port 8765`（或 `--web` 监听 `127.0.0.1:8765`）。

### 4. 配置 `systemd` 开机自启与后台常驻

编辑自带的 `keeper-desk.service`，将其中的 `YOUR_LINUX_USER` 替换为运行 `agy` 登录的 Linux 用户名（不要漏改 `KEEPER_DESK_DATA_DIR` 路径），然后注册为系统服务：

```bash
sudo cp /opt/keeper-desk/keeper-desk.service /etc/systemd/system/keeper-desk.service
sudo nano /etc/systemd/system/keeper-desk.service

sudo systemctl daemon-reload
sudo systemctl enable --now keeper-desk

# 查看运行状态与实时日志
sudo systemctl status keeper-desk
journalctl -u keeper-desk -f
```

---

## 方式二：Docker / Docker Compose 部署

仓库中的 [`deploy/linux-server/`](https://github.com/origin652/keeper-desk/tree/main/deploy/linux-server) 提供了支持 `linux/amd64` 与 `linux/arm64` 的多架构 `Dockerfile` 和 `docker-compose.yml`：

```bash
git clone https://github.com/origin652/keeper-desk.git
cd keeper-desk/deploy/linux-server
```

编辑 `docker-compose.yml`，配置存档卷 `./data:/data`、环境变量（如 `KEEPER_DESK_PAIRING_CODE`、`KEEPER_DESK_RELAY: "1"`），并将宿主机已安装并登录好的官方 `agy` 二进制与登录状态目录挂载进容器（或进入容器内安装登录后持久化对应目录），再启动：

```bash
docker compose up -d --build
docker compose logs -f
```

---

## 命令行参数与环境变量速查

| CLI 参数 | 对应环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `--relay-only` | `KEEPER_DESK_RELAY_ONLY` | `keeper-server` 默认开启 | 纯中继隐身模式：对外 0 端口、不占 8765（仅内部随机 `127.0.0.1` 回环口供 `agy` MCP 回调）、关闭网页静态挂载 |
| `--web` | — | 关闭 | 在 `keeper-server` 上显式启用本地 Web UI（默认 `127.0.0.1:8765`） |
| `--host` | `KEEPER_DESK_HOST` | `keeper-server` 默认不对外监听 | 显式指定 HTTP 监听地址（传入 `0.0.0.0` 即同时开启局域网网页访问） |
| `--port` | `KEEPER_DESK_PORT` | `keeper-server` 默认随机内部回环口 | 显式指定监听端口（如 `8765`；`0` 表示随机空闲回环口） |
| `--data-dir` | `KEEPER_DESK_DATA_DIR` | 系统用户数据目录 | 存档、SQLite、规则包与 `sync_config.json` 存放位置 |
| `--device-name` | `KEEPER_DESK_DEVICE_NAME` | 主机名 | 手机端/远程客户端显示的在线主机名称 |
| `--pairing-code` | `KEEPER_DESK_PAIRING_CODE` | 空 | 导入 `KDSYNC1:...` 配对凭证并自动开启云同步与 E2EE 中继 |
| `--init-pairing` | — | 关闭 | 纯 Linux 起步专用：自动生成（或复用）随机同步密钥、初始化 Worker 保险库、开启中继并打印 `KDSYNC1:...` 配对码后退出 |
| `--worker-url` | `KEEPER_DESK_WORKER_URL` | 空 | 配合 `--init-pairing` 指定 Cloudflare Worker 地址 |
| `--sync-key` | `KEEPER_DESK_SYNC_KEY` | 自动生成 | 可选：配合 `--init-pairing` 指定自定义密钥（留空则自动生成随机 `KD1-...`） |
| `--relay` | `KEEPER_DESK_RELAY` | `keeper-server` 默认开启 | 启动时自动出网连接 Cloudflare E2EE 远程中继 |
| `--proxy` | `KEEPER_DESK_PROXY` | Linux 默认空（直连） | 可选出网 HTTP/SOCKS 代理地址（传空字符串 `""` 强制直连） |
| `--check-acp` | — | — | 检查官方 `agy` CLI 路径与版本后退出 |
| `--login-acp` | — | — | 在当前终端交互式调用官方 `agy login --no-browser`（无头 Linux）后退出 |
| — | `AGY_BINARY` | 自动探测 | 当 `agy` 不在默认 `PATH` 中时手动指定绝对路径 |

---

## 多端接入方式

Linux 内核端运行起来之后，所有终端都可以无缝连入同一套存档与活会话：

1. **Windows / macOS 桌面端（远程客户端模式，推荐）**：无需在本机安装 `agy`，打开桌面端后在「云同步」或「模型引擎」弹窗点击 **「直连远端主机 / 切换为远程客户端」** 并粘贴同一串 `KDSYNC1:...` 配对凭证，即可与手机共享同一个云端热会话、账号额度与引擎模式，随时可一键「切回本机」。
2. **Android 手机 App（推荐）**：下载安装 `KeeperDesk-Android.apk`，首次打开粘贴同一串 `KDSYNC1:...` 配对凭证即可通过 Cloudflare 零知识加密中继直连。
3. **任意电脑 / 手机浏览器（远程异地）**：在任何设备的浏览器打开你的 Cloudflare Worker 地址（可添加到主屏幕作为 PWA），粘贴同一串 `KDSYNC1:...` 凭证即可远程续玩。
4. **局域网 / 内网穿透直连**：若显式加上 `--host 0.0.0.0 --port 8765`，可在同局域网浏览器访问 `http://<Linux主机IP>:8765` 使用内嵌的完整前端工作台。

::: warning 安全与升级提醒
- **公网暴露安全**：如果你打算走 Cloudflare 远程中继，建议直接保持 `--host 127.0.0.1`（不对外暴露 8765 端口），所有流量经由零知识 AES-256-GCM 中继转发，安全性最高；若确实需要通过 Nginx / Caddy 反向代理到公网域名，请务必在反代层加上 Basic Auth 或 Cloudflare Access 鉴权。
- **平滑升级**：升级新版本时只需停止服务、下载新版 tarball 覆盖 `/opt/keeper-desk/keeper-server` 后重启即可，数据目录中的存档、规则包与配对配置完全保留。
:::
