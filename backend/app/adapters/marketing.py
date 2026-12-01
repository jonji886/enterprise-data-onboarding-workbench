"""Influencer marketing adapter: multi-platform accounts, campaigns, performance."""

from __future__ import annotations

from app.adapters.base import EntitySpec, f, tr, vr

INFLUENCER = EntitySpec(
    industry="marketing",
    entity="influencer",
    name="红人档案",
    description="跨平台红人主档。",
    fields=[
        f("influencer_id", "string", required=True, max_length=40, aliases=["红人ID", "红人编号", "influencer_id"]),
        f("name", "string", required=True, max_length=120, aliases=["红人名称", "姓名", "name", "昵称"]),
        f("tier", "string", max_length=20, aliases=["层级", "红人层级", "tier", "level"]),
        f("category", "string", max_length=80, aliases=["领域", "内容领域", "category", "类目"]),
        f("region", "string", max_length=60, aliases=["地区", "国家", "region", "market"]),
        f("contact_email", "email", pii=True, aliases=["邮箱", "联系邮箱", "email"]),
    ],
    natural_key=["influencer_id"],
    transform_rules=[
        tr("influencer_id", "trim", priority=10),
        tr("name", "trim", priority=10),
        tr("tier", "upper", priority=10),
        tr("contact_email", "lower", priority=10),
    ],
    validation_rules=[
        vr("INF-REQ-ID", "红人ID必填", "required", ["influencer_id"]),
        vr("INF-UNQ-ID", "红人ID唯一", "unique", ["influencer_id"]),
        vr("INF-ENUM-TIER", "红人层级合法", "enum", ["tier"],
           {"allowed": ["MEGA", "MACRO", "MID", "MICRO", "NANO"]}, "WARNING"),
    ],
)

SOCIAL_ACCOUNT = EntitySpec(
    industry="marketing",
    entity="social_account",
    name="社媒账号",
    description="红人在各平台的账号，一人多平台。",
    fields=[
        f("account_id", "string", required=True, max_length=60, aliases=["账号ID", "account_id"]),
        f("influencer_id", "string", required=True, max_length=40, aliases=["红人ID", "influencer_id"]),
        f("platform", "string", required=True, max_length=30, aliases=["平台", "platform", "渠道"]),
        f("handle", "string", max_length=120, aliases=["账号", "账号名", "handle", "username"]),
        f("followers", "integer", aliases=["粉丝数", "粉丝", "followers", "fans"]),
        f("engagement_rate", "decimal", precision=8, scale=4, aliases=["互动率", "engagement_rate"]),
    ],
    natural_key=["account_id"],
    transform_rules=[
        tr("account_id", "trim", priority=10),
        tr("influencer_id", "trim", priority=10),
        tr("platform", "enum_map", {"case_insensitive": True, "mapping": {
            "ig": "Instagram", "instagram": "Instagram", "tiktok": "TikTok", "tk": "TikTok",
            "yt": "YouTube", "youtube": "YouTube", "xhs": "Xiaohongshu", "小红书": "Xiaohongshu",
        }}, priority=10),
        tr("engagement_rate", "number_parse", {"percent": True, "quantize": "0.0001", "default": "0"}, priority=10),
    ],
    validation_rules=[
        vr("SOC-REQ-ID", "账号ID必填", "required", ["account_id"]),
        vr("SOC-UNQ-ID", "账号ID唯一", "unique", ["account_id"]),
        vr("SOC-FK-INF", "红人必须存在", "foreign_key", ["influencer_id"],
           {"ref_table": "tgt_marketing_influencer", "ref_column": "influencer_id"}, "ERROR"),
        vr("SOC-RNG-ER", "互动率区间", "range", ["engagement_rate"], {"min": 0, "max": 1}, "WARNING"),
    ],
)

