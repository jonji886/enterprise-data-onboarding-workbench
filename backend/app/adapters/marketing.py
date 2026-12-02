"""Influencer marketing adapter: multi-platform accounts, campaigns, collaboration, performance.

业务口径（重要，勿随意更改）：
- 一个达人可有多个平台账号，账号是独立实体，不合并成字段。
- 一个活动包含多个合作；一个达人可参与多个活动。
- 一次合作可有多条效果记录（按平台 + 统计日期）。
- 金额一律 decimal(18,2)，币种单独存储；不做隐式汇率换算。
- 效果指标必须带 metric_date 与 metric_definition_version，跨口径不可直接比较。
"""

from __future__ import annotations

from app.adapters.base import EntitySpec, f, tr, vr

PLATFORMS = ["Instagram", "TikTok", "YouTube", "Xiaohongshu", "Facebook"]
CURRENCIES = ["USD", "EUR", "CNY"]
COLLAB_STATUS = ["PENDING", "CONFIRMED", "IN_PROGRESS", "DELIVERED", "COMPLETED", "CANCELLED"]
CAMPAIGN_STATUS = ["DRAFT", "ACTIVE", "PAUSED", "COMPLETED", "CANCELLED"]

INFLUENCER = EntitySpec(
    industry="marketing",
    entity="influencer",
    name="红人档案",
    description="跨平台红人主档。账号、合作、效果分别是独立实体。",
    fields=[
        f("influencer_id", "string", required=True, max_length=40,
          aliases=["红人ID", "达人ID", "达人编号", "红人编号", "KOL ID", "influencer_id", "creator_id"]),
        f("name", "string", required=True, max_length=120,
          aliases=["红人名称", "达人姓名", "姓名", "昵称", "name", "creator_name", "influencer_name"]),
        f("country", "string", max_length=60,
          aliases=["国家", "地区", "市场", "country", "region", "market"]),
        f("email", "email", pii=True,
          aliases=["邮箱", "联系邮箱", "电子邮箱", "email", "e-mail", "contact_email"]),
        f("phone", "phone", pii=True,
          aliases=["手机", "手机号", "电话", "联系电话", "phone", "mobile", "tel"]),
        f("category", "string", max_length=80,
          aliases=["领域", "内容领域", "类目", "垂类", "category", "vertical"]),
        f("language", "string", max_length=40,
          aliases=["语言", "内容语言", "language", "lang"]),
        f("follower_count", "integer",
          aliases=["粉丝数", "粉丝量", "粉丝", "followers", "fans", "follower_count"]),
        # 历史字段：保留红人层级，避免丢失既有能力
        f("tier", "string", max_length=20, aliases=["层级", "红人层级", "tier", "level"]),
        f("created_at", "date", aliases=["创建日期", "创建时间", "入库时间", "created_at", "create_time"]),
    ],
    natural_key=["influencer_id"],
    aliases={
        "influencer_id": ["红人ID", "达人ID", "KOL ID", "creator_id"],
        "name": ["红人名称", "达人姓名", "昵称", "creator_name"],
        "country": ["国家", "地区", "market", "region"],
        "email": ["邮箱", "联系邮箱", "contact_email"],
        "phone": ["手机号", "联系电话", "mobile"],
        "follower_count": ["粉丝数", "粉丝量", "fans"],
        "created_at": ["创建日期", "入库时间"],
    },
    transform_rules=[
        tr("influencer_id", "trim", priority=10),
        tr("name", "trim", priority=10),
        tr("email", "lower", priority=10),
        tr("phone", "phone_normalize", priority=10),
        tr("tier", "upper", priority=10),
        tr("category", "trim", priority=10),
        tr("language", "lower", priority=10),
        tr("created_at", "date_parse", {"formats": ["%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%Y%m%d"]}, priority=10),
    ],
    validation_rules=[
        vr("INF-REQ-ID", "红人ID必填", "required", ["influencer_id"]),
        vr("INF-REQ-NAME", "红人名称必填", "required", ["name"]),
        vr("INF-UNQ-ID", "红人ID唯一", "unique", ["influencer_id"]),
        vr("INF-ENUM-TIER", "红人层级合法", "enum", ["tier"],
           {"allowed": ["MEGA", "MACRO", "MID", "MICRO", "NANO"]}, "WARNING"),
        vr("INF-FMT-EMAIL", "邮箱格式", "regex", ["email"],
           {"pattern": r"^[^@\s]+@[^@\s]+\.[^@\s]+$"}, "WARNING"),
        vr("INF-RNG-FOLLOWERS", "粉丝数非负", "range", ["follower_count"], {"min": 0}, "ERROR"),
    ],
)

