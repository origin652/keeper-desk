# 安装与启动

Keeper Desk 提供**开箱即用的桌面端安装包**（推荐）与**本地源码启动**两种方式。

## 方式一：下载桌面端安装包（推荐）

前往项目的 [GitHub Releases 页面](https://github.com/origin652/keeper-desk/releases) 下载对应系统的最新安装包：

- **Windows (x64)**：下载 `Keeper Desk_x.x.x_x64-setup.exe`（NSIS 安装包）或 `.msi` 安装包，双击安装后即可直接从开始菜单启动。
- **macOS (Apple Silicon / M 系列)**：下载 `*_aarch64.dmg` 镜像，拖入「应用程序」文件夹后打开。
- **macOS (Intel x64)**：下载 `*_x64.dmg` 镜像，拖入「应用程序」文件夹后打开。
- **Linux 无头内核端（`amd64` / `arm64`）**：下载 `keeper-server-linux-amd64.tar.gz` 或 `keeper-server-linux-arm64.tar.gz`（内置完整后端内核、MCP、E2EE 中继与网页前端），适合 24 小时部署在 NAS、树莓派或 Linux 主机上，统一供手机与多端连接。部署步骤见 [Linux 无头内核端部署](/guide/cloud-sync#linux-无头内核端-nas-vps-24-小时中心主机)。
- **Android 远程客户端（可选）**：下载 `KeeperDesk-Android.apk` 安装到手机，通过自托管 Cloudflare 端到端加密中继直连家中电脑或 Linux 内核端续玩（采用固定发布密钥签名，后续版本可直接覆盖安装，无需卸载重配）。配置方法见 [云同步与手机远程游玩](/guide/cloud-sync)。

::: info 单实例保护
桌面端内置了单实例保护：当 Keeper Desk 已经在运行时再次双击图标，系统会自动唤起并聚焦已有窗口，不会重复启动多个后端实例导致端口或存档冲突。
:::

## 方式二：本地源码运行（开发者）

如果你想从源码运行或参与二次开发，请先准备好 **Python 3.12+** 与 **Node.js 22+**。

### Windows PowerShell 一键启动

```powershell
git clone https://github.com/origin652/keeper-desk.git
cd keeper-desk
.\start.ps1
```

脚本会自动创建虚拟环境、安装依赖、构建前端并启动本地服务，随后浏览器会自动打开 `http://127.0.0.1:8765`。

### 手动分步构建桌面端

- **Windows**：运行 `.\scripts\build_windows.ps1`
- **macOS**：运行 `bash ./scripts/build_macos.sh`

## 本地存档存放位置

所有对局存档、暗仓数据库与调查员 `.xlsx` 角色卡均保存在本机用户数据目录中（与程序安装包分离，升级覆盖安装不会丢失存档）：

- **Windows**：`%APPDATA%\KeeperDesk\campaigns\`
- **macOS**：`~/Library/Application Support/KeeperDesk/campaigns/`

::: tip 下一步
打开 Keeper Desk 后，第一步是配置并连接官方 ACP，详见 [连接官方 ACP](/guide/acp-setup)。
:::
