# Keeper Desk · CoC 7e 单人桌面跑团工作室

> 📖 **完整入门与开发指南网站**：https://origin652.github.io/keeper-desk/  
> 🧩 **开发者 · 规则包与模组构建指南**：https://origin652.github.io/keeper-desk/developer/ruleset-pack  
> 📦 **全平台下载（Windows / macOS Apple Silicon & Intel / Linux amd64 & arm64 / Android APK）**：https://github.com/origin652/keeper-desk/releases

---

## 介绍

**Keeper Desk** 是一款面向《克苏鲁的呼唤 第七版（Call of Cthulhu 7e）》及其衍生规则包的本地单人桌面 / 移动端远程跑团工作室。它通过官方 **Google Antigravity ACP (`agy acp`)** 驱动守秘人（KP），结合本地真随机规则引擎、声明式规则包扩展、物理隔离的核心角色记忆、明暗双仓存档与 Cloudflare 零知识加密远程中继，致力于还原贴近真人桌游、克制写实、逻辑自洽的调查体验。

### 核心特性

- **权威 CoC 7e 规则与透明控骰**：本地真随机防重掷，支持常规 / 困难 / 极难、大成功 / 大失败、奖惩骰候选对比（如 <code>10 (<del>100</del>) / ≤45</code>）、烧幸运、孤注一掷、绑定技能冷却升阶（常规与孤注一掷均基于原始自然档位升阶）、对抗检定与重伤急救；理智检定（SC）与受击应对强制锁定结算，陷入疯狂后切换 `1d4` 轮三选一冲动面板（含 20% 意志滑脱）。
- **声明式规则包引擎与多路线新手引导**：支持零代码导入自定义 `.zip` 规则包，声明式扩展身份/血脉、技能、衍生公式、自定义特质/能力槽（含长休换槽与原子扣费施放）、通用多维度模块化构筑器（简称匹配解锁 / 同组互斥 / 排他项 / 制约减费 / 检定成功自动入卡）、本地 FTS5 知识库、白名单 MediaWiki 百科，以及主入门 + 预设卡专项演练多路线教学。
- **物理隔离的核心角色大脑**：重要 NPC 拥有独立隔离会话与直声双轨记忆库，物理无法访问 KP 暗仓真相或玩家私密手记；支持延迟失真情报、个人闹钟与幕后暗部推演。
- **反套路创世前传与断点续接**：奇思灵感盲盒（科幻/怪谈短篇与去壳异闻「剥壳不剥核」转译）、历史团名脱敏防模板化、切入方式与黑手结构反套路对比、前传—开局时间差自动轮换；创世演化实时展示无剧透工作轨迹与已耗时，异常波动支持一键续接。
- **明暗双仓与案头工作台**：暗仓仅 KP 可读写；明仓提供报纸、信件、`.xlsx` 账本与 `.svg` 简图（支持随身持有 / 仅记忆对照、多选出示、静默同步与指定补录）、划词随身手记、防剧透人物关系板、可拖拽缩放的无限画布勘察地图 + 独立地图助手、规则速查页签与公式保真 `.xlsx` 角色卡（支持同规则包跨局一键关联无损继承）。
- **零知识云同步 & 手机远程续玩（Android APK / PWA）**：内置进程内 Streamable HTTP MCP、全流程草稿友好发送锁、深浅色自适应图标与主题、单实例保护与防作弊撤回；可选自托管 Cloudflare Workers + R2 + SQLite Durable Object 端到端加密（AES-256-GCM）中继，免内网穿透即可用 Android APK 或手机浏览器随时随地远程连接家中电脑续玩。

---

## 快速开始

1. **安装并启动**
   - **桌面端（推荐）**：前往 [GitHub Releases](https://github.com/origin652/keeper-desk/releases) 下载 Windows（`.exe` / `.msi`）、macOS Apple Silicon（`*_aarch64.dmg`）或 macOS Intel（`*_x64.dmg`）安装包。
   - **Linux 无头内核端（`amd64` / `arm64`）**：在同一 Release 页面下载 `keeper-server-linux-*.tar.gz` 部署到 NAS / VPS，登录官方 `agy` 并开启 E2EE 中继即可 24 小时统一供全端接入（仓库 `deploy/linux-server/` 另附 `Dockerfile` 与 `systemd` 模板）。
   - **Android 远程客户端（可选）**：在同一 Release 页面下载 `KeeperDesk-Android.apk` 安装到手机，配合电脑端或 Linux 内核端的 Cloudflare 加密中继随时手机续玩（详见 [云同步与手机远程游玩](https://origin652.github.io/keeper-desk/guide/cloud-sync)）。
   - **源码运行**：克隆仓库后在 Windows PowerShell 运行 `.\start.ps1`（浏览器打开 `http://127.0.0.1:8765`）。
2. **连接官方 ACP**：确保本机或 WSL2 已安装官方 `agy` CLI；点击左侧栏底部 **「ACP 连接」** 配置运行目标（与代理）并完成官方登录。
3. **新开一局 / 规则包与车卡**：点击 **「新开一局」** 选择规则包（默认 CoC 7e，也可在「规则包管理」导入自制 `.zip` 扩展包）、题材偏好或**新手引导短团**；等待实时无剧透前传演化完成后，与 KP 对话现场车卡、导入 `.xlsx` 或直接一键关联已有存档角色卡。
4. **开始调查**：在底部输入框自由输入行动与台词，结合内联掷骰卡片、挂载施放/构筑与右侧工作台推进调查。

> 详细配置步骤、控骰与工作台说明、**[开发者规则包构建指南](https://origin652.github.io/keeper-desk/developer/ruleset-pack)**、E2EE 云同步部署及 KP 执业守则提示词，请参阅 **[在线入门指南](https://origin652.github.io/keeper-desk/)**。

---

## 界面预览

### 车卡引导与调查员角色卡
KP 按 CoC 7e 规则协助分配属性、执行年龄教育增强检定与职业技能点，并实时同步到右侧「角色卡」与公式保真 `.xlsx` 文件（含随身 / 存放他处物品多选管理）。

![车卡引导与调查员角色卡](docs/public/screenshots/01-chargen.png)

### 调查游玩、内联控骰与纸质原件档案
内联真随机控骰条永久保留奖/罚骰候选对比（如 <code>01 (<del>51</del>) / ≤45</code>），独立核心 NPC 以专属气泡回应；右侧「档案」页签按纸质原件样式展示报纸、信件与表格，并支持静默同步与指定补录。

![调查游玩、内联控骰与纸质原件档案](docs/public/screenshots/02-gameplay-dice-handout.png)

### 多核心 NPC 对峙、消耗幸运与人物关系板
支持消耗幸运逆转常规检定，多位拥有物理隔离记忆的核心 NPC 同场交锋；右侧「人物」页签以关系图谱和角色卡呈现调查员公开已知的人际脉络（严格防剧透）。

![多核心 NPC 对峙、消耗幸运与人物关系板](docs/public/screenshots/03-npc-characters.png)

### 专业检定推理与划词随身手记
支持在任意对话与档案中划词摘录至右侧「手记」并附写批注，多选后即可直接附带进输入框向 NPC 质询或整理推理。

![专业检定推理与划词随身手记](docs/public/screenshots/04-notes-deduction.png)

---

## 社区与开源许可

- 感谢并认可 [LINUX DO](https://linux.do/) 社区提供的开源分享与技术交流氛围。
- 本项目基于 [MIT License](LICENSE) 开源。
