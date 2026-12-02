"""生成红人营销（Influencer Marketing）历史系统演示数据。

设计原则：
- 数据可复现：固定随机种子，重复生成结果一致。
- 异常是"设计进去的"，不是脚本 bug：每个异常都有明确编号，供演示脚本断言。
- 不自动修复：脚本只负责造脏数据，清洗由平台规则完成。

输出目录：demo/influencer-marketing/
"""

from __future__ import annotations

import argparse
import csv
import random
from pathlib import Path

from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "demo" / "influencer-marketing"

COUNTRIES = ["US", "CN", "UK", "DE", "JP", "FR"]
CATEGORIES = ["美妆", "3C", "母婴", "健身", "时尚", "美食", "旅行"]
LANGS = ["en", "zh", "ja", "de"]
TIERS = ["MEGA", "MACRO", "MID", "MICRO", "NANO"]
PLATFORMS = ["IG", "instagram", "TikTok", "tk", "YouTube", "yt", "小红书", "xhs", "Facebook"]
STATUS_MIX = ["confirmed", "已确认", "in_progress", "进行中", "completed", "已完成", "pending", "待确认", "cancelled"]
DATE_STYLES = ["2024-06-01", "2024/06/01", "01/06/2024", "20240601"]


def _fans(rng: random.Random, tier: str) -> object:
    base = {"MEGA": 2_000_000, "MACRO": 500_000, "MID": 120_000, "MICRO": 30_000, "NANO": 6_000}[tier]
    value = int(base * rng.uniform(0.7, 1.4))
    # 类型冲突：部分行用「12.5万」这种中文单位
    if rng.random() < 0.18:
        return f"{value / 10000:.1f}万"
    if rng.random() < 0.1:
        return f"{value // 1000}k"
    return value


def build_influencers(rng: random.Random) -> list[dict]:
    rows = []
    for i in range(1, 31):
        tier = TIERS[i % len(TIERS)]
        email = f"kol{i:03d}@example.com"
        if i in (4, 12, 21):
            email = ""  # 异常 4a：邮箱为空
        elif i == 7:
            email = "amy(at)example.com"  # 异常 4b：邮箱格式异常
        elif i == 18:
            email = "无"  # 异常 4c：中文占位
        phone = f"+86 138{i:04d}{i:04d}" if i % 3 == 0 else (f"138{i:04d}{i:04d}" if i % 3 == 1 else "")
        rows.append(
            {
                "达人ID": f"KOL{i:03d}",
                "达人昵称": ["Amy", "小美", "Lily", "阿杰", "Nina"][i % 5] + f"{i:02d}",
                "国家": COUNTRIES[i % len(COUNTRIES)],
                "邮箱": email,
                "手机": phone,
                "领域": CATEGORIES[i % len(CATEGORIES)],
                "语言": LANGS[i % len(LANGS)],
                "粉丝数": _fans(rng, tier),
                "层级": tier,
                "入库日期": DATE_STYLES[i % len(DATE_STYLES)],
            }
        )
    # 异常 8a：同一达人重复导入（ID 相同、信息略有差异）
    dup = dict(rows[8])
    dup["达人昵称"] = dup["达人昵称"] + "_重复导入"
    rows.append(dup)
    return rows


def build_accounts(rng: random.Random, influencer_ids: list[str]) -> list[dict]:
    rows = []
    idx = 0
    for i, inf in enumerate(influencer_ids[:30], start=1):
        platforms = rng.sample(PLATFORMS, k=2 if i % 3 == 0 else 1)
        for p_index, platform in enumerate(platforms):
            idx += 1
            uid = f"UID{1000 + i:04d}" if p_index == 0 else f"UID{2000 + i:04d}"
            rows.append(
                {
                    "账号ID": f"ACC{idx:03d}",
                    "达人ID": inf,
                    "平台": platform,
                    "平台账号ID": uid,
                    "账号名": f"@{inf.lower()}_{p_index}",
                    "主页链接": f"https://social.example.com/{uid}",
                    "粉丝数": _fans(rng, TIERS[i % len(TIERS)]),
                    "是否认证": rng.choice(["true", "false", "是", "否", "蓝V"]),
                    "最近同步时间": rng.choice(
                        ["2024-07-01 10:00:00", "2024-07-01T10:00:00", "2024/07/01 10:00", "1720000000"]
                    ),
                    "互动率": rng.choice(["4.5%", "0.045", "3.20%"]),
                }
            )
    # 异常 2：同平台账号改名，platform_account_id 不变（应识别为同一账号）
    rows.append(
        {
            "账号ID": "ACC901",
            "达人ID": "KOL003",
            "平台": "TikTok",
            "平台账号ID": "UID1003",
            "账号名": "@kol003_old_name",
            "主页链接": "https://social.example.com/UID1003",
            "粉丝数": 88000,
            "是否认证": "true",
            "最近同步时间": "2024-05-01 09:00:00",
            "互动率": "4.10%",
        }
    )
    # 异常 9：账号指向不存在的达人（关联缺失）
    for j in (902, 903):
        rows.append(
            {
                "账号ID": f"ACC{j}",
                "达人ID": "KOL099",
                "平台": "IG",
                "平台账号ID": f"UID99{j}",
                "账号名": f"@orphan_{j}",
                "主页链接": "https://social.example.com/orphan",
                "粉丝数": 12000,
                "是否认证": "false",
                "最近同步时间": "2024-07-01 10:00:00",
                "互动率": "0.020",
            }
        )
    return rows