SOCIAL_ACCOUNT = EntitySpec(
    industry="marketing",
    entity="social_account",
    name="社媒账号",
    description="达人在各平台的账号，一人多平台；platform_account_id 是跨系统稳定标识。",
    fields=[
        f("account_id", "string", required=True, max_length=60,
          aliases=["账号ID", "account_id", "social_account_id"]),
        f("influencer_id", "string", required=True, max_length=40,
          aliases=["红人ID", "达人ID", "influencer_id"]),
        f("platform", "string", required=True, max_length=30,
          aliases=["平台", "渠道", "platform", "channel"]),
        f("platform_account_id", "string", max_length=80,
          aliases=["平台账号ID", "平台内ID", "platform_account_id", "uid", "platform_uid"]),
        f("username", "string", max_length=120,
          aliases=["账号", "账号名", "用户名", "handle", "username", "account_name"]),
        f("profile_url", "string", max_length=300,
          aliases=["主页链接", "主页", "profile_url", "url", "link"]),
        f("follower_count", "integer",
          aliases=["粉丝数", "粉丝量", "粉丝", "followers", "fans"]),
        f("verified", "boolean", aliases=["是否认证", "认证", "verified", "is_verified"]),
        f("last_synced_at", "datetime",
          aliases=["最近同步时间", "同步时间", "last_synced_at", "synced_at", "update_time"]),
        # 历史字段：账号维度互动率，保留以兼容既有数据
        f("engagement_rate", "decimal", precision=8, scale=4,
          aliases=["互动率", "engagement_rate", "er"]),
    ],
    natural_key=["account_id"],
    aliases={
        "platform": ["平台", "渠道", "channel"],
        "platform_account_id": ["平台账号ID", "uid", "platform_uid"],
        "username": ["账号名", "handle"],
        "profile_url": ["主页链接", "profile_link"],
        "verified": ["是否认证", "is_verified"],
        "last_synced_at": ["最近同步时间", "synced_at"],
    },
    transform_rules=[
        tr("account_id", "trim", priority=10),
        tr("influencer_id", "trim", priority=10),
        tr("platform", "enum_map", {"case_insensitive": True, "mapping": {
            "ig": "Instagram", "instagram": "Instagram", "ins": "Instagram",
            "tiktok": "TikTok", "tk": "TikTok", "抖音": "TikTok",
            "yt": "YouTube", "youtube": "YouTube",
            "xhs": "Xiaohongshu", "小红书": "Xiaohongshu", "red": "Xiaohongshu",
            "fb": "Facebook", "facebook": "Facebook",
        }}, priority=10),
        tr("verified", "enum_map", {"case_insensitive": True, "mapping": {
            "蓝v": "true", "已认证": "true", "认证": "true", "是": "true", "y": "true",
            "未认证": "false", "否": "false", "n": "false",
        }}, priority=5),
        tr("verified", "boolean_parse", priority=10),
        tr("engagement_rate", "number_parse", {"percent": True, "quantize": "0.0001", "default": "0"}, priority=10),
        tr("last_synced_at", "date_parse", {"as_datetime": True, "formats": [
            "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y/%m/%d %H:%M", "%Y-%m-%d"]}, priority=10),
    ],
    validation_rules=[
        vr("SOC-REQ-ID", "账号ID必填", "required", ["account_id"]),
        vr("SOC-UNQ-ID", "账号ID唯一", "unique", ["account_id"]),
        vr("SOC-FK-INF", "红人必须存在", "foreign_key", ["influencer_id"],
           {"ref_table": "tgt_marketing_influencer", "ref_column": "influencer_id"}, "ERROR"),
        vr("SOC-ENUM-PLATFORM", "平台合法", "enum", ["platform"], {"allowed": PLATFORMS}, "ERROR"),
        vr("SOC-RNG-ER", "互动率区间", "range", ["engagement_rate"], {"min": 0, "max": 1}, "WARNING"),
    ],
)

