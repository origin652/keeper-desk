# 端到端加密云同步（Cloudflare Workers + R2）

如果你希望在多台电脑（例如家里台式机 + 随身笔记本）之间无缝续跑同一场 CoC 战役，可以免费自托管一份 **Cloudflare Workers + R2** 云同步服务。

## 安全模型（零知识 E2EE）

- 所有加密与解密都在你的本地电脑完成，使用 **AES-256-GCM** 与独立派生的认证令牌；
- 同步密钥格式为 `KD1-XXXX-...`，仅保存在你自己的设备中；
- Cloudflare Workers 与 R2 桶只负责存储密文增量（Delta）与加密快照，**云端完全看不到任何剧情文本、角色卡、手记或 KP 暗仓内容**；
- 增量同步会自动剥离仅限本机有效的 ACP Session ID，并在拉取到另一台设备时保护目标设备的本地会话。

## 部署自己的同步服务（约 2 分钟）

仓库中的 `cloud-sync/` 目录已经包含了完整的 Cloudflare Worker 源码：

1. 在 Cloudflare 控制台创建一个 R2 Bucket（默认名称 `keeper-desk-sync`，可在 `cloud-sync/cloudflare.config.ts` 中调整）；
2. 在本地安装并登录 Cloudflare CLI（`cf`）后执行部署：

```bash
cd cloud-sync
npm install
npm run deploy
```

3. 记下部署成功后获得的 Worker 地址（例如 `https://keeper-desk-sync.<your-subdomain>.workers.dev`）。

::: tip 防刷与隐私小建议
- 首次初始化绑定你的 `KD1-...` 密钥后，Worker 会将令牌哈希锁进 `_vault/lock.json` 并缓存在内存中，陌生设备即使知道地址也无法绑定或消耗你的 R2 读取额度；
- 建议在 `cloudflare.config.ts` 中将 Worker `name` 改为带随机后缀的个人名称并避免公开；若你拥有托管在 Cloudflare 的自定义域名，也可以绑自定义子域并开启免费 WAF / Rate Limiting 在边缘层直接拦截异常请求。
:::

## 在 Keeper Desk 中启用并配对

### 第一台设备

1. 点击顶栏的 **「云同步」** 图标打开配置弹窗；
2. 填入你的 Worker 地址，点击 **「生成随机密钥」** 创建一把新的 `KD1-...` 同步密钥；
3. 开启同步与自动同步，点击 **「测试连接」** 确认连通；
4. 点击 **「复制配对码」**，把配对码发给你的另一台设备。

### 第二台设备

1. 打开 **「云同步」** 弹窗，切换到 **「配对导入」**；
2. 粘贴第一台设备生成的配对码并保存，系统会自动连通云端并拉取已有战役；
3. 之后每轮结束都会自动增量推送；若两台设备离线各自改动了互不冲突的部分（例如一边写手记、一边改人物备注），支持自动三方合并；若同时推进了不同分支，会提供清晰的冲突解决与历史快照回滚选项。

## 手机远程游玩（免内网穿透 · Android APK / PWA）

同一个 `cloud-sync` Cloudflare Worker 现已内置 **SQLite Durable Object 端到端加密中继（`RelayHub`）** 与静态前端托管（Cloudflare 免费套餐即可使用，无需 Tailscale / `cloudflared` / 路由器端口映射）：

1. **升级部署 Worker**（顺带将手机端页面一并托管到 Worker）：
   ```bash
   cd cloud-sync
   npm install
   npm run deploy:with-web
   ```
2. **电脑端开启远程隧道**：打开电脑上的 Keeper Desk → 点击顶栏 **「云同步」** → 在下方 **「手机远程游玩（Cloudflare 加密中继）」** 卡片点击 **「开启手机远程连接」**，待状态显示「已在线 · 等待手机连入」。
3. **手机端接入（二选一）**：
   - **Android 原生 WebView App（推荐）**：从 GitHub Release 下载 `KeeperDesk-Android.apk` 安装（采用固定发布密钥签名，后续升级可直接覆盖安装不丢配对凭证），首次打开粘贴电脑端的「一键配对凭证（`KDSYNC1:...`）」即可；支持状态栏深浅色随主题同步、左右滑动唤出侧边栏与工作台（兼容宽 Markdown 表格横向滚动），以及长按选字底部快捷记入手记；
   - **手机浏览器 / PWA**：直接用手机浏览器打开你的 Worker 地址（可点「添加到主屏幕」），粘贴同一个配对凭证即可。
4. **零知识加密**：手机与电脑之间的全部剧情、骰子与存档请求仍使用本地同步密钥进行 **AES-256-GCM 端到端加密**，Cloudflare 边缘节点仅中继密文。

## Linux 无头内核端（NAS / VPS 24 小时中心主机）

如果你有一台 24 小时开机的 Linux 服务器、家用 NAS、迷你主机或树莓派（同时支持 **`amd64` / x86_64** 与 **`arm64` / aarch64**），可以直接部署纯内核单文件二进制 `keeper-server`，把官方 `agy` ACP 与全部存档统一跑在这台主机上——以后无论手机 APK、平板 PWA 还是任意电脑浏览器，都无需再开主力电脑，直接连向同一套活会话无缝续玩。

1. **下载并解压对应架构发行包**：前往 [GitHub Releases](https://github.com/origin652/keeper-desk/releases) 下载 `keeper-server-linux-amd64.tar.gz` 或 `keeper-server-linux-arm64.tar.gz` 并解压；
2. **在 Linux 上检查并登录官方 `agy` CLI**：
   ```bash
   ./keeper-server --check-acp
   ./keeper-server --login-acp
   # 如网络环境需要代理，可附加 --proxy http://127.0.0.1:7890
   ```
3. **一键导入配对凭证并启动 E2EE 远程中继**：
   ```bash
   ./keeper-server \
     --host 0.0.0.0 \
     --port 8765 \
     --data-dir ~/.local/share/KeeperDesk \
     --device-name "Home-Linux-Core" \
     --pairing-code "KDSYNC1:..." \
     --relay
   ```
   - 首次传入 `--pairing-code` 后会自动落盘至 `sync_config.json`（权限 `0600`），后续重启只需保留 `--relay` 即可；
   - 压缩包内已附带 `keeper-desk.service`（`systemd` 后台常驻模板），仓库 `deploy/linux-server/` 目录也提供了多架构 `Dockerfile` 与 `docker-compose.yml`；
4. **多端接入**：
   - **异地 / 外出**：在手机 Android APK、手机 PWA 或任意电脑浏览器打开你的 Cloudflare Worker 地址，粘贴同一串 `KDSYNC1:...` 凭证即可零知识加密直连；
   - **局域网 / 内网穿透**：直接浏览器访问 `http://<Linux主机IP>:8765` 即可使用内置完整前端。