CAMPAIGN = EntitySpec(
    industry="marketing",
    entity="campaign",
    name="营销活动",
    description="品牌营销活动与预算。",
    fields=[
        f("campaign_id", "string", required=True, max_length=40, aliases=["活动ID", "campaign_id"]),
        f("brand", "string", max_length=80, aliases=["品牌", "brand"]),
        f("name", "string", required=True, max_length=160, aliases=["活动名称", "name", "campaign_name"]),
        f("start_date", "date", aliases=["开始日期", "start_date"]),
        f("end_date", "date", aliases=["结束日期", "end_date"]),
        f("budget", "decimal", precision=18, scale=2, aliases=["预算", "budget"]),
    ],
    natural_key=["campaign_id"],
    transform_rules=[
        tr("campaign_id", "trim", priority=10),
        tr("budget", "currency_parse", {"quantize": "0.01", "default": "0"}, priority=10),
        tr("start_date", "date_parse", {"formats": ["%Y-%m-%d", "%Y/%m/%d"]}, priority=10),
        tr("end_date", "date_parse", {"formats": ["%Y-%m-%d", "%Y/%m/%d"]}, priority=10),
    ],
    validation_rules=[
        vr("CAM-REQ-ID", "活动ID必填", "required", ["campaign_id"]),
        vr("CAM-UNQ-ID", "活动ID唯一", "unique", ["campaign_id"]),
        vr("CAM-CROSS-DATE", "结束日期不早于开始日期", "cross_field", ["start_date", "end_date"],
           {"expression": "end_date >= start_date"}, "ERROR"),
    ],
)

COLLABORATION = EntitySpec(
    industry="marketing",
    entity="collaboration",
    name="红人合作",
    description="活动与红人的合作订单。",
    fields=[
        f("collaboration_id", "string", required=True, max_length=60, aliases=["合作ID", "collaboration_id"]),
        f("campaign_id", "string", required=True, max_length=40, aliases=["活动ID", "campaign_id"]),
        f("influencer_id", "string", required=True, max_length=40, aliases=["红人ID", "influencer_id"]),
        f("fee", "decimal", precision=18, scale=2, aliases=["合作费用", "费用", "fee"]),
        f("status", "string", max_length=20, aliases=["状态", "status"]),
    ],
    natural_key=["collaboration_id"],
    transform_rules=[
        tr("collaboration_id", "trim", priority=10),
        tr("fee", "currency_parse", {"quantize": "0.01", "default": "0"}, priority=10),
        tr("status", "upper", priority=10),
    ],
    validation_rules=[
        vr("COL-REQ-ID", "合作ID必填", "required", ["collaboration_id"]),
        vr("COL-UNQ-ID", "合作ID唯一", "unique", ["collaboration_id"]),
        vr("COL-FK-CAM", "活动必须存在", "foreign_key", ["campaign_id"],
           {"ref_table": "tgt_marketing_campaign", "ref_column": "campaign_id"}, "ERROR"),
        vr("COL-FK-INF", "红人必须存在", "foreign_key", ["influencer_id"],
           {"ref_table": "tgt_marketing_influencer", "ref_column": "influencer_id"}, "ERROR"),
    ],
)

PERFORMANCE = EntitySpec(
    industry="marketing",
    entity="performance",
    name="营销效果",
    description="合作维度的效果指标，含指标口径校验。",
    fields=[
        f("record_id", "string", required=True, max_length=60, aliases=["记录ID", "record_id"]),
        f("collaboration_id", "string", required=True, max_length=60, aliases=["合作ID", "collaboration_id"]),
        f("impressions", "integer", aliases=["曝光", "曝光量", "impressions"]),
        f("clicks", "integer", aliases=["点击", "点击量", "clicks"]),
        f("conversions", "integer", aliases=["转化", "转化数", "conversions"]),
        f("revenue", "decimal", precision=18, scale=2, aliases=["收入", "GMV", "revenue"]),
    ],
    natural_key=["record_id"],
    transform_rules=[
        tr("record_id", "trim", priority=10),
        tr("revenue", "currency_parse", {"quantize": "0.01", "default": "0"}, priority=10),
    ],
    validation_rules=[
        vr("PRF-REQ-ID", "记录ID必填", "required", ["record_id"]),
        vr("PRF-UNQ-ID", "记录ID唯一", "unique", ["record_id"]),
        vr("PRF-FK-COL", "合作必须存在", "foreign_key", ["collaboration_id"],
           {"ref_table": "tgt_marketing_collaboration", "ref_column": "collaboration_id"}, "ERROR"),
        vr("PRF-CROSS-CLICK", "点击不得超过曝光", "cross_field", ["impressions", "clicks"],
           {"expression": "clicks <= impressions"}, "WARNING"),
        vr("PRF-RNG-REV", "收入非负", "range", ["revenue"], {"min": 0}),
    ],
)

SPECS = [INFLUENCER, SOCIAL_ACCOUNT, CAMPAIGN, COLLABORATION, PERFORMANCE]