CAMPAIGN = EntitySpec(
    industry="marketing",
    entity="campaign",
    name="营销活动",
    description="品牌营销活动与预算，金额与币种分离存储。",
    fields=[
        f("campaign_id", "string", required=True, max_length=40,
          aliases=["活动ID", "campaign_id", "campaign_code"]),
        f("campaign_name", "string", required=True, max_length=160,
          aliases=["活动名称", "营销活动名称", "name", "campaign_name"]),
        f("brand_name", "string", max_length=80, aliases=["品牌", "品牌名", "brand", "brand_name"]),
        f("country", "string", max_length=60, aliases=["国家", "地区", "市场", "country", "market"]),
        f("budget", "decimal", precision=18, scale=2, aliases=["预算", "活动预算", "budget"]),
        f("currency", "string", max_length=8, aliases=["币种", "货币", "currency", "ccy"]),
        f("start_date", "date", aliases=["开始日期", "投放开始", "start_date"]),
        f("end_date", "date", aliases=["结束日期", "投放结束", "end_date"]),
        f("status", "string", max_length=20, aliases=["状态", "活动状态", "status"]),
    ],
    natural_key=["campaign_id"],
    aliases={
        "campaign_name": ["活动名称", "name"],
        "brand_name": ["品牌", "brand"],
        "budget": ["预算", "budget_amount"],
        "currency": ["币种", "ccy"],
        "status": ["活动状态", "campaign_status"],
    },
    transform_rules=[
        tr("campaign_id", "trim", priority=10),
        tr("brand_name", "trim", priority=10),
        tr("budget", "currency_parse", {"quantize": "0.01", "default": "0"}, priority=10),
        tr("currency", "upper", priority=10),
        tr("start_date", "date_parse", {"formats": ["%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%Y%m%d"]}, priority=10),
        tr("end_date", "date_parse", {"formats": ["%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%Y%m%d"]}, priority=10),
        tr("status", "enum_map", {"case_insensitive": True, "mapping": {
            "draft": "DRAFT", "草稿": "DRAFT",
            "active": "ACTIVE", "进行中": "ACTIVE", "上线": "ACTIVE",
            "paused": "PAUSED", "暂停": "PAUSED",
            "completed": "COMPLETED", "已结束": "COMPLETED", "完成": "COMPLETED",
            "cancelled": "CANCELLED", "canceled": "CANCELLED", "已取消": "CANCELLED",
        }}, priority=10),
    ],
    validation_rules=[
        vr("CAM-REQ-ID", "活动ID必填", "required", ["campaign_id"]),
        vr("CAM-REQ-NAME", "活动名称必填", "required", ["campaign_name"]),
        vr("CAM-UNQ-ID", "活动ID唯一", "unique", ["campaign_id"]),
        vr("CAM-ENUM-STATUS", "活动状态合法", "enum", ["status"], {"allowed": CAMPAIGN_STATUS}, "WARNING"),
        vr("CAM-ENUM-CCY", "币种合法", "enum", ["currency"], {"allowed": CURRENCIES}, "WARNING"),
        vr("CAM-RNG-BUDGET", "预算非负", "range", ["budget"], {"min": 0}, "ERROR"),
        vr("CAM-CROSS-DATE", "结束日期不早于开始日期", "cross_field", ["start_date", "end_date"],
           {"expression": "end_date >= start_date"}, "ERROR"),
    ],
)

