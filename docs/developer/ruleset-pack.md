# 开发者指南：规则包与扩展模组构建

Keeper Desk 内置了**完全声明式的规则包引擎（Declarative Ruleset Pack Engine）**。只要你的世界观或自制规则基于 CoC 7e 的 `d100` 检定体系（常规 / 困难 / 极难 / 大成功 / 大失败 + 幸运 / 孤注一掷 / SAN），无需修改一行主程序源码，仅通过一个标准 `.zip` 规则包即可扩展出：

- 自定义身份/血脉/门派、技能增删改名、衍生属性公式与自定义资源（如法术槽、灵力上限、天生护甲）；
- 角色卡自定义区块（特质/天赋、带槽位与长休换槽的能力/法术表、姿态/移动档位）；
- 通用多维度**模块化构筑器**（支持同组互斥、排他项、制约减费、预设范例与检定成功自动入卡）；
- 绑定技能冷却制**掷骰修正器**、按游戏内时间推进的**自动资源恢复**；
- 本地 SQLite FTS5 知识库、白名单外部 MediaWiki 百科、内置剧本、以及**多路线新手引导 / 预设卡专项演练**。

::: tip 安全与零代码原则
规则包只允许声明式 JSON、Markdown 与可选 `.xlsx` 映射配置，**不包含任何可执行脚本**。条件判断与衍生公式全部运行在后端和前端的白名单 AST 沙箱中；外部百科检索严格遵守用户显式域名授权白名单。
:::

---

## 一、规则包标准目录结构

将以下文件整理在一个目录中并打包为 `.zip`（支持根目录直接放 `manifest.json`，也支持套一层顶层目录，导入器会自动识别）：

```text
my-arcane-pack/
├── manifest.json                 # 【必填】规则包总清单（声明所有规则、UI、构筑器与引导）
├── excel_mapping.json            # 【可选】自定义 .xlsx 车卡单元格映射
├── prompts/                      # 【推荐】分阶段注入 KP 的提示词文档
│   ├── rules.md                  # 核心扩展规则摘要（全程生效）
│   ├── worldgen.md               # 创世与前传演化指引（仅前传生效）
│   ├── chargen.md                # 车卡指引（仅车卡生效）
│   ├── kp_notes.md               # KP 执业细节、语境词汇与机制提醒（带团全程生效）
│   ├── tutorial_chargen.md       # 新手引导车卡指引（开启引导时）
│   ├── tutorial_scenario.md      # 主入门引导短剧本（开启引导时）
│   └── tutorial_workshop.md      # 进阶专项演练剧本（可选多路线）
├── knowledge/                    # 【可选】本地知识库（自动构建 SQLite FTS5 索引）
│   ├── lineages.json             # JSON 数组格式词条（推荐用于种族/职业/怪物/法术组件）
│   └── lore_eras.md              # Markdown 文档（自动按标题切片并去重）
├── presets/                      # 【可选】预设调查员卡 JSON（供专项演练秒开使用）
│   └── workshop_apprentice.json
└── scenarios/                    # 【可选】规则包自带的完整跑团剧本（.md / .txt / .docx / .pdf）
    └── starlight_tower.md
```

---

## 二、`manifest.json` 完整字段参考

下面以一个虚构原创的「秘术符文扩展包（`arcane_runes`）」为例，逐块说明所有受支持的声明式字段。

### 1. 基础元信息与时代设定（`worldgen`）

```json
{
  "schemaVersion": 1,
  "id": "arcane_runes",
  "name": "秘术符文纪元（示例扩展包）",
  "shortName": "秘术纪元",
  "version": "1.0.0",
  "author": "YourName",
  "description": "基于 CoC 7e 的架空秘术符文拓展：包含多血脉、模块化符文构筑与多路线新手演练。",
  "engine": "coc7e_d100",
  "extends": "coc7e",
  "worldgen": {
    "realEventMode": "adapt_to_setting",
    "hideEraInFaithful": true,
    "eras": [
      {
        "id": "brass_age",
        "name": "黄铜蒸汽纪元",
        "summary": "蒸汽列车、气动管网与学院派秘术并存的工业黄金时代",
        "promptNotes": "交通以蒸汽列车与飞艇为主，通讯依赖电报与魔导信标；严禁出现现代电子设备。"
      },
      {
        "id": "shattered_sky",
        "name": "裂穹余晖纪元",
        "summary": "浮空城航线衰退、古老符文遗迹频频失控的边缘探索时代",
        "promptNotes": "重点刻画浮空港补给紧张与古遗迹失控风险。"
      }
    ]
  }
}
```

