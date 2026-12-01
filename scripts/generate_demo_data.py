"""Generate the three demo source files used by the acceptance scenario.

Data is synthetic but deliberately dirty: inconsistent codes, mixed languages,
duplicate customers, missing tiers, malformed phones/dates/amounts, orphans.
"""

from __future__ import annotations

import csv
import random
from datetime import date, timedelta
from pathlib import Path

from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "demo_data"
random.seed(42)

SURNAMES = ["王", "李", "张", "刘", "陈", "杨", "赵", "黄", "周", "吴", "徐", "孙", "马", "朱", "胡", "郭", "何", "林"]
GIVEN = ["伟", "芳", "娜", "敏", "静", "磊", "洋", "勇", "艳", "杰", "涛", "明", "超", "秀英", "霞", "平", "刚", "桂英"]
CITIES = ["上海", "北京", "深圳", "广州", "杭州", "成都", "苏州", "武汉", "南京", "西安"]
COMPANY = ["恒信", "博远", "中科", "华创", "瑞达", "天成", "联创", "宏图", "新元", "嘉禾", "云启", "智联"]
SUFFIX = ["科技有限公司", "贸易有限公司", "实业集团", "供应链管理有限公司", "电子商务有限公司"]
TIERS = ["KA", "VIP", "NORMAL", "普通客户", "战略客户", "VIP客户", "金卡", "黑金", "", "NORMAL"]
STATUS = ["ACTIVE", "INACTIVE", "POTENTIAL"]


def messy_code(i: int) -> str:
    base = f"{i:06d}"
    style = i % 7
    if style == 0:
        return f"C{base}"
    if style == 1:
        return f"c-{i}"
    if style == 2:
        return f"{i}"
    if style == 3:
        return f"CUST{base}"
    if style == 4:
        return f"C_{base}"
    if style == 5:
        return f"C{base} "
    return f"c{base}"


def phone(i: int, dirty: bool = True) -> str:
    core = f"138{i:04d}{i % 10000:04d}"
    if not dirty:
        return core
    style = i % 8
    if style == 0:
        return f"+86 {core[:3]}-{core[3:7]}-{core[7:]}"
    if style == 1:
        return f"{core[:3]} {core[3:7]} {core[7:]}"
    if style == 2:
        return f"86{core}"
    if style == 3:
        return core[:7]
    if style == 4:
        return ""
    return core


def amount(i: int) -> str:
    style = i % 7
    value = (i + 1) * 1500
    if style == 0:
        return f"¥{value:,}.00"
    if style == 1:
        return f"USD {value:,}.00"
    if style == 2:
        return f"{value}"
    if style == 3:
        return f"{value}.5"
    if style == 4:
        return ""
    if style == 5:
        return "-500"
    return f"{value:,}.00"


def created(i: int) -> str:
    d = date(2022, 1, 1) + timedelta(days=i * 3)
    style = i % 6
    if style == 0:
        return d.strftime("%Y-%m-%d")
    if style == 1:
        return d.strftime("%Y/%m/%d")
    if style == 2:
        return d.strftime("%Y%m%d")
    if style == 3:
        return "2024-13-45"
    if style == 4:
        return ""
    return d.strftime("%Y.%m.%d")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "客户主表"
    headers = ["客户编号", "客户名称", "客户等级", "联系电话", "电子邮箱", "信用额度", "状态", "地区", "创建日期"]
    ws.append(headers)
    level_rows = []
    total = 60
    for i in range(1, total + 1):
        code = messy_code(i)
        name = f"{random.choice(CITIES)}{random.choice(COMPANY)}{random.choice(SUFFIX)}"
        if i % 17 == 0:
            name = "   "
        tier = TIERS[i % len(TIERS)]
        if i % 4 == 0:
            tier = ""  # to be enriched from customer_level.xlsx
        ws.append(
            [
                code,
                name,
                tier,
                phone(i),
                f"contact{i}@example.com" if i % 11 else "",
                amount(i),
                STATUS[i % len(STATUS)],
                random.choice(CITIES),
                created(i),
            ]
        )
        if i % 4 == 0:
            level_rows.append([code, ["KA", "VIP", "普通客户", "战略客户"][i % 4]])
    # empty rows must be ignored by ingestion
    ws.append([])
    ws.append(["", "", "", "", "", "", "", "", ""])

    notes = wb.create_sheet("说明")
    notes.append(["字段", "说明"])
    notes.append(["客户编号", "旧系统客户编码，格式不统一"])
    notes.append(["客户等级", "部分客户等级缺失，需从 customer_level.xlsx 关联补齐"])

    # duplicate customer: same natural person with a differently formatted code
    ws.append(["c-000001", "上海恒信科技有限公司（重复）", "KA", "13800010001", "dup@example.com", "¥8,000.00", "ACTIVE", "上海", "2023-01-01"])
    wb.save(OUT / "customer_old.xlsx")

    wb2 = Workbook()
    ws2 = wb2.active
    ws2.title = "客户等级表"
    ws2.append(["客户编号", "客户等级", "等级说明"])
    for code, tier in level_rows:
        ws2.append([code, tier, {"KA": "重点客户", "VIP": "VIP 客户", "普通客户": "普通", "战略客户": "战略"}[tier]])
    wb2.save(OUT / "customer_level.xlsx")

    with open(OUT / "customer_contacts.csv", "w", encoding="gb18030", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["联系人编号", "客户编号", "联系人姓名", "手机号", "邮箱", "职位", "部门", "是否主联系人"])
        for i in range(1, 81):
            code = messy_code(i) if i % 13 else f"C9{i:05d}"
            name = f"{random.choice(SURNAMES)}{random.choice(GIVEN)}"
            writer.writerow(
                [
                    f"CT{i:04d}",
                    code,
                    name,
                    phone(i + 100),
                    f"person{i}@example.com" if i % 9 else "",
                    ["采购经理", "IT 总监", "财务", "总经理", ""][i % 5],
                    ["采购部", "信息部", "财务部", "总经办"][i % 4],
                    ["是", "否", "Y", "N", ""][i % 5],
                ]
            )
    print("demo data written to", OUT)


if __name__ == "__main__":
    main()
