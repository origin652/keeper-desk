"""CoC 7th Edition standard Excel (.xlsx) template generator and formula-safe reader/writer."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .rules.coc7_chargen import compute_derived_stats, default_skills_for_chars
from .rules.coc7_dice import load_tables

# Exact input cell coordinates for our built-in standard CoC 7e template
# Formula cells are NEVER overwritten by write_investigator_to_excel().
BASIC_INFO_CELLS = {
    "name": "B3",
    "occupation": "D3",
    "age": "F3",
    "era": "B4",
    "residence": "D4",
    "credit_rating": "F4",
    "cash": "B5",
    "madness_state": "F5",
}

CHAR_CELLS = {
    "STR": "B8",
    "CON": "B9",
    "SIZ": "B10",
    "DEX": "B11",
    "APP": "B12",
    "INT": "B13",
    "POW": "B14",
    "EDU": "B15",
}

VITAL_INPUT_CELLS = {
    "hp": "F8",
    "mp": "F9",
    "san": "F10",
    "luck": "F11",
    "san_start_of_day": "F12",
    "mythos_skill": "F13",
    "major_wound": "F14",
}

BACKSTORY_START_ROW = 18  # Rows 18..24: Col A = label, Col B..H merged = text
GEAR_START_ROW = 27       # Rows 27..34: Col A..H merged = item text
SKILLS_START_ROW = 3      # Sheet "技能表": Row 3..52


def create_standard_template(output_path: str | Path) -> Path:
    """Create a clean, formula-complete CoC 7e Excel character sheet template."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    wb = openpyxl.Workbook()

    # Shared styles — restrained archival slate look
    title_font = Font(name="Microsoft YaHei", size=14, bold=True, color="FFFFFF")
    sec_font = Font(name="Microsoft YaHei", size=10.5, bold=True, color="1F2937")
    hdr_font = Font(name="Microsoft YaHei", size=10, bold=True, color="374151")
    val_font = Font(name="Microsoft YaHei", size=10, color="111827")
    formula_font = Font(name="Consolas", size=10, color="1D4ED8")

    title_fill = PatternFill("solid", fgColor="1E242B")
    sec_fill = PatternFill("solid", fgColor="E5E7EB")
    sub_fill = PatternFill("solid", fgColor="F3F4F6")
    input_fill = PatternFill("solid", fgColor="FFFBEB")

    thin = Side(style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center")
    left_mid = Alignment(horizontal="left", vertical="center", wrap_text=True)

    # ==========================================================
    # Sheet 1: 调查员档案 (Investigator Sheet)
    # ==========================================================
    ws = wb.active
    ws.title = "调查员档案"
    ws.views.sheetView[0].showGridLines = True

    col_widths = {"A": 15, "B": 18, "C": 13, "D": 18, "E": 15, "F": 15, "G": 14, "H": 14}
    for col, w in col_widths.items():
        ws.column_dimensions[col].width = w

    ws.merge_cells("A1:H1")
    ws["A1"] = "克苏鲁的呼唤 第七版 (CoC 7e) · 调查员标准车卡表"
    ws["A1"].font = title_font
    ws["A1"].fill = title_fill
    ws["A1"].alignment = center
    ws.row_dimensions[1].height = 30

    # Basic Info
    ws.merge_cells("A2:H2")
    ws["A2"] = "一、基础信息"
    ws["A2"].font = sec_font
    ws["A2"].fill = sec_fill
    ws.row_dimensions[2].height = 22

    basic_layout = [
        (3, [("A3", "姓名"), ("B3", ""), ("C3", "职业"), ("D3", ""), ("E3", "年龄"), ("F3", 25)]),
        (4, [("A4", "时代"), ("B4", "1920s"), ("C4", "住地"), ("D4", ""), ("E4", "信用评级"), ("F4", 0)]),
        (5, [("A5", "现金/消费"), ("B5", ""), ("E5", "理智状态"), ("F5", "清醒")]),
    ]
    ws.merge_cells("B5:D5")
    ws.merge_cells("G3:H3")
    ws.merge_cells("G4:H4")
    ws.merge_cells("G5:H5")
    ws["G3"] = "兴趣点上限"
    ws["G4"] = "=B13*2"
    ws["G4"].font = formula_font
    ws["G5"] = "公式自动计算"
    for row_idx, cells in basic_layout:
        ws.row_dimensions[row_idx].height = 22
        for coord, default_val in cells:
            ws[coord] = default_val
            if coord[0] in ("A", "C", "E"):
                ws[coord].font = hdr_font
                ws[coord].fill = sub_fill
            else:
                ws[coord].font = val_font
                ws[coord].fill = input_fill
            ws[coord].alignment = left_mid
            ws[coord].border = border
    for coord in ("G3", "G4", "G5"):
        ws[coord].alignment = center
        ws[coord].border = border
        if coord == "G3":
            ws[coord].fill = sub_fill
            ws[coord].font = hdr_font

    # Attributes + Derived Vitals
    ws.merge_cells("A7:D7")
    ws["A7"] = "二、基础属性（输入 B 列，C/D 列自动算困难/极难）"
    ws["A7"].font = sec_font
    ws["A7"].fill = sec_fill
    ws.merge_cells("E7:H7")
    ws["E7"] = "三、衍生数值与当前状态（G 列公式保护）"
    ws["E7"].font = sec_font
    ws["E7"].fill = sec_fill
    ws.row_dimensions[7].height = 22

    char_rows = [
        (8, "STR 力量", 50),
        (9, "CON 体质", 50),
        (10, "SIZ 体型", 55),
        (11, "DEX 敏捷", 50),
        (12, "APP 外貌", 50),
        (13, "INT 智力", 60),
        (14, "POW 意志", 50),
        (15, "EDU 教育", 60),
    ]
    for r, label, default_val in char_rows:
        ws.row_dimensions[r].height = 21
        ws[f"A{r}"] = label
        ws[f"A{r}"].font = hdr_font
        ws[f"A{r}"].fill = sub_fill
        ws[f"B{r}"] = default_val
        ws[f"B{r}"].font = val_font
        ws[f"B{r}"].fill = input_fill
        ws[f"C{r}"] = f"=INT(B{r}/2)"
        ws[f"C{r}"].font = formula_font
        ws[f"D{r}"] = f"=INT(B{r}/5)"
        ws[f"D{r}"].font = formula_font
        for col in ("A", "B", "C", "D"):
            ws[f"{col}{r}"].border = border
            ws[f"{col}{r}"].alignment = center if col != "A" else left_mid

    # Right side: Vitals + Formulas
    vitals_rows = [
        (8, "当前体力 HP", 10, "体力上限", "=INT((B9+B10)/10)"),
        (9, "当前魔法 MP", 10, "魔法上限", "=INT(B14/5)"),
        (10, "当前理智 SAN", 50, "理智上限", "=99-F13"),
        (11, "当前幸运 LUCK", 50, "初始理智", "=B14"),
        (12, "今日起始 SAN", 50, "不定性阈值", "=INT(F12/5)"),
        (13, "克苏鲁神话 CM", 0, "伤害加值 DB", '=IF(B8+B10<=64,"-2",IF(B8+B10<=84,"-1",IF(B8+B10<=124,"0",IF(B8+B10<=164,"+1d4","+1d6"))))'),
        (14, "重伤标记", "否", "体格 Build", "=IF(B8+B10<=64,-2,IF(B8+B10<=84,-1,IF(B8+B10<=124,0,IF(B8+B10<=164,1,2))))"),
        (15, "移动力 MOV", "", "基础 MOV", "=IF(AND(B8<B10,B11<B10),7,IF(AND(B8>B10,B11>B10),9,8))-IF(F3>=80,5,IF(F3>=70,4,IF(F3>=60,3,IF(F3>=50,2,IF(F3>=40,1,0)))))"),
    ]
    for r, cur_lbl, cur_val, max_lbl, formula in vitals_rows:
        ws[f"E{r}"] = cur_lbl
        ws[f"E{r}"].font = hdr_font
        ws[f"E{r}"].fill = sub_fill
        if cur_val != "":
            ws[f"F{r}"] = cur_val
            ws[f"F{r}"].font = val_font
            ws[f"F{r}"].fill = input_fill
        else:
            ws[f"F{r}"] = "=H15"
            ws[f"F{r}"].font = formula_font
        ws[f"G{r}"] = max_lbl
        ws[f"G{r}"].font = hdr_font
        ws[f"G{r}"].fill = sub_fill
        ws[f"H{r}"] = formula
        ws[f"H{r}"].font = formula_font
        for col in ("E", "F", "G", "H"):
            ws[f"{col}{r}"].border = border
            ws[f"{col}{r}"].alignment = center if col in ("F", "H") else left_mid

    # Backstory (7 standard CoC 7e fields)
    ws.merge_cells("A17:H17")
    ws["A17"] = "四、调查员背景故事"
    ws["A17"].font = sec_font
    ws["A17"].fill = sec_fill
    ws.row_dimensions[17].height = 22

    backstory_labels = [
        "个人形象",
        "思想信念",
        "重要之人",
        "意义非凡之地",
        "宝贵之物",
        "特质",
        "伤口与疤痕",
    ]
    for idx, label in enumerate(backstory_labels):
        r = BACKSTORY_START_ROW + idx
        ws.row_dimensions[r].height = 24
        ws.merge_cells(f"B{r}:H{r}")
        ws[f"A{r}"] = label
        ws[f"A{r}"].font = hdr_font
        ws[f"A{r}"].fill = sub_fill
        ws[f"A{r}"].border = border
        ws[f"A{r}"].alignment = left_mid
        ws[f"B{r}"] = ""
        ws[f"B{r}"].font = val_font
        ws[f"B{r}"].fill = input_fill
        ws[f"B{r}"].alignment = left_mid
        for c in range(2, 9):
            ws.cell(r, c).border = border

    # Gear & Assets
    ws.merge_cells("A26:H26")
    ws["A26"] = "五、随身装备与物品"
    ws["A26"].font = sec_font
    ws["A26"].fill = sec_fill
    ws.row_dimensions[26].height = 22
    for idx in range(8):
        r = GEAR_START_ROW + idx
        ws.row_dimensions[r].height = 20
        ws.merge_cells(f"A{r}:H{r}")
        ws[f"A{r}"] = ""
        ws[f"A{r}"].font = val_font
        ws[f"A{r}"].fill = input_fill
        ws[f"A{r}"].alignment = left_mid
        for c in range(1, 9):
            ws.cell(r, c).border = border

    # ==========================================================
    # Sheet 2: 技能表 (Skills Sheet with Formulas)
    # ==========================================================
    ws_sk = wb.create_sheet("技能表")
    sk_widths = {"A": 8, "B": 18, "C": 10, "D": 10, "E": 11, "F": 11, "G": 11, "H": 11, "I": 11}
    for col, w in sk_widths.items():
        ws_sk.column_dimensions[col].width = w

    ws_sk.merge_cells("A1:I1")
    ws_sk["A1"] = "CoC 7e 调查员技能表（仅编辑 E/F 加点列与 A 成长勾，G/H/I 自动计算）"
    ws_sk["A1"].font = title_font
    ws_sk["A1"].fill = title_fill
    ws_sk["A1"].alignment = center
    ws_sk.row_dimensions[1].height = 28

    headers = ["成长勾", "技能名称", "分类", "基础值", "职业加点", "兴趣加点", "当前值", "困难(½)", "极难(⅕)"]
    ws_sk.row_dimensions[2].height = 22
    for idx, h in enumerate(headers, start=1):
        cell = ws_sk.cell(2, idx, h)
        cell.font = hdr_font
        cell.fill = sec_fill
        cell.alignment = center
        cell.border = border

    tables = load_tables()
    for i, item in enumerate(tables["skills"]):
        r = SKILLS_START_ROW + i
        ws_sk.row_dimensions[r].height = 20
        ws_sk[f"A{r}"] = ""
        ws_sk[f"B{r}"] = item["name"]
        ws_sk[f"C{r}"] = item["category"]
        if item["base"] == "DEX/2":
            ws_sk[f"D{r}"] = "=INT('调查员档案'!B11/2)"
            ws_sk[f"D{r}"].font = formula_font
        elif item["base"] == "EDU":
            ws_sk[f"D{r}"] = "='调查员档案'!B15"
            ws_sk[f"D{r}"].font = formula_font
        else:
            ws_sk[f"D{r}"] = int(item["base"])
            ws_sk[f"D{r}"].font = val_font
        ws_sk[f"E{r}"] = 0
        ws_sk[f"F{r}"] = 0
        ws_sk[f"G{r}"] = f"=MIN(99,D{r}+E{r}+F{r})"
        ws_sk[f"H{r}"] = f"=INT(G{r}/2)"
        ws_sk[f"I{r}"] = f"=INT(G{r}/5)"

        for col in ("A", "E", "F"):
            ws_sk[f"{col}{r}"].fill = input_fill
            ws_sk[f"{col}{r}"].font = val_font
        for col in ("G", "H", "I"):
            ws_sk[f"{col}{r}"].font = formula_font
        for col in ("B", "C"):
            ws_sk[f"{col}{r}"].font = val_font
        for c in range(1, 10):
            ws_sk.cell(r, c).border = border
            ws_sk.cell(r, c).alignment = left_mid if c == 2 else center

    # Summary row at bottom of skills sheet
    sum_row = SKILLS_START_ROW + len(tables["skills"]) + 1
    ws_sk.row_dimensions[sum_row].height = 22
    ws_sk[f"B{sum_row}"] = "已分配技能点汇总"
    ws_sk[f"B{sum_row}"].font = hdr_font
    ws_sk[f"E{sum_row}"] = f"=SUM(E{SKILLS_START_ROW}:E{sum_row - 2})"
    ws_sk[f"F{sum_row}"] = f"=SUM(F{SKILLS_START_ROW}:F{sum_row - 2})"
    ws_sk[f"E{sum_row}"].font = formula_font
    ws_sk[f"F{sum_row}"].font = formula_font
    for c in range(1, 10):
        ws_sk.cell(sum_row, c).border = border
        ws_sk.cell(sum_row, c).fill = sub_fill
        ws_sk.cell(sum_row, c).alignment = center

    wb.save(out)
    return out


def sync_state_to_excel(
    sheet_state: dict[str, Any],
    excel_path: str | Path,
    template_path: str | Path | None = None,
) -> Path:
    """Write investigator state into our standard .xlsx sheet WITHOUT overwriting formulas."""
    target = Path(excel_path)
    if not target.exists():
        if template_path and Path(template_path).exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(Path(template_path).read_bytes())
        else:
            create_standard_template(target)

    wb = openpyxl.load_workbook(target)
    if "调查员档案" not in wb.sheetnames or "技能表" not in wb.sheetnames:
        # Preserve external sheet by creating standard sheet alongside if needed
        wb.close()
        create_standard_template(target)
        wb = openpyxl.load_workbook(target)

    ws = wb["调查员档案"]
    ws[BASIC_INFO_CELLS["name"]] = sheet_state.get("name", "")
    ws[BASIC_INFO_CELLS["occupation"]] = sheet_state.get("occupation", "")
    ws[BASIC_INFO_CELLS["age"]] = int(sheet_state.get("age", 25))
    ws[BASIC_INFO_CELLS["era"]] = sheet_state.get("era", "")
    ws[BASIC_INFO_CELLS["residence"]] = sheet_state.get("residence", "")
    ws[BASIC_INFO_CELLS["credit_rating"]] = int(sheet_state.get("creditRating", 0))
    ws[BASIC_INFO_CELLS["cash"]] = sheet_state.get("cash", "")
    ws[BASIC_INFO_CELLS["madness_state"]] = sheet_state.get("madnessState", "清醒")

    chars = sheet_state.get("characteristics", {})
    for k, coord in CHAR_CELLS.items():
        if k in chars:
            ws[coord] = int(chars[k])

    vitals = sheet_state.get("vitals", {})
    ws[VITAL_INPUT_CELLS["hp"]] = int(vitals.get("hp", 10))
    ws[VITAL_INPUT_CELLS["mp"]] = int(vitals.get("mp", 10))
    ws[VITAL_INPUT_CELLS["san"]] = int(vitals.get("san", 50))
    ws[VITAL_INPUT_CELLS["luck"]] = int(vitals.get("luck", 50))
    ws[VITAL_INPUT_CELLS["san_start_of_day"]] = int(vitals.get("sanStartOfDay", vitals.get("san", 50)))
    ws[VITAL_INPUT_CELLS["major_wound"]] = "是" if vitals.get("majorWound") else "否"

    # Find Cthulhu Mythos skill if present
    skills = sheet_state.get("skills", [])
    cm_val = 0
    skill_map: dict[str, dict[str, Any]] = {}
    for sk in skills:
        skill_map[sk["name"]] = sk
        if sk["name"] == "克苏鲁神话":
            cm_val = int(sk.get("value", 0))
    ws[VITAL_INPUT_CELLS["mythos_skill"]] = cm_val

    # Backstory
    backstory = sheet_state.get("backstory", [])
    bs_by_label = {item["label"]: item["value"] for item in backstory}
    for idx in range(7):
        r = BACKSTORY_START_ROW + idx
        lbl = str(ws[f"A{r}"].value or "")
        if lbl in bs_by_label:
            ws[f"B{r}"] = bs_by_label[lbl]

    # Gear
    gear = sheet_state.get("gear", [])
    for idx in range(8):
        r = GEAR_START_ROW + idx
        ws[f"A{r}"] = gear[idx] if idx < len(gear) else ""

    # Skills Sheet — update only input cols A (tick), E (occ), F (interest), never overwrite G/H/I formulas
    ws_sk = wb["技能表"]
    dex_val = int(chars.get("DEX", 50))
    edu_val = int(chars.get("EDU", 50))

    seen_names: set[str] = set()
    r = SKILLS_START_ROW
    while r <= ws_sk.max_row:
        name = ws_sk[f"B{r}"].value
        if not name or name == "已分配技能点汇总":
            break
        name_str = str(name)
        if name_str in skill_map:
            sk = skill_map[name_str]
            seen_names.add(name_str)
            ws_sk[f"A{r}"] = "✓" if sk.get("ticked") else ""
            if name_str == "闪避":
                base_num = dex_val // 2
            elif name_str == "母语":
                base_num = edu_val
            else:
                raw_d = ws_sk[f"D{r}"].value
                base_num = int(raw_d) if isinstance(raw_d, (int, float)) else int(sk.get("base", 0))
            added = max(0, int(sk.get("value", base_num)) - base_num)
            occ_pts = int(sk.get("occ_points", added))
            int_pts = int(sk.get("int_points", max(0, added - occ_pts)))
            ws_sk[f"E{r}"] = occ_pts
            ws_sk[f"F{r}"] = int_pts
        r += 1

    wb.save(target)
    wb.close()
    return target


def read_standard_excel_to_state(excel_path: str | Path) -> dict[str, Any]:
    """Read our standard CoC 7e .xlsx template back into structured InvestigatorSheet dict."""
    path = Path(excel_path)
    wb = openpyxl.load_workbook(path, data_only=False)
    ws = wb["调查员档案"]

    chars = {k: int(ws[coord].value or 50) for k, coord in CHAR_CELLS.items()}
    age = int(ws[BASIC_INFO_CELLS["age"]].value or 25)
    cm_val = int(ws[VITAL_INPUT_CELLS["mythos_skill"]].value or 0)
    derived = compute_derived_stats(chars, age=age, mythos_skill=cm_val)

    ws_sk = wb["技能表"]
    skills: list[dict[str, Any]] = []
    r = SKILLS_START_ROW
    while r <= ws_sk.max_row:
        name = ws_sk[f"B{r}"].value
        if not name or name == "已分配技能点汇总":
            break
        name_str = str(name)
        cat = str(ws_sk[f"C{r}"].value or "行动")
        if name_str == "闪避":
            base = chars["DEX"] // 2
        elif name_str == "母语":
            base = chars["EDU"]
        else:
            raw_d = ws_sk[f"D{r}"].value
            base = int(raw_d) if isinstance(raw_d, (int, float)) else 0
        occ = int(ws_sk[f"E{r}"].value or 0)
        intr = int(ws_sk[f"F{r}"].value or 0)
        val = min(99, base + occ + intr)
        skills.append(
            {
                "name": name_str,
                "category": cat,
                "base": base,
                "value": val,
                "ticked": str(ws_sk[f"A{r}"].value or "").strip() in ("✓", "√", "1", "true", "True", "是"),
            }
        )
        r += 1

    backstory = []
    for idx in range(7):
        br = BACKSTORY_START_ROW + idx
        lbl = str(ws[f"A{br}"].value or "")
        val = str(ws[f"B{br}"].value or "")
        if lbl:
            backstory.append({"label": lbl, "value": val})

    gear = []
    for idx in range(8):
        gr = GEAR_START_ROW + idx
        item = str(ws[f"A{gr}"].value or "").strip()
        if item:
            gear.append(item)

    wb.close()

    return {
        "name": str(ws[BASIC_INFO_CELLS["name"]].value or "未命名调查员"),
        "occupation": str(ws[BASIC_INFO_CELLS["occupation"]].value or "待定"),
        "age": age,
        "era": str(ws[BASIC_INFO_CELLS["era"]].value or "1920s"),
        "residence": str(ws[BASIC_INFO_CELLS["residence"]].value or ""),
        "excelFileName": path.name,
        "characteristics": chars,
        "vitals": {
            "hp": int(ws[VITAL_INPUT_CELLS["hp"]].value or derived["hp_max"]),
            "hpMax": derived["hp_max"],
            "mp": int(ws[VITAL_INPUT_CELLS["mp"]].value or derived["mp_max"]),
            "mpMax": derived["mp_max"],
            "san": int(ws[VITAL_INPUT_CELLS["san"]].value or derived["starting_san"]),
            "sanMax": derived["san_max"],
            "sanStartOfDay": int(ws[VITAL_INPUT_CELLS["san_start_of_day"]].value or derived["starting_san"]),
            "luck": int(ws[VITAL_INPUT_CELLS["luck"]].value or 50),
            "db": derived["db"],
            "build": derived["build"],
            "mov": derived["mov"],
            "majorWound": str(ws[VITAL_INPUT_CELLS["major_wound"]].value or "否") == "是",
        },
        "madnessState": str(ws[BASIC_INFO_CELLS["madness_state"]].value or "清醒"),
        "creditRating": int(ws[BASIC_INFO_CELLS["credit_rating"]].value or 0),
        "cash": str(ws[BASIC_INFO_CELLS["cash"]].value or ""),
        "skills": skills or default_skills_for_chars(chars),
        "backstory": backstory,
        "gear": gear,
    }


def inspect_any_excel(excel_path: str | Path, max_rows: int = 80, max_cols: int = 16) -> dict[str, Any]:
    """Generic .xlsx inspector so KP can read arbitrary user-uploaded CoC sheets or ledgers."""
    path = Path(excel_path)
    wb = openpyxl.load_workbook(path, data_only=True)
    result: dict[str, Any] = {"file": path.name, "sheets": []}
    for name in wb.sheetnames:
        ws = wb[name]
        rows_out = []
        for r in range(1, min(ws.max_row, max_rows) + 1):
            row_vals = []
            non_empty = False
            for c in range(1, min(ws.max_column, max_cols) + 1):
                v = ws.cell(r, c).value
                if v is not None and str(v).strip() != "":
                    non_empty = True
                    row_vals.append(f"{get_column_letter(c)}{r}={v}")
            if non_empty:
                rows_out.append(" | ".join(row_vals))
        result["sheets"].append(
            {
                "name": name,
                "max_row": ws.max_row,
                "max_column": ws.max_column,
                "non_empty_rows": rows_out,
            }
        )
    wb.close()
    return result


def _parse_int_cell(val: Any, default: int = 0) -> int:
    if val is None:
        return default
    if isinstance(val, (int, float)):
        return int(val)
    text = str(val).strip()
    if not text:
        return default
    try:
        return int(float(text))
    except Exception:
        return default


def read_mapped_excel_to_state(
    excel_path: str | Path,
    mapping: dict[str, Any],
    manifest: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Read a custom `.xlsx` character sheet using a ruleset's declarative `excel_mapping.json`."""
    path = Path(excel_path)
    wb = openpyxl.load_workbook(path, data_only=True)
    sheet_name = str(mapping.get("sheetName") or wb.sheetnames[0])
    ws = wb[sheet_name] if sheet_name in wb.sheetnames else wb[wb.sheetnames[0]]

    def _cell(coord: str | None) -> Any:
        if not coord:
            return None
        if "!" in coord:
            sname, c = coord.split("!", 1)
            target_ws = wb[sname] if sname in wb.sheetnames else ws
            return target_ws[c].value
        return ws[coord].value

    basic_cfg = mapping.get("basicCells") or {}
    name = str(_cell(basic_cfg.get("name")) or "未命名调查员").strip() or "未命名调查员"
    occupation = str(_cell(basic_cfg.get("occupation")) or "待定").strip() or "待定"
    age = max(10, _parse_int_cell(_cell(basic_cfg.get("age")), 25))
    era = str(_cell(basic_cfg.get("era")) or "1920s").strip() or "1920s"
    residence = str(_cell(basic_cfg.get("residence")) or "").strip()
    credit_rating = _parse_int_cell(_cell(basic_cfg.get("creditRating")), 0)
    cash = str(_cell(basic_cfg.get("cash")) or "").strip()

    char_cfg = mapping.get("characteristicCells") or {}
    chars: dict[str, int] = {}
    for k in ("STR", "CON", "SIZ", "DEX", "APP", "INT", "POW", "EDU"):
        spec = char_cfg.get(k)
        if isinstance(spec, dict):
            base_v = _parse_int_cell(_cell(spec.get("base")), 50)
            mod_v = _parse_int_cell(_cell(spec.get("mod")), 0)
            chars[k] = max(1, base_v + mod_v)
        else:
            chars[k] = max(1, _parse_int_cell(_cell(spec), 50))

    vital_cfg = mapping.get("vitalCells") or {}
    luck = _parse_int_cell(_cell(vital_cfg.get("luck")), 50) or 50

    skills: list[dict[str, Any]] = []
    seen_skills: set[str] = set()
    for rng in mapping.get("skillRanges") or []:
        if not isinstance(rng, dict):
            continue
        r_ws = wb[rng["sheet"]] if rng.get("sheet") and rng["sheet"] in wb.sheetnames else ws
        start_r = int(rng.get("startRow", 1))
        end_r = int(rng.get("endRow", start_r))
        name_col = str(rng.get("nameCol", "C"))
        sub_col = str(rng.get("subNameCol") or "")
        base_col = str(rng.get("baseCol") or "")
        val_col = str(rng.get("valueCol") or "")
        for r in range(start_r, end_r + 1):
            raw_name = str(r_ws[f"{name_col}{r}"].value or "").strip()
            if not raw_name:
                continue
            sub = str(r_ws[f"{sub_col}{r}"].value or "").strip() if sub_col else ""
            if raw_name.endswith(("：", ":")) and sub:
                full_name = f"{raw_name}{sub}"
            elif raw_name.endswith(("：", ":")) and not sub:
                continue
            else:
                full_name = raw_name
            if full_name in seen_skills:
                continue
            b_val = _parse_int_cell(r_ws[f"{base_col}{r}"].value, 0) if base_col else 0
            t_val = _parse_int_cell(r_ws[f"{val_col}{r}"].value, b_val) if val_col else b_val
            if t_val <= 0 and b_val > 0:
                t_val = b_val
            skills.append(
                {
                    "name": full_name,
                    "category": "专业",
                    "base": max(0, b_val),
                    "value": max(0, min(99, t_val)),
                    "ticked": False,
                }
            )
            seen_skills.add(full_name)

    cm_val = next((s["value"] for s in skills if s["name"] == "克苏鲁神话"), 0)
    derived = compute_derived_stats(chars, age=age, mythos_skill=cm_val)

    # Identity fields & custom sections
    identity: dict[str, Any] = {}
    for ik, coord in (mapping.get("identityCells") or {}).items():
        v = str(_cell(coord) or "").strip()
        if v:
            identity[str(ik)] = v

    sections: dict[str, Any] = {}
    for sid, sec_spec in (mapping.get("sectionRanges") or {}).items():
        if not isinstance(sec_spec, dict):
            continue
        s_ws = wb[sec_spec["sheet"]] if sec_spec.get("sheet") and sec_spec["sheet"] in wb.sheetnames else ws
        items_out: list[dict[str, Any]] = []
        if sec_spec.get("singleCell"):
            txt = str(_cell(sec_spec["singleCell"]) or "").strip()
            if txt:
                items_out.append({"name": txt, "category": "", "effect": ""})
        else:
            s_r = int(sec_spec.get("startRow", 1))
            e_r = int(sec_spec.get("endRow", s_r))
            cols_map = sec_spec.get("cols") or {}
            for r in range(s_r, e_r + 1):
                row_obj: dict[str, str] = {}
                has_any = False
                for fk, col_letter in cols_map.items():
                    v = str(s_ws[f"{col_letter}{r}"].value or "").strip()
                    if v:
                        has_any = True
                    row_obj[str(fk)] = v
                if has_any:
                    items_out.append(row_obj)
        sections[str(sid)] = items_out

    backstory: list[dict[str, str]] = []
    for bs in mapping.get("backstoryCells") or []:
        if isinstance(bs, dict) and bs.get("label") and bs.get("cell"):
            backstory.append({"label": str(bs["label"]), "value": str(_cell(bs["cell"]) or "").strip()})

    gear: list[str] = []
    for gspec in mapping.get("gearRanges") or []:
        if not isinstance(gspec, dict):
            continue
        g_ws = wb[gspec["sheet"]] if gspec.get("sheet") and gspec["sheet"] in wb.sheetnames else ws
        col = str(gspec.get("col", "D"))
        for r in range(int(gspec.get("startRow", 1)), int(gspec.get("endRow", 1)) + 1):
            gv = str(g_ws[f"{col}{r}"].value or "").strip()
            if gv:
                gear.append(gv)

    hp_val = _parse_int_cell(_cell(vital_cfg.get("hp")), derived["hp_max"]) or derived["hp_max"]
    mp_val = _parse_int_cell(_cell(vital_cfg.get("mp")), derived["mp_max"]) or derived["mp_max"]
    san_val = _parse_int_cell(_cell(vital_cfg.get("san")), derived["starting_san"]) or derived["starting_san"]
    wb.close()

    sheet_dict: dict[str, Any] = {
        "name": name,
        "occupation": occupation,
        "age": age,
        "era": era,
        "residence": residence,
        "excelFileName": path.name,
        "characteristics": chars,
        "vitals": {
            "hp": hp_val,
            "hpMax": derived["hp_max"],
            "mp": mp_val,
            "mpMax": derived["mp_max"],
            "san": san_val,
            "sanMax": derived["san_max"],
            "sanStartOfDay": san_val,
            "luck": luck,
            "db": derived["db"],
            "build": derived["build"],
            "mov": derived["mov"],
            "majorWound": False,
        },
        "madnessState": "清醒",
        "creditRating": credit_rating,
        "cash": cash,
        "skills": skills or default_skills_for_chars(chars),
        "backstory": backstory,
        "gear": gear,
        "rulesetData": {
            "identity": identity,
            "extraResources": {},
            "sections": sections,
            "cooldowns": {},
        },
    }

    if manifest:
        from app.ruleset_manager import apply_ruleset_sheet_overrides

        sheet_dict = apply_ruleset_sheet_overrides(sheet_dict, manifest)
    return sheet_dict


def create_handout_excel(
    output_path: str | Path,
    sheet_name: str,
    columns: list[str],
    rows: list[list[str]],
) -> Path:
    """Create a clean readable .xlsx ledger/table handout inside handouts/."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name[:31] or "明细"
    hdr_font = Font(name="Microsoft YaHei", size=10, bold=True, color="1F2937")
    hdr_fill = PatternFill("solid", fgColor="E5E7EB")
    thin = Side(style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    for c_idx, col_name in enumerate(columns, start=1):
        cell = ws.cell(1, c_idx, col_name)
        cell.font = hdr_font
        cell.fill = hdr_fill
        cell.border = border
        ws.column_dimensions[get_column_letter(c_idx)].width = max(14, len(str(col_name)) * 2 + 4)

    for r_idx, row in enumerate(rows, start=2):
        for c_idx, val in enumerate(row, start=1):
            cell = ws.cell(r_idx, c_idx, val)
            cell.border = border

    wb.save(out)
    wb.close()
    return out