- `id`：全局唯一标识（仅限小写字母、数字、下划线与连字符，不可为内置的 `coc7e`）。
- `worldgen.realEventMode`：
  - `native`：原生使用现实历史档案（适合近现代地球扩展）；
  - `adapt_to_setting`：保留现实历史档案检索能力，但指示 KP **完整转译**进本规则包的架空世界观与地名体系；
  - `disabled`：在开团弹窗隐藏现实历史检索开关。
- `worldgen.hideEraInFaithful`：设为 `true` 时，当玩家在「忠实复刻（`faithful`）」模式下运行自带或外部模组，自动隐藏时代下拉框避免与模组原生时代冲突。

---

### 2. 分阶段提示词与知识库（`prompts` & `knowledge`）

```json
{
  "prompts": {
    "rulesFile": "prompts/rules.md",
    "worldgenFile": "prompts/worldgen.md",
    "chargenFile": "prompts/chargen.md",
    "kpNotesFile": "prompts/kp_notes.md"
  },
  "knowledge": {
    "entries": [
      { "id": "lineages", "title": "血脉与特性一览", "category": "races", "file": "knowledge/lineages.json" },
      { "id": "lore", "title": "世界观与年代考据", "category": "lore", "file": "knowledge/lore_eras.md" }
    ],
    "externalWiki": [
      {
        "id": "example_wiki",
        "name": "自定义设定维基",
        "type": "mediawiki",
        "apiUrl": "https://example.fandom.com/api.php",
        "usage": "prequel_and_kp",
        "description": "用于补充冷门地名与历史年表考据",
        "disclaimer": "社区维护百科，仅用于设定考据。"
      }
    ]
  }
}
```

- **本地知识库格式**：
  - `.json` 文件支持对象数组，每条建议含 `title`（或 `name`）、`category`、`tags`（可选数组）、`content`（或 `summary`/`description`）；
  - `.md` 文件会自动按 `#` / `##` / `###` 标题切分为多条词条并做标题去重。
  - KP 在前传与带团中可通过内置工具 `query_ruleset_kb(query, category, limit)` 毫秒级检索。
- **外部百科安全机制**：`externalWiki` 必须为公开 HTTPS 域名，首次调用 `search_ruleset_wiki` 前必须在规则包管理面板获得用户显式勾选授权；网络不可达时自动降级，绝不阻塞跑团。

---

### 3. 角色卡声明式扩展（`sheet`）

```json
{
  "sheet": {
    "identityFields": [
      {
        "key": "lineage",
        "label": "血脉",
        "options": ["凡人", "羽裔", "秘术师"],
        "allowCustom": true
      }
    ],
    "skillPatches": {
      "rename": { "人类学": "异界行为学" },
      "add": [
        {
          "name": "滞空滑翔",
          "base": 0,
          "baseFormula": "DEX",
          "category": "行动",
          "allowPush": false,
          "when": "identity.lineage == '羽裔'"
        },
        {
          "name": "艺术与手艺：符文",
          "base": 5,
          "category": "学术",
          "when": "identity.lineage == '秘术师'"
        },
        {
          "name": "射击：符文",
          "base": 1,
          "category": "战斗",
          "when": "identity.lineage == '秘术师'"
        }
      ],
      "remove": []
    },
    "derivedOverrides": [
      {
        "target": "maxMp",
        "formula": "floor(skill['艺术与手艺：符文'] / 5)",
        "when": "identity.lineage == '秘术师'"
      }
    ],
    "extraResources": [
      {
        "key": "runeSlots",
        "label": "刻印槽",
        "formula": "floor(skill['艺术与手艺：符文'] / 20)",
        "when": "identity.lineage == '秘术师'"
      },
      {
        "key": "naturalArmor",
        "label": "天生护甲",
        "default": 0
      }
    ],
    "customSections": [
      {
        "id": "marks",
        "title": "专精印记",
        "kind": "traits",
        "fields": ["name", "category", "boundSkill", "effect", "cooldownNote"]
      },
      {
        "id": "runes",
        "title": "已刻印符文",
        "kind": "abilities",
        "when": "identity.lineage == '秘术师'",
        "resourceKey": "mp",
        "allowHpFallback": true,
        "slotResourceKey": "runeSlots",
        "swapRestHours": 8,
        "fields": ["name", "components", "cost", "effect"]
      },
      {
        "id": "flight_mode",
        "title": "空中姿态",
        "kind": "status_modes",
        "when": "skill['滞空滑翔'] > 0",
        "modes": [
          { "id": "ground", "label": "地面", "summary": "常规陆行移动" },
          { "id": "glide", "label": "巡航滑翔", "summary": "MOV + 2，平稳巡航" },
          { "id": "dive", "label": "疾驰俯冲", "summary": "MOV + 4，每回合需过滞空滑翔检定维持" }
        ]
      }
    ]
  }
}
```