COLLABORATION = EntitySpec(
    industry="marketing",
    entity="collaboration",
    name="红人合作",
    description="活动与达人的合作订单；报价按币种记录，不做隐式汇率换算。",
    fields=[
        f("collaboration_id", "string", required=True, max_length=60,
          aliases=["合作ID", "合作编号", "collaboration_id", "order_id"]),
        f("campaign_id", "string", required=True, max_length=40,
          aliases=["活动ID", "campaign_id"]),
        f("influencer_id", "string", required=True, max_length=40,
          aliases=["红人ID", "达人ID", "influencer_id"]),
        f("quotation", "decimal", precision=18, scale=2,
          aliases=["报价", "合作费用", "费用", "quotation", "fee", "price"]),
        f("currency", "string", max_length=8, aliases=["币种", "货币", "currency", "ccy"]),
        f("collaboration_status", "string", max_length=20,
          aliases=["合作状态", "状态", "collaboration_status", "status"]),
        f("publish_date", "date", aliases=["发布日期", "上线日期", "publish_date", "post_date"]),
        f("deliverables", "string", max_length=300,
          aliases=["交付物", "内容形式", "deliverables", "deliverable"]),
    ],
    natural_key=["collaboration_id"],
    aliases={
        "quotation": ["报价", "费用", "fee"],
        "collaboration_status": ["合作状态", "status"],
        "publish_date": ["发布日期", "post_date"],
        "deliverables": ["交付物", "内容形式"],
    },
    transform_rules=[
        tr("collaboration_id", "trim", priority=10),
        tr("quotation", "currency_parse", {"quantize": "0.01", "default": "0"}, priority=10),
        tr("currency", "upper", priority=10),
        tr("collaboration_status", "enum_map", {"case_insensitive": True, "mapping": {
            "pending": "PENDING", "待确认": "PENDING", "待定": "PENDING",
            "confirmed": "CONFIRMED", "已确认": "CONFIRMED",
            "in_progress": "IN_PROGRESS", "进行中": "IN_PROGRESS", "执行中": "IN_PROGRESS",
            "delivered": "DELIVERED", "已交付": "DELIVERED",
            "completed": "COMPLETED", "已完成": "COMPLETED", "完成": "COMPLETED",
            "cancelled": "CANCELLED", "canceled": "CANCELLED", "已取消": "CANCELLED",
        }}, priority=10),
        tr("publish_date", "date_parse", {"formats": ["%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%Y%m%d"]}, priority=10),
    ],
    validation_rules=[
        vr("COL-REQ-ID", "合作ID必填", "required", ["collaboration_id"]),
        vr("COL-UNQ-ID", "合作ID唯一", "unique", ["collaboration_id"]),
        vr("COL-FK-CAM", "活动必须存在", "foreign_key", ["campaign_id"],
           {"ref_table": "tgt_marketing_campaign", "ref_column": "campaign_id"}, "ERROR"),
        vr("COL-FK-INF", "红人必须存在", "foreign_key", ["influencer_id"],
           {"ref_table": "tgt_marketing_influencer", "ref_column": "influencer_id"}, "ERROR"),
        vr("COL-ENUM-STATUS", "合作状态合法", "enum", ["collaboration_status"],
           {"allowed": COLLAB_STATUS}, "WARNING"),
        vr("COL-RNG-QUOTE", "报价非负", "range", ["quotation"], {"min": 0}, "ERROR"),
    ],
)

