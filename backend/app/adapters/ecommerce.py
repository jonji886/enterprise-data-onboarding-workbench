"""E-commerce adapter: product / SKU / order / order item with amount handling."""

from __future__ import annotations

from app.adapters.base import EntitySpec, f, tr, vr

PRODUCT = EntitySpec(
    industry="ecommerce",
    entity="product",
    name="电商商品",
    description="商品主档，SKU 挂载在商品下。",
    fields=[
        f("product_id", "string", required=True, max_length=40, aliases=["商品ID", "product_id", "商品编号"]),
        f("title", "string", required=True, max_length=200, aliases=["商品标题", "商品名称", "title", "name"]),
        f("category", "string", max_length=120, aliases=["类目", "分类", "category"]),
        f("brand", "string", max_length=80, aliases=["品牌", "brand"]),
        f("status", "string", max_length=20, aliases=["状态", "status", "上架状态"]),
    ],
    natural_key=["product_id"],
    transform_rules=[tr("product_id", "trim", priority=10), tr("title", "trim", priority=10)],
    validation_rules=[
        vr("ECP-REQ-ID", "商品ID必填", "required", ["product_id"]),
        vr("ECP-UNQ-ID", "商品ID唯一", "unique", ["product_id"]),
    ],
)

SKU = EntitySpec(
    industry="ecommerce",
    entity="sku",
    name="SKU",
    description="SKU 规格、价格与库存。",
    fields=[
        f("sku_code", "string", required=True, max_length=60, aliases=["SKU编码", "sku", "商家编码", "sku_code"]),
        f("product_id", "string", required=True, max_length=40, aliases=["商品ID", "product_id", "商品编号"]),
        f("spec_values", "string", max_length=300, aliases=["规格", "规格值", "属性", "spec", "spec_values"]),
        f("price", "decimal", precision=18, scale=2, required=True, aliases=["售价", "价格", "price"]),
        f("stock", "integer", aliases=["库存", "stock", "qty"]),
        f("barcode", "string", max_length=60, aliases=["条码", "barcode", "ean"]),
    ],
    natural_key=["sku_code"],
    transform_rules=[
        tr("sku_code", "trim", priority=10),
        tr("sku_code", "upper", priority=20),
        tr("spec_values", "multi_value_split", {"separator": "|", "join": " / "}, priority=10),
        tr("price", "currency_parse", {"quantize": "0.01", "default": "0"}, priority=10),
    ],
    validation_rules=[
        vr("ECS-REQ-CODE", "SKU编码必填", "required", ["sku_code"]),
        vr("ECS-UNQ-CODE", "SKU编码唯一", "unique", ["sku_code"]),
        vr("ECS-FK-PRODUCT", "商品必须存在", "foreign_key", ["product_id"],
           {"ref_table": "tgt_ecommerce_product", "ref_column": "product_id"}, "ERROR"),
        vr("ECS-RNG-PRICE", "价格非负", "range", ["price"], {"min": 0}),
    ],
)

ORDER = EntitySpec(
    industry="ecommerce",
    entity="order",
    name="电商订单",
    description="订单主表，金额使用 Decimal。",
    fields=[
        f("order_no", "string", required=True, max_length=60, aliases=["订单号", "order_no", "订单编号"]),
        f("customer_ref", "string", max_length=60, aliases=["客户", "买家", "customer", "buyer"]),
        f("order_time", "datetime", aliases=["下单时间", "订单时间", "order_time", "created_at"]),
        f("total_amount", "decimal", precision=18, scale=2, required=True, aliases=["订单金额", "金额", "total_amount"]),
        f("currency", "string", max_length=8, aliases=["币种", "currency"]),
        f("status", "string", max_length=20, aliases=["订单状态", "status"]),
    ],
    natural_key=["order_no"],
    transform_rules=[
        tr("order_no", "trim", priority=10),
        tr("total_amount", "currency_parse", {"quantize": "0.01", "default": "0"}, priority=10),
        tr("currency", "upper", priority=10),
        tr("order_time", "date_parse", {"formats": ["%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y-%m-%d"]},
           priority=10),
    ],
    validation_rules=[
        vr("ECO-REQ-NO", "订单号必填", "required", ["order_no"]),
        vr("ECO-UNQ-NO", "订单号唯一", "unique", ["order_no"]),
        vr("ECO-RNG-AMOUNT", "订单金额非负", "range", ["total_amount"], {"min": 0}),
        vr("ECO-ENUM-CUR", "币种合法", "enum", ["currency"], {"allowed": ["CNY", "USD", "EUR", "GBP"]}, "WARNING"),
    ],
)

ORDER_ITEM = EntitySpec(
    industry="ecommerce",
    entity="order_item",
    name="订单明细",
    description="订单行，关联订单与 SKU。",
    fields=[
        f("item_id", "string", required=True, max_length=60, aliases=["明细ID", "item_id", "行号"]),
        f("order_no", "string", required=True, max_length=60, aliases=["订单号", "order_no"]),
        f("sku_code", "string", max_length=60, aliases=["SKU编码", "sku", "sku_code"]),
        f("quantity", "integer", required=True, aliases=["数量", "qty", "quantity"]),
        f("unit_price", "decimal", precision=18, scale=2, aliases=["单价", "unit_price", "price"]),
        f("amount", "decimal", precision=18, scale=2, aliases=["金额", "小计", "amount"]),
    ],
    natural_key=["item_id"],
    transform_rules=[
        tr("item_id", "trim", priority=10),
        tr("order_no", "trim", priority=10),
        tr("sku_code", "trim", priority=10),
        tr("unit_price", "currency_parse", {"quantize": "0.01", "default": "0"}, priority=10),
        tr("amount", "currency_parse", {"quantize": "0.01", "default": "0"}, priority=10),
    ],
    validation_rules=[
        vr("ECI-REQ-ID", "明细ID必填", "required", ["item_id"]),
        vr("ECI-UNQ-ID", "明细ID唯一", "unique", ["item_id"]),
        vr("ECI-FK-ORDER", "订单必须存在", "foreign_key", ["order_no"],
           {"ref_table": "tgt_ecommerce_order", "ref_column": "order_no"}, "ERROR"),
        vr("ECI-FK-SKU", "SKU 必须存在", "foreign_key", ["sku_code"],
           {"ref_table": "tgt_ecommerce_sku", "ref_column": "sku_code"}, "WARNING"),
        vr("ECI-RNG-QTY", "数量必须为正", "range", ["quantity"], {"min": 1}),
    ],
)

SPECS = [PRODUCT, SKU, ORDER, ORDER_ITEM]