三种 `customSections` 形态详解：

| `kind` | 适用场景 | 引擎自动提供的交互能力 |
| :--- | :--- | :--- |
| `traits` | 天赋、专精印记、血脉特质、门派心法 | 卡片列表展示名称、分类、绑定技能、效果与冷却说明；可与 `rollModifiers` 联动 |
| `abilities` | 法术、符文、武学招式、义体技能 | **槽位容量控制**（`slotResourceKey` 自动区分「已装备/备用」）、**长休换槽**（`advance_time` 达到 `swapRestHours` 自动解锁调整，推进短时间自动重锁）、**挂载施放**（点击施放自动挂入输入框，发送时后端原子扣除 `resourceKey` 并在不足时可选 `allowHpFallback` 以血代蓝） |
| `status_modes` | 飞行档位、战斗架势、潜行/过载姿态 | 角色卡内一键切换状态并同步顶栏徽章；KP 也可通过 `update_investigator_ruleset_data` 同步切换 |

---

### 4. 机制扩展、掷骰修正器与模块化构筑器（`mechanics`）

```json
{
  "mechanics": {
    "enableMadnessBout": true,
    "allowHpForMp": true,
    "noPushSkills": ["滞空滑翔", "克苏鲁神话"],
    "mpRecovery": {
      "perHour": 2,
      "fullAfterHours": 8,
      "rules": [
        { "when": "identity.lineage == '羽裔'", "perHour": 2, "fullAfterHours": 8 },
        { "when": "identity.lineage == '古龙裔'", "percentPerHour": 50, "skipIfMajorWound": true, "fullAfterHours": 8 }
      ]
    },
    "rollModifiers": [
      {
        "id": "mark_specialty_upgrade",
        "label": "专精印记升阶（24h/次）",
        "trigger": "after_roll",
        "effect": "upgrade_success_level",
        "maxOutcome": "extreme",
        "cooldownGameHours": 24,
        "whenSectionHas": {
          "sectionId": "marks",
          "category": "特长类",
          "matchSkill": true,
          "skillField": "boundSkill"
        }
      }
    ],
    "modularComposer": {
      "id": "rune_composer",
      "title": "符文四维构筑器",
      "targetSectionId": "runes",
      "when": "identity.lineage == '秘术师'",
      "minCost": 1,
      "maxReduction": 3,
      "checkSkill": "艺术与手艺：符文",
      "guide": "先选必选维度，再按需勾选制约压低消耗（制约最多减 3，最终消耗最低为 1）。提交后会随行动挂载构筑检定，检定成功自动入卡！",
      "presets": [
        {
          "id": "arc_bolt",
          "name": "微光箭",
          "summary": "消耗 2 · 10 米单体 2d4 伤害",
          "effect": "射出 10 米微光箭，命中造成 2d4 伤害。",
          "selections": { "effect": ["dmg_1"], "range": ["10m"], "addon": [] }
        }
      ],
      "dimensions": [
        {
          "id": "effect",
          "label": "1. 核心效应",
          "required": true,
          "multi": true,
          "options": [
            { "id": "dmg_1", "label": "冲击 I (2d4)", "cost": 1, "group": "damage", "summary": "基础 · 2d4 伤害" },
            { "id": "dmg_2", "label": "冲击 II (3d4)", "cost": 2, "group": "damage", "summary": "基础 · 3d4 伤害" },
            { "id": "ward_1", "label": "壁垒 I (4 HP)", "cost": 1, "group": "ward", "summary": "基础 · 4 HP 护盾" },
            { "id": "dispel", "label": "解构（进阶）", "cost": 2, "summary": "进阶 · 解除不高于自身复杂度的术式" }
          ]
        },
        {
          "id": "range",
          "label": "2. 作用距离",
          "required": true,
          "multi": false,
          "options": [
            { "id": "touch", "label": "触及", "cost": 0, "summary": "基础" },
            { "id": "10m", "label": "10 米", "cost": 1, "summary": "基础" },
            { "id": "100m", "label": "100 米", "cost": 2, "summary": "进阶" }
          ]
        },
        {
          "id": "addon",
          "label": "3. 附带与制约（制约最多 -3）",
          "required": false,
          "multi": true,
          "options": [
            { "id": "silent", "label": "无声无光", "cost": 1, "summary": "非秘术手段无法溯源" },
            { "id": "prep", "label": "制约：延长引导", "cost": -1, "isReduction": true, "summary": "引导 1 回合且需专注" },
            { "id": "limit_target", "label": "制约：限制对象", "cost": -2, "isReduction": true, "summary": "仅对指定类别物体生效（可在备注写明）" }
          ]
        }
      ]
    }
  }
}
```

