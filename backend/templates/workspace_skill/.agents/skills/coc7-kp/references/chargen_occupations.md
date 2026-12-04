# CoC 7e 车卡与职业速查参考

## 1. 标准属性生成
- `STR / CON / DEX / APP / POW / LUCK`：`3d6 × 5`
- `SIZ / INT / EDU`：`(2d6 + 6) × 5`
- 始终调用 `roll_characteristics` 掷真骰，不要手编数字。

## 2. 衍生值（系统与 Excel 自动计算）
- `HP = floor((CON + SIZ) / 10)`
- `MP = floor(POW / 5)`
- `初始 SAN = POW`；`SAN 上限 = 99 - 克苏鲁神话`
- `兴趣技能点 = INT × 2`（可分配给除克苏鲁神话外的任意技能）
- `闪避基础 = floor(DEX / 2)`；`母语基础 = EDU`

## 3. 年龄修正摘要（可调 `get_chargen_rules(age)` 精确获取）
- **15–19 岁**：力量与体型合计减 5，教育减 5；幸运投两次取高值。
- **20–39 岁**：做 1 次教育增强检定（`roll_age_edu_improvement`）。
- **40–49 岁**：做 2 次教育增强；STR/CON/DEX 合计减 5；APP 减 5；MOV -1。
- **50–59 岁**：做 3 次教育增强；STR/CON/DEX 合计减 10；APP 减 10；MOV -2。
- **60–69 岁**：做 4 次教育增强；STR/CON/DEX 合计减 20；APP 减 15；MOV -3。

## 4. 车卡指导节奏
1. 先和玩家聊定时代贴合的职业与人物简略想法；
2. 调 `roll_characteristics(sets=3)` 给玩家挑一组，或允许按玩家已有 `.xlsx` 用 `inspect_excel_file` 导入；
3. 核对职业技能点、兴趣技能点、信用评级范围；
4. 一起定 1~2 句干净平实的背景条目（重要之人、信念、携带物件），调 `update_investigator_sheet` 一次性落盘生成 `investigator.xlsx`。