def build_campaigns() -> list[dict]:
    rows = []
    names = ["夏日新品", "618 大促", "秋季上新", "双11 预热", "品牌焕新", "圣诞礼遇", "开学季", "黑五"]
    brands = ["Acme", "Nova", "Lumen", "Orbit", "Pulse", "Kite", "Vela", "Halo"]
    for i in range(8):
        rows.append(
            {
                "活动ID": f"CMP{i + 1:03d}",
                "活动名称": names[i],
                "品牌": brands[i],
                "国家": COUNTRIES[i % len(COUNTRIES)],
                "预算": ["12000.00", "USD 20000", "€15,000", "80000"][i % 4],
                "币种": ["USD", "USD", "EUR", "CNY"][i % 4],
                "开始日期": ["2024-06-01", "2024/06/01", "01/06/2024", "20240601"][i % 4],
                "结束日期": ["2024-06-30", "2024/07/15", "30/06/2024", "20240731"][i % 4],
                "状态": ["active", "进行中", "paused", "已完成", "draft", "ACTIVE", "cancelled", "COMPLETED"][i],
            }
        )
    # 异常 7b：结束日期早于开始日期（业务校验应拦截）
    rows[5]["开始日期"] = "2024-12-01"
    rows[5]["结束日期"] = "2024-11-01"
    return rows


def build_collaborations(rng: random.Random) -> list[dict]:
    rows = []
    for i in range(1, 41):
        campaign_id = f"CMP{rng.randint(1, 8):03d}"
        influencer_id = f"KOL{rng.randint(1, 30):03d}"
        rows.append(
            {
                "合作ID": f"COL{i:03d}",
                "活动ID": campaign_id,
                "达人ID": influencer_id,
                "报价": rng.choice(["3000.00", "USD 2,500.00", "€1800", "12000"]),
                "币种": rng.choice(["USD", "EUR", "CNY"]),
                "合作状态": STATUS_MIX[i % len(STATUS_MIX)],
                "发布日期": rng.choice(["2024-07-01", "2024/07/02", "02/07/2024"]),
                "交付物": rng.choice(["1 条短视频", "1 图 + 1 视频", "3 条动态"]),
            }
        )
    # 异常 10：合作找不到活动
    rows[11]["活动ID"] = "CMP099"
    rows[27]["活动ID"] = "CMP098"
    # 异常 3：跨系统达人 ID 不一致（合作侧用 INF- 前缀）
    rows[5]["达人ID"] = "INF-006"
    rows[19]["达人ID"] = "INF-020"
    # 异常 8：同一合作重复导入
    rows.append(dict(rows[4]))
    return rows


def build_performance(rng: random.Random) -> list[dict]:
    rows = []
    for i in range(1, 61):
        collaboration_id = f"COL{rng.randint(1, 40):03d}"
        impressions = rng.randint(5000, 200000)
        reach = int(impressions * rng.uniform(0.4, 0.9))
        clicks = int(impressions * rng.uniform(0.005, 0.05))
        engagements = int(impressions * rng.uniform(0.01, 0.08))
        rows.append(
            {
                "效果ID": f"PRF{i:03d}",
                "合作ID": collaboration_id,
                "平台": rng.choice(["IG", "TikTok", "YouTube", "小红书"]),
                "曝光量": impressions,
                "触达人数": reach,
                "点击量": clicks,
                "互动量": engagements,
                "转化数": int(clicks * rng.uniform(0.02, 0.15)),
                "互动率": f"{engagements / impressions * 100:.2f}%" if i % 2 else f"{engagements / impressions:.4f}",
                "统计日期": rng.choice(["2024-07-01", "2024/07/02", "20240703"]),
                "指标口径版本": rng.choice(["v1", "v2", ""]),
            }
        )
    # 异常 11：缺统计日期
    for idx in (3, 17, 33, 48):
        rows[idx]["统计日期"] = ""
    # 异常 10b：效果记录指向不存在的合作
    rows[7]["合作ID"] = "COL999"
    # 异常：点击超过曝光（口径错误）
    rows[9]["点击量"] = rows[9]["曝光量"] + 500
    return rows


def write_csv(path: Path, rows: list[dict], encoding: str = "gb18030") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding=encoding, newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def write_xlsx(path: Path, rows: list[dict], sheet: str) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = sheet
    headers = list(rows[0].keys())
    ws.append(headers)
    for row in rows:
        ws.append([row[h] for h in headers])
    wb.save(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(OUT))
    parser.add_argument("--seed", type=int, default=20240701)
    args = parser.parse_args(argv)

    out = Path(args.out)
    if not out.is_absolute():
        out = ROOT / out
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(args.seed)

    influencers = build_influencers(rng)
    influencer_ids = [r["达人ID"] for r in influencers]
    accounts = build_accounts(rng, influencer_ids)
    campaigns = build_campaigns()
    collaborations = build_collaborations(rng)
    performance = build_performance(rng)

    write_csv(out / "influencers_legacy.csv", influencers)
    write_csv(out / "social_accounts.csv", accounts, encoding="utf-8-sig")
    write_xlsx(out / "campaigns_legacy.xlsx", campaigns, "活动主表")
    write_csv(out / "collaborations.csv", collaborations)
    write_csv(out / "performance.csv", performance)

    print(f"written to {out}")
    print(f"  influencers      {len(influencers)} 行（含 1 条重复导入）")
    print(f"  social_accounts  {len(accounts)} 行（含 2 条孤儿、1 组改名）")
    print(f"  campaigns        {len(campaigns)} 行（1 条日期倒挂）")
    print(f"  collaborations   {len(collaborations)} 行（含 2 条孤儿活动、2 条跨系统 ID、1 条重复）")
    print(f"  performance      {len(performance)} 行（含 4 条缺日期、1 条孤儿、1 条点击超曝光）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