关键特性说明：

- **`rollModifiers` 精准技能限定**：设置 `"matchSkill": true` 与 `"skillField": "boundSkill"` 后，前端和后端会同时校验当前掷骰技能是否匹配该特质绑定的技能（如 `艺术与手艺：符文`），**自动排除意志/体质等基础属性检定与大失败**，且兼容仅在 `effect` 文本中写明绑定技能的旧卡。
- **`modularComposer` 选项互斥与实时校验**：
  - `group`：在 `multi: true` 维度下，同属一个 `group`（如 `damage`）的不同档位选项**自动互斥切换**，但不同 `group`（如 `damage` + `ward`）仍可自由叠加；
  - `exclusive: true`：标记排他选项（例如持续时间里的「瞬时」或「永久」），勾选时自动清空同维度其他选项；
  - 界面自动高亮每个必选维度的 `待选（必选）` / `✓ 已选 N 项` 状态，并在底栏实时列出缺项；
  - 勾选含「进阶 / 终极」摘要词条时，自动将构筑检定门槛提升为 `困难` / `极难`，玩家提交申请并**通过构筑检定后由后端自动入卡**（有空槽装入已装备，满槽存入备用笔记）。

---

### 5. 多路线新手引导与预设卡专项演练（`tutorial`）

```json
{
  "tutorial": {
    "enabled": true,
    "title": "新手引导：裂隙钟塔",
    "summary": "20 分钟全流程入门短团",
    "forceBeginnerMode": true,
    "disableSheetImport": true,
    "explainHiddenRolls": true,
    "tracks": [
      {
        "id": "core",
        "kind": "main",
        "badge": "推荐首玩",
        "title": "主入门引导：裂隙钟塔的失踪技师",
        "summary": "从分步车卡到首次检定、孤注一掷、烧幸运、暗骰与 SC 全覆盖。",
        "estimatedMinutes": 25,
        "era": "黄铜蒸汽纪元",
        "location": "裂隙钟塔",
        "chargenMode": "guided",
        "hideModularComposer": true,
        "chargenGuideFile": "prompts/tutorial_chargen.md",
        "scenarioFile": "prompts/tutorial_scenario.md",
        "checkpoints": [
          "血脉选择与逐项核心属性建卡",
          "首次常规检定、孤注一掷与烧幸运（首次失败时动态触发讲解）",
          "暗骰原理与低风险实战收尾"
        ]
      },
      {
        "id": "rune_workshop",
        "kind": "addon",
        "badge": "进阶专项",
        "title": "秘术工坊：符文构筑专项演练",
        "summary": "自带预设学徒卡，跳过车卡直接上手练习模块化构筑与制约减费。",
        "estimatedMinutes": 12,
        "era": "黄铜蒸汽纪元",
        "location": "学院露天练习庭院",
        "chargenMode": "preset",
        "presetInvestigatorFile": "presets/workshop_apprentice.json",
        "scenarioFile": "prompts/tutorial_workshop.md",
        "checkpoints": [
          "魔力上限、刻印槽与自动回蓝",
          "亲手使用构筑器拼装基础与进阶术式",
          "体验制约减费与临界以血代蓝"
        ]
      }
    ]
  }
}
```