PERFORMANCE = EntitySpec(
    industry="marketing",
    entity="performance",
    name="营销效果",
    description="合作维度的效果指标。跨平台/跨口径不可直接比较，必须带统计日期与指标定义版本。",
    fields=[
        f("performance_id", "string", required=True, max_length=60,
          aliases=["效果ID", "记录ID", "performance_id", "record_id", "metric_id"]),
        f("collaboration_id", "string", required=True, max_length=60,
          aliases=["合作ID", "collaboration_id"]),
        f("platform", "string", max_length=30, aliases=["平台", "渠道", "platform", "channel"]),
        f("impressions", "integer", aliases=["曝光", "曝光量", "展示量", "impressions", "imp"]),
        f("reach", "integer", aliases=["触达", "触达人数", "覆盖人数", "reach"]),
        f("clicks", "integer", aliases=["点击", "点击量", "clicks"]),
        f("engagements", "integer", aliases=["互动", "互动量", "engagements", "engagement"]),
        f("conversions", "integer", aliases=["转化", "转化数", "conversions", "conv"]),
        f("engagement_rate", "decimal", precision=8, scale=4,
          aliases=["互动率", "engagement_rate", "er"]),
        f("metric_date", "date", aliases=["统计日期", "指标日期", "metric_date", "date"]),
        f("metric_definition_version", "string", max_length=40,
          aliases=["指标口径版本", "指标版本", "metric_definition_version", "metric_version"]),
        # 历史字段：收入，保留以兼容既有电商/营销数据
        f("revenue", "decimal", precision=18, scale=2, aliases=["收入", "GMV", "revenue"]),
    ],
    natural_key=["performance_id"],
    aliases={
        "impressions": ["曝光量", "展示量", "imp"],
        "reach": ["触达人数", "覆盖人数"],
        "engagements": ["互动量", "engagement"],
        "engagement_rate": ["互动率", "er"],
        "metric_date": ["统计日期", "指标日期"],
        "metric_definition_version": ["指标口径版本", "指标版本"],
    },
    transform_rules=[
        tr("performance_id", "trim", priority=10),
        tr("collaboration_id", "trim", priority=10),
        tr("platform", "enum_map", {"case_insensitive": True, "mapping": {
            "ig": "Instagram", "instagram": "Instagram", "ins": "Instagram",
            "tiktok": "TikTok", "抖音": "TikTok",
            "yt": "YouTube", "youtube": "YouTube",
            "xhs": "Xiaohongshu", "小红书": "Xiaohongshu",
            "fb": "Facebook", "facebook": "Facebook",
        }}, priority=10),
        tr("engagement_rate", "number_parse", {"percent": True, "quantize": "0.0001", "default": "0"}, priority=10),
        tr("revenue", "currency_parse", {"quantize": "0.01", "default": "0"}, priority=10),
        tr("metric_date", "date_parse", {"formats": ["%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%Y%m%d"]}, priority=10),
        tr("metric_definition_version", "default", {"value": "v1"}, priority=50),
    ],
    validation_rules=[
        vr("PRF-REQ-ID", "效果ID必填", "required", ["performance_id"]),
        vr("PRF-UNQ-ID", "效果ID唯一", "unique", ["performance_id"]),
        vr("PRF-FK-COL", "合作必须存在", "foreign_key", ["collaboration_id"],
           {"ref_table": "tgt_marketing_collaboration", "ref_column": "collaboration_id"}, "ERROR"),
        vr("PRF-REQ-DATE", "统计日期必填", "required", ["metric_date"]),
        vr("PRF-CROSS-CLICK", "点击不得超过曝光", "cross_field", ["impressions", "clicks"],
           {"expression": "clicks <= impressions"}, "WARNING"),
        vr("PRF-CROSS-REACH", "触达不得超过曝光", "cross_field", ["impressions", "reach"],
           {"expression": "reach <= impressions"}, "WARNING"),
        vr("PRF-RNG-ER", "互动率区间", "range", ["engagement_rate"], {"min": 0, "max": 1}, "WARNING"),
        vr("PRF-RNG-REV", "收入非负", "range", ["revenue"], {"min": 0}),
    ],
)

SPECS = [INFLUENCER, SOCIAL_ACCOUNT, CAMPAIGN, COLLABORATION, PERFORMANCE]
