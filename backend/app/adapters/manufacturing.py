"""Manufacturing adapter: material master, product, BOM parent-child relations."""

from __future__ import annotations

from app.adapters.base import EntitySpec, f, tr, vr

MATERIAL = EntitySpec(
    industry="manufacturing",
    entity="material",
    name="物料主数据",
    description="物料编码、规格、计量单位与标准成本。",
    fields=[
        f("material_code", "string", required=True, max_length=40, aliases=["物料编码", "物料号", "mat_code", "料号"]),
        f("material_name", "string", required=True, max_length=200, aliases=["物料名称", "品名", "mat_name"]),
        f("spec", "string", max_length=200, aliases=["规格", "规格型号", "spec", "specification"]),
        f("uom", "string", max_length=20, aliases=["单位", "计量单位", "uom", "unit"]),
        f("category", "string", max_length=80, aliases=["物料分类", "类别", "category", "type"]),
        f("unit_cost", "decimal", precision=18, scale=4, aliases=["标准成本", "单价", "unit_cost", "cost"]),
        f("supplier_code", "string", max_length=40, aliases=["供应商编码", "供应商", "supplier", "vendor"]),
    ],
    natural_key=["material_code"],
    aliases={"material_code": ["物料编码", "物料号", "料号"], "material_name": ["物料名称", "品名"]},
    transform_rules=[
        tr("material_code", "trim", priority=10),
        tr("material_code", "upper", priority=20),
        tr("material_name", "trim", priority=10),
        tr("unit_cost", "currency_parse", {"quantize": "0.0001", "default": "0"}, priority=10),
    ],
    validation_rules=[
        vr("MAT-REQ-CODE", "物料编码必填", "required", ["material_code"]),
        vr("MAT-UNQ-CODE", "物料编码唯一", "unique", ["material_code"]),
        vr("MAT-RNG-COST", "成本非负", "range", ["unit_cost"], {"min": 0}),
    ],
)

PRODUCT = EntitySpec(
    industry="manufacturing",
    entity="product",
    name="产品主数据",
    description="产品型号与关联物料。",
    fields=[
        f("product_code", "string", required=True, max_length=40, aliases=["产品编码", "产品编号", "product_code"]),
        f("product_name", "string", required=True, max_length=200, aliases=["产品名称", "品名", "product_name"]),
        f("model", "string", max_length=120, aliases=["型号", "产品型号", "model"]),
        f("material_code", "string", max_length=40, aliases=["物料编码", "主料号", "material_code"]),
        f("standard_cost", "decimal", precision=18, scale=4, aliases=["标准成本", "成本", "standard_cost"]),
        f("status", "string", max_length=20, aliases=["状态", "status"]),
    ],
    natural_key=["product_code"],
    transform_rules=[
        tr("product_code", "trim", priority=10),
        tr("product_code", "upper", priority=20),
        tr("standard_cost", "currency_parse", {"quantize": "0.0001", "default": "0"}, priority=10),
    ],
    validation_rules=[
        vr("PRD-REQ-CODE", "产品编码必填", "required", ["product_code"]),
        vr("PRD-UNQ-CODE", "产品编码唯一", "unique", ["product_code"]),
        vr("PRD-FK-MATERIAL", "物料必须存在", "foreign_key", ["material_code"],
           {"ref_table": "tgt_manufacturing_material", "ref_column": "material_code"}, "ERROR"),
    ],
)

BOM = EntitySpec(
    industry="manufacturing",
    entity="bom",
    name="BOM 父子关系",
    description="多级 BOM，父件与子件均引用物料主数据。",
    fields=[
        f("bom_id", "string", required=True, max_length=60, aliases=["BOM编号", "bom_id", "bom_no"]),
        f("parent_code", "string", required=True, max_length=40, aliases=["父件编码", "父物料", "parent_code"]),
        f("child_code", "string", required=True, max_length=40, aliases=["子件编码", "子物料", "child_code"]),
        f("quantity", "decimal", precision=18, scale=6, required=True, aliases=["用量", "数量", "qty", "quantity"]),
        f("level", "integer", aliases=["层级", "bom层级", "level"]),
        f("scrap_rate", "decimal", precision=8, scale=4, aliases=["损耗率", "scrap_rate"]),
    ],
    natural_key=["bom_id"],
    transform_rules=[
        tr("bom_id", "trim", priority=10),
        tr("parent_code", "trim", priority=10),
        tr("parent_code", "upper", priority=20),
        tr("child_code", "trim", priority=10),
        tr("child_code", "upper", priority=20),
        tr("quantity", "number_parse", {"quantize": "0.000001", "default": "0"}, priority=10),
    ],
    validation_rules=[
        vr("BOM-REQ-ID", "BOM 编号必填", "required", ["bom_id"]),
        vr("BOM-UNQ-ID", "BOM 编号唯一", "unique", ["bom_id"]),
        vr("BOM-RNG-QTY", "用量必须大于 0", "range", ["quantity"], {"min": 0.000001}),
        vr("BOM-FK-PARENT", "父件必须存在", "foreign_key", ["parent_code"],
           {"ref_table": "tgt_manufacturing_material", "ref_column": "material_code"}, "ERROR"),
        vr("BOM-FK-CHILD", "子件必须存在", "foreign_key", ["child_code"],
           {"ref_table": "tgt_manufacturing_material", "ref_column": "material_code"}, "ERROR"),
        vr("BOM-CROSS-SELF", "父子件不能相同", "cross_field", ["parent_code", "child_code"],
           {"expression": "parent_code != child_code"}, "ERROR"),
    ],
)

MFG_CUSTOMER = EntitySpec(
    industry="manufacturing",
    entity="customer",
    name="制造客户",
    description="制造业客户档案。",
    fields=[
        f("customer_code", "string", required=True, max_length=40, aliases=["客户编码", "客户编号", "cust_code"]),
        f("customer_name", "string", required=True, max_length=200, aliases=["客户名称", "客户", "customer_name"]),
        f("industry", "string", max_length=80, aliases=["行业", "所属行业", "industry"]),
        f("contact_phone", "phone", pii=True, aliases=["联系电话", "电话", "phone"]),
        f("credit_limit", "decimal", precision=18, scale=2, aliases=["信用额度", "授信额度", "credit_limit"]),
    ],
    natural_key=["customer_code"],
    transform_rules=[
        tr("customer_code", "trim", priority=10),
        tr("customer_code", "upper", priority=20),
        tr("contact_phone", "phone_normalize", priority=10),
        tr("credit_limit", "currency_parse", {"quantize": "0.01", "default": "0"}, priority=10),
    ],
    validation_rules=[
        vr("MFC-REQ-CODE", "客户编码必填", "required", ["customer_code"]),
        vr("MFC-UNQ-CODE", "客户编码唯一", "unique", ["customer_code"]),
    ],
)

SPECS = [MATERIAL, PRODUCT, BOM, MFG_CUSTOMER]