- `chargenMode: "preset"` 搭配 `presetInvestigatorFile` 时，开局自动落盘预设角色卡、跳过车卡直接进入 `active` 并流式播出第一关引导；
- `hideModularComposer: true` 可在主入门短团里暂时隐藏复杂构筑器，降低纯新手的认知负担，把构筑器教学留给 `addon` 专项演练路线。

---

### 6. 模组来源、Excel 映射与界面徽章（`moduleSources` / `sheetIo` / `ui`）

```json
{
  "moduleSources": {
    "inheritCoreSources": false,
    "allowFreeGenerate": true,
    "allowLocalUpload": true,
    "bundledScenariosDir": "scenarios",
    "remoteSources": []
  },
  "sheetIo": {
    "excelMappingFile": "excel_mapping.json"
  },
  "ui": {
    "showRulesTab": true,
    "sidebarIdentityKeys": ["lineage"],
    "sidebarBadges": [
      { "type": "resource", "key": "runeSlots", "label": "刻印槽", "when": "identity.lineage == '秘术师'" },
      { "type": "status_mode", "sectionId": "flight_mode", "when": "skill['滞空滑翔'] > 0" },
      { "type": "trait_count", "sectionId": "marks", "label": "专精印记" }
    ]
  }
}
```

---

## 三、安全表达式沙箱语法参考

所有 `when` 条件和 `formula` 公式均由内置白名单求值器解析（零 `eval` / 零任意代码执行）：

| 变量 / 函数 | 说明 | 示例 |
| :--- | :--- | :--- |
| `identity.<key>` | 读取角色卡 `rulesetData.identity` 字段 | `identity.lineage == '秘术师'` |
| `identity.<key> in [...]` | 多值匹配 | `identity.lineage in ['秘术师', '古龙裔']` |
| `skill['名称']` | 读取指定技能当前值（不存在为 `0`） | `skill['滞空滑翔'] > 0` |
| `characteristics.<KEY>` / `DEX` | 读取八维基础属性 | `floor(POW / 5)`、`DEX` |
| `floor / ceil / min / max / abs` | 常用数学函数 | `floor(skill['艺术与手艺：符文'] / 20)` |
| `and / or / == / != / >= / <= / > / <` | 逻辑与比较运算 | `identity.lineage == '羽裔' and skill['滞空滑翔'] >= 50` |

---

## 四、打包、安装与本地热调试

1. **导入安装**：将规则包目录压缩为 `.zip`，在 Keeper Desk 左侧栏点击 **「规则包管理」→「导入规则包 (.zip)」** 即可完成校验、解压与 FTS5 知识库索引构建。
2. **本地热调试路径**：安装后的规则包独立存放在程序外部的数据目录，直接编辑其中的 `manifest.json`、`prompts/*.md` 或 `knowledge/*` 即可在下次刷新/新回合生效，**无需重新打包主程序**：
   - **Windows**：`%APPDATA%\KeeperDesk\rulesets\<ruleset_id>\`
   - **macOS**：`~/Library/Application Support/KeeperDesk/rulesets/<ruleset_id>/`
3. **跨局关联角色卡兼容**：同一规则包下的已有存档，在开新局车卡时使用 **「关联已有调查员」**，后端会自动把原存档的 `rulesetData`（身份、特质、能力槽，且自动清空旧冷却）与专属技能一并无损带入新局，无需手工补录。
4. **发布前自检清单**：
   - 校验 `manifest.json` 与所有 `presets/*.json`、`knowledge/*.json` 为合法 UTF-8 JSON；
   - 若使用了绑定技能类 `rollModifiers`，确保预设卡和 `prompts/chargen.md` 中都约定写入 `boundSkill` 字段；
   - 若使用 `modularComposer` 多选维度，为同一效果的不同档位补齐 `group` 字段，避免玩家同时勾选 I 阶与 II 阶叠算消耗；
   - 切勿在公开仓库中包含受版权限制的第三方原文，个人自用扩展包保留在本地 `.zip` 导入即可。
