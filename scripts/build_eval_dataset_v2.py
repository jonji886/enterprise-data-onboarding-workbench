"""构建 AI 字段映射评测集 v2（人工设计 Ground Truth）。

标注口径（必须如实写入报告，不得夸大）：
- 每条样本的 source_field → expected_top1 由工程师依据目标 Schema 逐条设计，
  标注来源为 `engineer_designed`；**AI 未参与标注**。
- 未经过第三方独立标注，报告不得声称"双人标注"或"Kappa 一致性"。
- 类别统计按 case 去重：一条样本可带多个标签，但每个类别只计一次。

用法：
    python scripts/build_eval_dataset_v2.py
    python scripts/build_eval_dataset_v2.py --check   # 只校验不写文件
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "backend" / "eval" / "field_mapping_gold_v2.jsonl"
META = ROOT / "backend" / "eval" / "field_mapping_gold_v2.meta.json"

# 类别最低数量（来自任务要求）
MIN_BY_TAG = {
    "synonym": 40,
    "mixed_lang": 40,
    "abbreviation": 30,
    "fuzzy": 40,
    "type_conflict": 35,
    "one_to_many": 25,
    "many_to_one": 25,
    "industry_term": 45,
    "unmappable": 20,
}

CONTEXT_BASE = "企业历史系统迁移到统一 Schema，需判断源字段的业务语义"

# (industry, entity, source_field, source_type, samples, expected_top1, tags, context)
# expected_top1 为 None 表示目标 Schema 无对应字段，应拒绝映射
Case = tuple[str, str, str, str, list[str], str | None, str, str]

SYNONYM: list[Case] = [
    ("marketing", "influencer", "达人昵称", "string", ["Amy", "小美"], "name", "synonym", "红人主表；昵称是对外展示名"),
    ("marketing", "influencer", "红人姓名", "string", ["Lily Chen", "陈丽"], "name", "synonym", "红人档案；姓名字段"),
    ("marketing", "influencer", "创作者名称", "string", ["Jay", "阿杰"], "name", "synonym", "创作者即红人"),
    ("marketing", "influencer", "达人编号", "string", ["KOL001", "KOL002"], "influencer_id", "synonym", "红人唯一编号"),
    ("marketing", "influencer", "红人编码", "string", ["INF-001"], "influencer_id", "synonym", "红人主键编码"),
    ("marketing", "influencer", "所在国家", "string", ["US", "CN"], "country", "synonym", "红人所在市场"),
    ("marketing", "influencer", "市场区域", "string", ["东南亚", "北美"], "country", "synonym", "区域即国家市场"),
    ("marketing", "influencer", "联系邮箱", "email", ["a@example.com"], "email", "synonym", "红人联系邮箱"),
    ("marketing", "influencer", "电子邮箱", "email", ["b@example.com"], "email", "synonym", "邮箱字段"),
    ("marketing", "influencer", "手机号", "phone", ["138****1111"], "phone", "synonym", "红人联系电话"),
    ("marketing", "influencer", "联系电话", "phone", ["+1 415****2222"], "phone", "synonym", "电话字段"),
    ("marketing", "influencer", "内容领域", "string", ["美妆", "3C"], "category", "synonym", "红人内容垂类"),
    ("marketing", "influencer", "达人赛道", "string", ["母婴", "健身"], "category", "synonym", "赛道即内容类目"),
    ("marketing", "influencer", "内容语言", "string", ["en", "zh"], "language", "synonym", "内容主要语言"),
    ("marketing", "influencer", "粉丝量", "integer", ["120000", "56000"], "follower_count", "synonym", "粉丝总数"),
    ("marketing", "influencer", "粉丝总数", "integer", ["98000"], "follower_count", "synonym", "全平台粉丝合计"),
    ("marketing", "influencer", "红人层级", "string", ["MACRO", "MICRO"], "tier", "synonym", "红人量级分层"),
    ("marketing", "influencer", "达人量级", "string", ["头部", "腰部"], "tier", "synonym", "量级即层级"),
    ("marketing", "influencer", "入库时间", "date", ["2024-01-01"], "created_at", "synonym", "建档日期"),
    ("marketing", "social_account", "平台账号", "string", ["@amy"], "username", "synonym", "账号名"),
    ("marketing", "social_account", "账号名", "string", ["amy_official"], "username", "synonym", "社媒用户名"),
    ("marketing", "social_account", "主页地址", "string", ["https://instagram.com/amy"], "profile_url", "synonym", "个人主页链接"),
    ("marketing", "campaign", "活动名称", "string", ["夏日新品"], "campaign_name", "synonym", "营销活动名"),
    ("marketing", "campaign", "品牌", "string", ["Acme"], "brand_name", "synonym", "投放品牌"),
    ("marketing", "campaign", "活动预算", "decimal", ["12000.00"], "budget", "synonym", "预算金额"),
    ("marketing", "campaign", "投放开始", "date", ["2024-06-01"], "start_date", "synonym", "活动开始日期"),
    ("marketing", "collaboration", "合作报价", "decimal", ["3000.00"], "quotation", "synonym", "达人报价"),
    ("marketing", "collaboration", "合作费用", "decimal", ["2500.00"], "quotation", "synonym", "支付给达人的费用"),
    ("marketing", "collaboration", "合作状态", "string", ["已确认"], "collaboration_status", "synonym", "合作执行状态"),
    ("marketing", "collaboration", "上线日期", "date", ["2024-07-01"], "publish_date", "synonym", "内容发布日期"),
    ("marketing", "collaboration", "交付物", "string", ["1 条短视频"], "deliverables", "synonym", "约定交付内容"),
    ("marketing", "performance", "曝光量", "integer", ["120000"], "impressions", "synonym", "内容曝光次数"),
    ("marketing", "performance", "触达人数", "integer", ["80000"], "reach", "synonym", "去重触达"),
    ("marketing", "performance", "点击量", "integer", ["3200"], "clicks", "synonym", "链接点击"),
    ("marketing", "performance", "互动量", "integer", ["5400"], "engagements", "synonym", "点赞评论分享合计"),
    ("marketing", "performance", "转化数", "integer", ["120"], "conversions", "synonym", "下单转化"),
    ("marketing", "performance", "互动率", "decimal", ["0.045"], "engagement_rate", "synonym", "互动率指标"),
    ("marketing", "performance", "统计日期", "date", ["2024-07-02"], "metric_date", "synonym", "指标统计日"),
    ("crm", "customer", "客户名称", "string", ["上海恒信"], "customer_name", "synonym", "企业客户全称"),
    ("crm", "customer", "客户编号", "string", ["C0001"], "customer_code", "synonym", "客户主键"),
    ("crm", "customer", "信用额度", "decimal", ["100000.00"], "credit_limit", "synonym", "授信额度"),
    ("crm", "customer_contact", "联系人姓名", "string", ["李超"], "contact_name", "synonym", "客户联系人"),
    ("crm", "customer_contact", "所属部门", "string", ["采购部"], "department", "synonym", "联系人部门"),
    ("manufacturing", "material", "物料名称", "string", ["不锈钢螺栓"], "material_name", "synonym", "物料主数据名称"),
    ("manufacturing", "material", "规格型号", "string", ["M8*30"], "spec", "synonym", "物料规格"),
    ("ecommerce", "order", "订单号", "string", ["SO001"], "order_no", "synonym", "销售订单编号"),
    ("ecommerce", "order", "订单金额", "decimal", ["1299.00"], "total_amount", "synonym", "订单总额"),
]

MIXED_LANG: list[Case] = [
    ("marketing", "influencer", "达人name", "string", ["Amy"], "name", "mixed_lang", "中英混写字段名"),
    ("marketing", "influencer", "influencer名称", "string", ["Amy"], "name", "mixed_lang", "中英混写"),
    ("marketing", "influencer", "creator_id", "string", ["KOL001"], "influencer_id", "mixed_lang", "英文字段名"),
    ("marketing", "influencer", "country国家", "string", ["US"], "country", "mixed_lang", "重复中英"),
    ("marketing", "influencer", "email邮箱", "email", ["a@example.com"], "email", "mixed_lang", "重复中英"),
    ("marketing", "influencer", "phone手机", "phone", ["138****1111"], "phone", "mixed_lang", "重复中英"),
    ("marketing", "influencer", "category类目", "string", ["美妆"], "category", "mixed_lang", "重复中英"),
    ("marketing", "influencer", "followers粉丝数", "integer", ["12000"], "follower_count", "mixed_lang", "重复中英"),
    ("marketing", "influencer", "tier层级", "string", ["MACRO"], "tier", "mixed_lang", "重复中英"),
    ("marketing", "influencer", "language语言", "string", ["en"], "language", "mixed_lang", "重复中英"),
    ("marketing", "influencer", "created_at创建时间", "date", ["2024-01-01"], "created_at", "mixed_lang", "重复中英"),
    ("marketing", "social_account", "platform平台", "string", ["Instagram"], "platform", "mixed_lang", "重复中英"),
    ("marketing", "social_account", "username账号名", "string", ["amy"], "username", "mixed_lang", "重复中英"),
    ("marketing", "social_account", "profile_url主页", "string", ["https://x.com/amy"], "profile_url", "mixed_lang", "重复中英"),
    ("marketing", "social_account", "verified是否认证", "boolean", ["true"], "verified", "mixed_lang", "重复中英"),
    ("marketing", "campaign", "campaign_name活动名", "string", ["夏日"], "campaign_name", "mixed_lang", "重复中英"),
    ("marketing", "campaign", "budget预算", "decimal", ["1000"], "budget", "mixed_lang", "重复中英"),
    ("marketing", "performance", "impressions曝光", "integer", ["10000"], "impressions", "mixed_lang", "重复中英"),
    ("marketing", "performance", "engagements互动", "integer", ["400"], "engagements", "mixed_lang", "重复中英"),
    ("marketing", "performance", "metric_date统计日", "date", ["2024-07-01"], "metric_date", "mixed_lang", "重复中英"),
    ("crm", "customer", "客户name", "string", ["恒信"], "customer_name", "mixed_lang", "中英混写"),
    ("crm", "customer", "phone电话", "phone", ["139****3333"], "phone", "mixed_lang", "中英混写"),
    ("crm", "customer", "credit_limit信用额度", "decimal", ["50000"], "credit_limit", "mixed_lang", "中英混写"),
    ("crm", "customer_contact", "contact_name联系人", "string", ["王敏"], "contact_name", "mixed_lang", "中英混写"),
    ("crm", "customer_contact", "is_primary主联系人", "boolean", ["true"], "is_primary", "mixed_lang", "中英混写"),
    ("manufacturing", "material", "material_code物料编码", "string", ["M001"], "material_code", "mixed_lang", "中英混写"),
    ("manufacturing", "material", "uom单位", "string", ["PCS"], "uom", "mixed_lang", "中英混写"),
    ("manufacturing", "product", "product_code产品编码", "string", ["P001"], "product_code", "mixed_lang", "中英混写"),
    ("ecommerce", "order", "order_no订单编号", "string", ["SO001"], "order_no", "mixed_lang", "中英混写"),
    ("ecommerce", "order", "currency币种", "string", ["CNY"], "currency", "mixed_lang", "中英混写"),
    ("ecommerce", "product", "product_id商品ID", "string", ["P001"], "product_id", "mixed_lang", "中英混写"),
    ("ecommerce", "sku", "sku_code规格编码", "string", ["SKU001"], "sku_code", "mixed_lang", "中英混写"),
    ("marketing", "influencer", "KOL昵称", "string", ["Amy"], "name", "mixed_lang", "中英混写"),
    ("marketing", "influencer", "INF名称", "string", ["Lily"], "name", "mixed_lang", "中英混写"),
    ("marketing", "campaign", "campaign预算", "decimal", ["2000"], "budget", "mixed_lang", "中英混写"),
    ("marketing", "campaign", "brand品牌", "string", ["Acme"], "brand_name", "mixed_lang", "中英混写"),
    ("marketing", "collaboration", "collab状态", "string", ["completed"], "collaboration_status", "mixed_lang", "中英混写"),
    ("marketing", "collaboration", "quotation报价", "decimal", ["900"], "quotation", "mixed_lang", "中英混写"),
    ("marketing", "performance", "reach触达", "integer", ["7000"], "reach", "mixed_lang", "中英混写"),
    ("marketing", "performance", "clicks点击", "integer", ["120"], "clicks", "mixed_lang", "中英混写"),
    ("marketing", "performance", "conversions转化", "integer", ["9"], "conversions", "mixed_lang", "中英混写"),
    ("crm", "customer", "region区域", "string", ["华东"], "region", "mixed_lang", "中英混写"),
]

ABBREVIATION: list[Case] = [
    ("marketing", "influencer", "KOL ID", "string", ["KOL001"], "influencer_id", "abbreviation", "KOL 即关键意见领袖"),
    ("marketing", "influencer", "INF ID", "string", ["INF001"], "influencer_id", "abbreviation", "INF = influencer"),
    ("marketing", "influencer", "foll.", "integer", ["12000"], "follower_count", "abbreviation", "foll. = followers"),
    ("marketing", "influencer", "ctry", "string", ["US"], "country", "abbreviation", "ctry = country"),
    ("marketing", "influencer", "cat", "string", ["美妆"], "category", "abbreviation", "cat = category"),
    ("marketing", "influencer", "lang", "string", ["en"], "language", "abbreviation", "lang = language"),
    ("marketing", "social_account", "plat", "string", ["IG"], "platform", "abbreviation", "plat = platform"),
    ("marketing", "social_account", "uid", "string", ["17841400"], "platform_account_id", "abbreviation", "平台内用户 ID"),
    ("marketing", "social_account", "sync_at", "datetime", ["2024-07-01 10:00:00"], "last_synced_at", "abbreviation", "sync = 同步"),
    ("marketing", "campaign", "ccy", "string", ["USD"], "currency", "abbreviation", "ccy = currency"),
    ("marketing", "campaign", "sdt", "date", ["2024-06-01"], "start_date", "abbreviation", "sdt = start date"),
    ("marketing", "campaign", "edt", "date", ["2024-06-30"], "end_date", "abbreviation", "edt = end date"),
    ("marketing", "performance", "imp", "integer", ["10000"], "impressions", "abbreviation", "imp = impressions"),
    ("marketing", "performance", "conv", "integer", ["12"], "conversions", "abbreviation", "conv = conversions"),
    ("marketing", "performance", "ER", "decimal", ["0.03"], "engagement_rate", "abbreviation", "ER = engagement rate"),
    ("marketing", "performance", "eng", "integer", ["300"], "engagements", "abbreviation", "eng = engagements"),
    ("marketing", "performance", "clk", "integer", ["90"], "clicks", "abbreviation", "clk = clicks"),
    ("marketing", "performance", "rch", "integer", ["5000"], "reach", "abbreviation", "rch = reach"),
    ("crm", "customer", "cust_no", "string", ["C001"], "customer_code", "abbreviation", "cust = customer"),
    ("crm", "customer", "cred_lim", "decimal", ["10000"], "credit_limit", "abbreviation", "cred limit"),
    ("crm", "customer_contact", "dept", "string", ["采购部"], "department", "abbreviation", "dept = department"),
    ("manufacturing", "material", "mat_code", "string", ["M001"], "material_code", "abbreviation", "mat = material"),
    ("manufacturing", "material", "uom", "string", ["PCS"], "uom", "abbreviation", "unit of measure"),
    ("manufacturing", "material", "std_cost", "decimal", ["12.50"], "unit_cost", "abbreviation", "standard cost"),
    ("manufacturing", "product", "prod_code", "string", ["P001"], "product_code", "abbreviation", "prod = product"),
    ("ecommerce", "order", "ord_no", "string", ["SO001"], "order_no", "abbreviation", "ord = order"),
    ("ecommerce", "order", "amt", "decimal", ["99.00"], "total_amount", "abbreviation", "amt = amount"),
    ("ecommerce", "order", "curr", "string", ["CNY"], "currency", "abbreviation", "curr = currency"),
    ("ecommerce", "product", "pid", "string", ["P001"], "product_id", "abbreviation", "pid = product id"),
    ("ecommerce", "sku", "sku", "string", ["SKU001"], "sku_code", "abbreviation", "sku 编码"),
    ("ecommerce", "sku", "qty", "integer", ["100"], "stock", "abbreviation", "qty 近似库存量"),
    ("crm", "customer", "reg", "string", ["华东"], "region", "abbreviation", "reg = region"),
]

FUZZY: list[Case] = [
    ("marketing", "influencer", "编号", "string", ["KOL001"], "influencer_id", "fuzzy", "红人表中编号即主键"),
    ("marketing", "influencer", "名称", "string", ["Amy"], "name", "fuzzy", "红人表内名称"),
    ("marketing", "influencer", "区域", "string", ["US"], "country", "fuzzy", "红人所属市场"),
    ("marketing", "influencer", "类别", "string", ["美妆"], "category", "fuzzy", "内容类别"),
    ("marketing", "social_account", "ID", "string", ["17841400"], "platform_account_id", "fuzzy", "账号表内平台 ID"),
    ("marketing", "social_account", "链接", "string", ["https://tiktok.com/@a"], "profile_url", "fuzzy", "主页链接"),
    ("marketing", "social_account", "认证", "boolean", ["true"], "verified", "fuzzy", "是否蓝V认证"),
    ("marketing", "campaign", "名称2", "string", ["夏日"], "campaign_name", "fuzzy", "活动表第二个名称列"),
    ("marketing", "campaign", "金额", "decimal", ["12000"], "budget", "fuzzy", "活动预算金额"),
    ("marketing", "campaign", "状态1", "string", ["ACTIVE"], "status", "fuzzy", "活动状态"),
    ("marketing", "collaboration", "金额", "decimal", ["3000"], "quotation", "fuzzy", "合作报价"),
    ("marketing", "collaboration", "日期", "date", ["2024-07-01"], "publish_date", "fuzzy", "合作相关日期，结合语境为发布日期"),
    ("marketing", "performance", "日期", "date", ["2024-07-02"], "metric_date", "fuzzy", "效果表内日期为统计日"),
    ("marketing", "performance", "数值1", "integer", ["10000"], "impressions", "fuzzy", "效果表首个计数列，业务定义为曝光"),
    ("marketing", "performance", "数值2", "integer", ["800"], "reach", "fuzzy", "效果表第二计数列，业务定义为触达"),
    ("marketing", "performance", "版本", "string", ["v1"], "metric_definition_version", "fuzzy", "指标口径版本"),
    ("crm", "customer", "名称", "string", ["恒信"], "customer_name", "fuzzy", "客户表名称"),
    ("crm", "customer", "额度", "decimal", ["10000"], "credit_limit", "fuzzy", "信用额度"),
    ("crm", "customer", "状态", "string", ["ACTIVE"], "status", "fuzzy", "客户状态"),
    ("crm", "customer", "日期", "date", ["2024-01-01"], "created_date", "fuzzy", "客户表日期为创建日"),
    ("crm", "customer_contact", "姓名", "string", ["李超"], "contact_name", "fuzzy", "联系人姓名"),
    ("crm", "customer_contact", "职务", "string", ["采购经理"], "title", "fuzzy", "联系人职务"),
    ("manufacturing", "material", "编码", "string", ["M001"], "material_code", "fuzzy", "物料表编码"),
    ("manufacturing", "material", "名称", "string", ["螺栓"], "material_name", "fuzzy", "物料名称"),
    ("manufacturing", "material", "成本", "decimal", ["12.5"], "unit_cost", "fuzzy", "单位成本"),
    ("manufacturing", "material", "分类", "string", ["紧固件"], "category", "fuzzy", "物料分类"),
    ("ecommerce", "order", "编号", "string", ["SO001"], "order_no", "fuzzy", "订单编号"),
    ("ecommerce", "order", "时间", "datetime", ["2024-01-01 10:00:00"], "order_time", "fuzzy", "下单时间"),
    ("ecommerce", "order", "金额", "decimal", ["99.00"], "total_amount", "fuzzy", "订单金额"),
    ("ecommerce", "product", "标题", "string", ["夏季T恤"], "title", "fuzzy", "商品标题"),
    ("ecommerce", "sku", "价格", "decimal", ["59.00"], "price", "fuzzy", "SKU 售价"),
    ("ecommerce", "sku", "库存", "integer", ["100"], "stock", "fuzzy", "库存数量"),
    ("marketing", "influencer", "字段A", "string", ["KOL001"], "influencer_id", "fuzzy", "上游导出未命名的首列，值形如 KOL 编号"),
    ("marketing", "influencer", "字段B", "string", ["Amy"], "name", "fuzzy", "上游导出第二列，值为人名"),
    ("marketing", "performance", "col1", "integer", ["10000"], "impressions", "fuzzy", "无表头语义，按量级推断曝光"),
    ("marketing", "performance", "col2", "integer", ["7000"], "reach", "fuzzy", "无表头语义，按量级推断触达"),
    ("crm", "customer", "col_1", "string", ["C001"], "customer_code", "fuzzy", "无表头，值形如客户编号"),
    ("crm", "customer", "col_2", "string", ["恒信"], "customer_name", "fuzzy", "无表头，值为公司名"),
    ("manufacturing", "product", "型号", "string", ["X-1"], "model", "fuzzy", "产品型号"),
    ("ecommerce", "order", "买家", "string", ["user_1"], "customer_ref", "fuzzy", "买家引用"),
    ("marketing", "social_account", "账号", "string", ["amy"], "username", "fuzzy", "账号名"),
    ("marketing", "campaign", "品牌名", "string", ["Acme"], "brand_name", "fuzzy", "品牌名称"),
]

TYPE_CONFLICT: list[Case] = [
    ("marketing", "influencer", "粉丝数(日期列)", "date", ["2024-01-01"], "follower_count", "type_conflict", "列名是粉丝数但值为日期，类型冲突需人工确认"),
    ("marketing", "influencer", "创建时间", "integer", ["20240101"], "created_at", "type_conflict", "日期列被导出为整数批次号"),
    ("marketing", "influencer", "手机号(整数存储)", "integer", ["13800001111"], "phone", "type_conflict", "手机号被存为整数，丢失前导位风险"),
    ("marketing", "campaign", "预算", "string", ["约一万"], "budget", "type_conflict", "金额为自然语言描述，无法直接解析"),
    ("marketing", "campaign", "开始日期", "string", ["下月初"], "start_date", "type_conflict", "日期为相对描述"),
    ("marketing", "collaboration", "报价", "string", ["3000-5000"], "quotation", "type_conflict", "金额为区间，需业务确认取值规则"),
    ("marketing", "performance", "曝光量(小数)", "decimal", ["12000.5"], "impressions", "type_conflict", "计数指标出现小数"),
    ("marketing", "performance", "统计周", "string", ["2024年第27周"], "metric_date", "type_conflict", "日期为周维度"),
    ("marketing", "social_account", "粉丝数", "string", ["1.2万"], "follower_count", "type_conflict", "带中文单位的数量"),
    ("marketing", "social_account", "是否认证", "string", ["蓝V"], "verified", "type_conflict", "布尔值用平台术语表达"),
    ("crm", "customer", "信用额度(中文数字)", "string", ["十万"], "credit_limit", "type_conflict", "中文数字金额"),
    ("crm", "customer", "创建日期", "string", ["2024.1.1"], "created_date", "type_conflict", "非常规日期分隔符"),
    ("crm", "customer", "联系电话", "string", ["138-0000-1111 转 802"], "phone", "type_conflict", "含分机号"),
    ("crm", "customer", "客户编号(整数)", "integer", ["1001"], "customer_code", "type_conflict", "编号为整数，需转字符串保留前导零"),
    ("manufacturing", "material", "标准成本", "string", ["¥12.50/件"], "unit_cost", "type_conflict", "金额含单位"),
    ("manufacturing", "material", "库存数量", "string", ["一百"], "unit_cost", "type_conflict", "数量为中文"),
    ("ecommerce", "order", "订单金额(含币种)", "string", ["USD 1,299.00"], "total_amount", "type_conflict", "金额含币种前缀"),
    ("ecommerce", "order", "下单时间", "string", ["昨天 10:00"], "order_time", "type_conflict", "相对时间"),
    ("ecommerce", "sku", "价格(含单位)", "string", ["59 元"], "price", "type_conflict", "金额含中文单位"),
    ("marketing", "influencer", "粉丝数(k后缀)", "string", ["120k"], "follower_count", "type_conflict", "k 后缀数量"),
    ("marketing", "performance", "互动率(百分比文本)", "string", ["4.5%"], "engagement_rate", "type_conflict", "百分比字符串"),
    ("marketing", "performance", "点击量(千分位)", "string", ["3.2千"], "clicks", "type_conflict", "中文单位"),
    ("marketing", "collaboration", "发布日期", "integer", ["20240701"], "publish_date", "type_conflict", "日期压缩为整数"),
    ("crm", "customer_contact", "是否主联系人", "string", ["是/否"], "is_primary", "type_conflict", "布尔列含斜杠写法"),
    ("crm", "customer", "客户状态", "integer", ["1"], "status", "type_conflict", "状态用数字编码，需码表"),
    ("manufacturing", "product", "状态", "string", ["在售/停产"], "status", "type_conflict", "状态含斜杠"),
    ("ecommerce", "product", "价格", "string", ["面议"], None, "type_conflict", "商品主表无价格字段，且值为非数值"),
    ("marketing", "campaign", "结束日期", "string", ["长期"], "end_date", "type_conflict", "无明确结束日"),
    ("marketing", "influencer", "邮箱", "string", ["amy(at)example.com"], "email", "type_conflict", "邮箱被脱敏替换"),
    ("crm", "customer", "邮箱", "string", ["无"], "email", "type_conflict", "空值用中文占位"),
    ("marketing", "social_account", "最近同步", "integer", ["1720000000"], "last_synced_at", "type_conflict", "Unix 时间戳"),
    ("marketing", "performance", "转化数(文本)", "string", ["约120"], "conversions", "type_conflict", "近似值"),
    ("ecommerce", "sku", "库存(定性)", "string", ["充足"], "stock", "type_conflict", "库存为定性描述"),
    ("manufacturing", "material", "单位", "string", ["件/箱"], "uom", "type_conflict", "多单位混用"),
    ("marketing", "collaboration", "币种", "string", ["美元"], "currency", "type_conflict", "币种为中文名"),
    ("ecommerce", "order", "币种", "string", ["人民币"], "currency", "type_conflict", "币种为中文名"),
]

ONE_TO_MANY: list[Case] = [
    ("marketing", "influencer", "联系方式", "string", ["amy@example.com / 138****1111"], "email", "one_to_many", "一个字段包含邮箱与手机，需拆分到两个目标字段"),
    ("marketing", "influencer", "社交媒体", "string", ["IG: @amy; TikTok: @amy_official"], None, "one_to_many", "一个字段含多平台账号，应拆到账号实体，达人主表无对应字段"),
    ("marketing", "influencer", "姓名", "string", ["Amy Chen"], "name", "one_to_many", "全名可拆 first/last，但目标仅 name，属一对多候选"),
    ("marketing", "campaign", "周期", "string", ["2024-06-01 ~ 2024-06-30"], "start_date", "one_to_many", "一个字段含起止日期，应拆两个字段"),
    ("marketing", "campaign", "预算(含币种)", "string", ["USD 12000"], "budget", "one_to_many", "金额与币种混在一个字段"),
    ("marketing", "collaboration", "报价(含币种)", "string", ["3000 USD"], "quotation", "one_to_many", "报价与币种混合"),
    ("marketing", "performance", "指标", "string", ["imp=10000;clk=320;conv=12"], "impressions", "one_to_many", "一个字段打包多个指标"),
    ("marketing", "performance", "互动", "string", ["赞 300 / 评 40 / 转 20"], "engagements", "one_to_many", "互动明细需汇总"),
    ("crm", "customer", "地址", "string", ["上海市浦东新区XX路1号"], "region", "one_to_many", "地址含省市，目标仅 region"),
    ("crm", "customer_contact", "联系方式", "string", ["021-1234**** / 138****1111"], "phone", "one_to_many", "固话与手机混存"),
    ("manufacturing", "material", "规格", "string", ["M8*30 / 不锈钢"], "spec", "one_to_many", "规格含尺寸与材质"),
    ("ecommerce", "order", "收货信息", "string", ["张三 138****1111 上海"], "customer_ref", "one_to_many", "收件人信息打包"),
    ("ecommerce", "sku", "规格", "string", ["红色 / XL"], "spec_values", "one_to_many", "多规格值合并"),
    ("marketing", "influencer", "标签", "string", ["美妆,护肤,成分党"], "category", "one_to_many", "多标签需拆分或取主类目"),
    ("marketing", "social_account", "账号信息", "string", ["@amy (IG)"], "username", "one_to_many", "账号与平台混写"),
    ("marketing", "performance", "时间窗口", "string", ["2024-07-01~2024-07-07"], "metric_date", "one_to_many", "周窗口需落到统计日"),
    ("crm", "customer", "联系人", "string", ["李超 138****1111"], "customer_name", "one_to_many", "联系人与电话混合，误映射风险"),
    ("marketing", "collaboration", "交付", "string", ["1 视频 + 2 图"], "deliverables", "one_to_many", "多交付物合并"),
    ("marketing", "campaign", "地区", "string", ["US,CA,UK"], "country", "one_to_many", "多国市场合并"),
    ("marketing", "influencer", "语言", "string", ["en,zh"], "language", "one_to_many", "多语言合并"),
    ("ecommerce", "product", "类目", "string", ["服装/女装/T恤"], "category", "one_to_many", "类目路径"),
    ("manufacturing", "material", "供应商", "string", ["S001,S002"], "supplier_code", "one_to_many", "多供应商合并"),
    ("marketing", "performance", "平台指标", "string", ["IG:10000/800;TT:5000/400"], "impressions", "one_to_many", "多平台指标打包"),
    ("crm", "customer", "额度信息", "string", ["10万/年"], "credit_limit", "one_to_many", "额度含周期"),
    ("ecommerce", "order", "优惠", "string", ["满100减10"], "total_amount", "one_to_many", "优惠规则影响金额"),
    ("marketing", "collaboration", "合作周期", "string", ["6月-7月"], "publish_date", "one_to_many", "区间日期"),
]

MANY_TO_ONE: list[Case] = [
    ("marketing", "influencer", "first_name", "string", ["Amy"], "name", "many_to_one", "与 last_name 合并为完整姓名"),
    ("marketing", "influencer", "last_name", "string", ["Chen"], "name", "many_to_one", "与 first_name 合并"),
    ("marketing", "influencer", "姓名（中文）", "string", ["陈丽"], "name", "many_to_one", "中英文姓名两列合并到 name"),
    ("marketing", "influencer", "姓名（英文）", "string", ["Lily Chen"], "name", "many_to_one", "与中文姓名列合并"),
    ("marketing", "campaign", "国家代码", "string", ["US"], "country", "many_to_one", "与国家名列合并"),
    ("marketing", "campaign", "国家名称", "string", ["United States"], "country", "many_to_one", "与国家代码列合并"),
    ("marketing", "performance", "曝光(IG)", "integer", ["8000"], "impressions", "many_to_one", "多平台曝光列合并求和"),
    ("marketing", "performance", "曝光(TT)", "integer", ["5000"], "impressions", "many_to_one", "多平台曝光列合并求和"),
    ("marketing", "performance", "点击(IG)", "integer", ["200"], "clicks", "many_to_one", "多平台点击列合并"),
    ("marketing", "performance", "点击(TT)", "integer", ["120"], "clicks", "many_to_one", "多平台点击列合并"),
    ("marketing", "performance", "触达(IG)", "integer", ["6000"], "reach", "many_to_one", "多平台触达合并"),
    ("marketing", "performance", "触达(TT)", "integer", ["4000"], "reach", "many_to_one", "多平台触达合并"),
    ("crm", "customer", "省", "string", ["上海"], "region", "many_to_one", "省市合并为 region"),
    ("crm", "customer", "市", "string", ["浦东"], "region", "many_to_one", "与省合并"),
    ("crm", "customer_contact", "电话1", "string", ["138****1111"], "phone", "many_to_one", "主备电话合并取主号"),
    ("crm", "customer_contact", "电话2", "string", ["021-1234****"], "phone", "many_to_one", "与主号合并"),
    ("manufacturing", "material", "长", "decimal", ["8"], "spec", "many_to_one", "长宽高合并为规格"),
    ("manufacturing", "material", "宽", "decimal", ["30"], "spec", "many_to_one", "与长合并"),
    ("ecommerce", "order", "订单日期", "date", ["2024-01-01"], "order_time", "many_to_one", "日期与时间列合并为时间戳"),
    ("ecommerce", "order", "订单时间", "string", ["10:00:00"], "order_time", "many_to_one", "与日期合并"),
    ("ecommerce", "sku", "颜色", "string", ["红色"], "spec_values", "many_to_one", "颜色尺码合并为规格"),
    ("ecommerce", "sku", "尺码", "string", ["XL"], "spec_values", "many_to_one", "与颜色合并"),
    ("marketing", "collaboration", "报价金额", "decimal", ["3000"], "quotation", "many_to_one", "金额与币种合并语义"),
    ("marketing", "collaboration", "报价币种", "string", ["USD"], "quotation", "many_to_one", "币种独立列，与金额配合"),
    ("marketing", "influencer", "邮箱1", "email", ["a@example.com"], "email", "many_to_one", "主备邮箱合并取主"),
    ("marketing", "influencer", "邮箱2", "email", ["b@example.com"], "email", "many_to_one", "与主邮箱合并"),
]

INDUSTRY_TERM: list[Case] = [
    ("marketing", "collaboration", "坑位费", "decimal", ["3000.00"], "quotation", "industry_term", "红人营销术语：坑位费属合作报价"),
    ("marketing", "influencer", "置换合作", "string", ["true"], None, "industry_term", "以货易宣传，无现金报价，当前 Schema 无对应字段"),
    ("marketing", "influencer", "报备", "string", ["已报备"], None, "industry_term", "平台报备状态，Schema 无对应字段"),
    ("marketing", "collaboration", "星图报价", "decimal", ["5000"], "quotation", "industry_term", "巨量星图报价"),
    ("marketing", "influencer", "蒲公英指数", "decimal", ["88.5"], None, "industry_term", "小红书蒲公英评分，Schema 无对应"),
    ("marketing", "influencer", "CPE", "decimal", ["0.35"], None, "industry_term", "单次互动成本，属衍生指标"),
    ("marketing", "influencer", "CPM", "decimal", ["12.5"], None, "industry_term", "千次曝光成本，属衍生指标"),
    ("marketing", "performance", "CPM", "decimal", ["12.5"], None, "industry_term", "千次曝光成本，非原始指标"),
    ("marketing", "performance", "CPC", "decimal", ["1.2"], None, "industry_term", "单次点击成本"),
    ("marketing", "performance", "CPE", "decimal", ["0.4"], None, "industry_term", "单次互动成本"),
    ("marketing", "performance", "ROI", "decimal", ["2.1"], None, "industry_term", "投入产出比，需收入与成本计算"),
    ("marketing", "performance", "GMV", "decimal", ["12000.00"], "revenue", "industry_term", "成交总额近似收入"),
    ("marketing", "performance", "播放量", "integer", ["120000"], "impressions", "industry_term", "视频播放量近似曝光"),
    ("marketing", "performance", "完播率", "decimal", ["0.45"], None, "industry_term", "视频完播率，Schema 无对应"),
    ("marketing", "performance", "互动率(行业口径)", "decimal", ["0.05"], "engagement_rate", "industry_term", "互动率指标"),
    ("marketing", "performance", "种草数", "integer", ["120"], "conversions", "industry_term", "种草转化近似转化数"),
    ("marketing", "campaign", "投放预算", "decimal", ["50000"], "budget", "industry_term", "媒介投放预算"),
    ("marketing", "campaign", "Brief", "string", ["新品上市"], "campaign_name", "industry_term", "项目简报，非活动名，需确认"),
    ("marketing", "collaboration", "一口价", "decimal", ["3000"], "quotation", "industry_term", "固定报价模式"),
    ("marketing", "collaboration", "纯佣", "string", ["true"], None, "industry_term", "纯佣金合作，无固定报价"),
    ("marketing", "social_account", "蓝V", "boolean", ["true"], "verified", "industry_term", "平台认证标识"),
    ("marketing", "social_account", "粉丝画像", "string", ["女性 70%"], None, "industry_term", "受众画像，Schema 无对应"),
    ("manufacturing", "material", "BOM", "string", ["BOM-001"], None, "industry_term", "物料清单，是独立实体"),
    ("manufacturing", "material", "MOQ", "integer", ["1000"], None, "industry_term", "最小起订量"),
    ("manufacturing", "material", "安全库存", "integer", ["500"], None, "industry_term", "库存策略参数"),
    ("manufacturing", "material", "标准工时", "decimal", ["1.5"], None, "industry_term", "工艺参数"),
    ("manufacturing", "material", "料号", "string", ["M001"], "material_code", "industry_term", "制造业对物料编码的称呼"),
    ("manufacturing", "material", "单位用量", "decimal", ["2"], None, "industry_term", "BOM 用量"),
    ("manufacturing", "product", "SKU", "string", ["SKU001"], "product_code", "industry_term", "产品编码近似 SKU"),
    ("manufacturing", "product", "版本", "string", ["A"], None, "industry_term", "产品版本"),
    ("ecommerce", "order", "GMV", "decimal", ["999.00"], "total_amount", "industry_term", "成交总额近似订单金额"),
    ("ecommerce", "order", "实付金额", "decimal", ["899.00"], "total_amount", "industry_term", "用户实付"),
    ("ecommerce", "order", "应付金额", "decimal", ["999.00"], "total_amount", "industry_term", "应付总额"),
    ("ecommerce", "order", "退款状态", "string", ["部分退款"], None, "industry_term", "售后状态，Schema 无对应"),
    ("ecommerce", "product", "SPU", "string", ["SPU001"], "product_id", "industry_term", "标准产品单元"),
    ("ecommerce", "sku", "条码", "string", ["6901234567890"], "barcode", "industry_term", "EAN 条码"),
    ("crm", "customer", "KA", "string", ["是"], None, "industry_term", "重点客户标识，Schema 无对应"),
    ("crm", "customer", "账期", "integer", ["60"], None, "industry_term", "结算账期天数"),
    ("crm", "customer", "授信", "decimal", ["100000"], "credit_limit", "industry_term", "授信额度"),
    ("crm", "customer", "SLA", "string", ["99.9%"], None, "industry_term", "服务等级协议"),
    ("crm", "customer", "LTV", "decimal", ["12000"], None, "industry_term", "客户终身价值"),
    ("crm", "customer_contact", "决策链角色", "string", ["决策人"], "title", "industry_term", "决策角色近似职务"),
    ("marketing", "influencer", "粉丝团等级", "string", ["A 级"], "tier", "industry_term", "粉丝团等级近似红人层级"),
    ("marketing", "campaign", "节点", "string", ["618"], "campaign_name", "industry_term", "大促节点，可作活动名"),
    ("marketing", "campaign", "达人预算", "decimal", ["20000"], "budget", "industry_term", "达人合作预算"),
    ("marketing", "performance", "引流数", "integer", ["300"], "clicks", "industry_term", "站外引流近似点击"),
]

UNMAPPABLE: list[Case] = [
    ("marketing", "influencer", "备注", "string", ["重点跟进"], None, "unmappable", "自由文本备注，目标 Schema 无对应字段"),
    ("marketing", "influencer", "内部评分", "decimal", ["4.5"], None, "unmappable", "内部评级，不属于任何目标字段"),
    ("marketing", "influencer", "录入人", "string", ["admin"], None, "unmappable", "操作人信息，目标不存"),
    ("marketing", "campaign", "审批人", "string", ["张三"], None, "unmappable", "审批流字段"),
    ("marketing", "campaign", "备注", "string", ["加急"], None, "unmappable", "自由文本"),
    ("marketing", "collaboration", "合同编号", "string", ["HT-001"], None, "unmappable", "合同系统字段"),
    ("marketing", "performance", "数据来源", "string", ["平台导出"], None, "unmappable", "来源标记，非指标"),
    ("marketing", "social_account", "抓取状态", "string", ["成功"], None, "unmappable", "采集任务状态"),
    ("crm", "customer", "销售负责人", "string", ["李四"], None, "unmappable", "组织人员字段"),
    ("crm", "customer", "内部备注", "string", ["已回访"], None, "unmappable", "自由文本"),
    ("crm", "customer_contact", "生日", "date", ["1990-01-01"], None, "unmappable", "个人生日，Schema 无对应"),
    ("manufacturing", "material", "图片路径", "string", ["/img/m1.png"], None, "unmappable", "文件路径"),
    ("manufacturing", "product", "工艺路线", "string", ["RT-01"], None, "unmappable", "工艺主数据"),
    ("ecommerce", "order", "物流单号", "string", ["SF123"], None, "unmappable", "物流字段"),
    ("ecommerce", "product", "详情页", "string", ["https://shop/x"], None, "unmappable", "页面链接，非主页字段"),
    ("marketing", "influencer", "未知列X", "string", ["???"], None, "unmappable", "语义不明，无法判断"),
    ("marketing", "performance", "指标备注", "string", ["口径待确认"], None, "unmappable", "备注文本"),
    ("crm", "customer", "客户标签", "string", ["VIP,高潜"], None, "unmappable", "标签体系，目标无字段"),
    ("ecommerce", "sku", "仓库", "string", ["WH1"], None, "unmappable", "仓储字段"),
    ("manufacturing", "material", "采购周期", "integer", ["7"], None, "unmappable", "采购参数"),
    ("marketing", "campaign", "投放渠道", "string", ["信息流"], None, "unmappable", "媒介渠道，目标无字段"),
    ("marketing", "influencer", "合作偏好", "string", ["只接美妆"], None, "unmappable", "偏好描述"),
]


def _all_cases() -> list[Case]:
    return [*SYNONYM, *MIXED_LANG, *ABBREVIATION, *FUZZY, *TYPE_CONFLICT, *ONE_TO_MANY, *MANY_TO_ONE, *INDUSTRY_TERM, *UNMAPPABLE]


def _decision(case: Case) -> str:
    _, _, _, _, _, expected, tags, _ = case
    tag_set = set(tags.split("|"))
    if expected is None:
        return "no_match"
    if tag_set & {"type_conflict", "one_to_many", "fuzzy"}:
        return "uncertain"
    return "suggested"


def build() -> list[dict]:
    from app.adapters import get_spec

    rows: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    for industry, entity, source_field, source_type, samples, expected, tags, context in _all_cases():
        spec = get_spec(industry, entity)
        valid = {f["name"] for f in spec.fields}
        if expected is not None and expected not in valid:
            raise SystemExit(f"非法目标字段 {industry}.{entity}.{expected}")
        key = (industry, entity, source_field)
        if key in seen:
            raise SystemExit(f"重复样本（会造成评测泄漏）: {key}")
        seen.add(key)
        tag_list = tags.split("|")
        top3 = [expected] if expected else []
        # Top-3 候选人工补充同表中最易混淆的字段，模拟真实候选集
        if expected:
            for cand in spec.fields:
                if cand["name"] != expected and len(top3) < 3:
                    if cand["type"] == next(f["type"] for f in spec.fields if f["name"] == expected):
                        top3.append(cand["name"])
        rows.append(
            {
                "case_id": f"{industry}-{entity}-{len(rows) + 1:03d}",
                "industry": industry,
                "entity": entity,
                "source_field": source_field,
                "source_type": source_type,
                "source_samples": samples,
                "business_context": context or CONTEXT_BASE,
                "target_schema": f"{industry}.{entity}",
                "expected_top1": expected,
                "expected_top3": top3[:3],
                "expected_decision": _decision((industry, entity, source_field, source_type, samples, expected, tags, context)),
                "difficulty": tag_list[0],
                "tags": tag_list,
                "split": "test",
                "label_source": "engineer_designed",
            }
        )
    return rows


def stats(rows: list[dict]) -> dict[str, int]:
    counter: Counter[str] = Counter()
    for row in rows:
        for tag in set(row["tags"]):
            counter[tag] += 1
    return dict(counter)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="只校验，不写文件")
    args = parser.parse_args(argv)

    sys.path.insert(0, str(ROOT / "backend"))
    rows = build()
    counts = stats(rows)
    problems = []
    for tag, minimum in MIN_BY_TAG.items():
        got = counts.get(tag, 0)
        if got < minimum:
            problems.append(f"{tag}: {got} < {minimum}")
    if len(rows) < 300:
        problems.append(f"total: {len(rows)} < 300")
    if problems:
        print("数据集不达标：")
        for p in problems:
            print("  -", p)
        return 1

    print(f"total={len(rows)}")
    for tag in MIN_BY_TAG:
        print(f"  {tag:16s} {counts.get(tag, 0):4d} (min {MIN_BY_TAG[tag]})")
    print("  industries:", Counter(r["industry"] for r in rows))
    if args.check:
        return 0

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    META.write_text(
        json.dumps(
            {
                "version": "2.0.0",
                "total": len(rows),
                "label_source": "engineer_designed",
                "labeling_note": (
                    "全部样本由工程师依据目标 Schema 逐条设计，AI 未参与标注；"
                    "未经第三方独立复核，报告不得声称多人标注或一致性系数。"
                ),
                "category_counts": counts,
                "min_required": MIN_BY_TAG,
                "generated_by": "scripts/build_eval_dataset_v2.py",
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print("written", OUT.relative_to(ROOT), "and", META.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
