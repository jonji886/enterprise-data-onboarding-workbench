from __future__ import annotations

import json

import pytest

from app.services.parsing import (
    build_fields,
    decode_text,
    detect_encoding,
    infer_type,
    is_blank_row,
    read_csv_text,
    read_json_text,
    sanitize_identifier,
)


def test_encoding_detection_gbk_and_bom():
    text = "客户名称,电话\n上海恒信,13800001111\n"
    gbk = text.encode("gb18030")
    assert detect_encoding(gbk)[0] in ("gb18030", "gbk")
    decoded, enc, conf = decode_text(gbk)
    assert "上海恒信" in decoded
    assert enc in ("gb18030", "gbk")
    assert conf > 0

    bom = b"\xef\xbb\xbf" + text.encode("utf-8")
    assert detect_encoding(bom)[0] == "utf-8-sig"
    assert decode_text(bom)[0].startswith("客户名称")


def test_csv_delimiter_and_header_dedupe():
    text = "客户编号;客户名称;客户名称\nC1;甲公司;重复列\nC2;乙公司;x\n"
    headers, rows = read_csv_text(text)
    assert headers == ["客户编号", "客户名称", "客户名称_2"]
    assert rows[0][0] == 2
    assert rows[0][1][:3] == ["C1", "甲公司", "重复列"]


def test_json_array_and_wrapped_object():
    headers, rows = read_json_text(json.dumps([{"a": 1, "b": "x"}, {"a": 2, "c": "y"}]))
    assert headers == ["a", "b", "c"]
    assert rows[1][1] == ["2", "", "y"]
    headers2, rows2 = read_json_text(json.dumps({"data": [{"id": "1"}]}))
    assert headers2 == ["id"] and rows2[0][1] == ["1"]


def test_type_inference_patterns():
    assert infer_type(["13800001111", "13900002222"], "手机号")[0] == "phone"
    assert infer_type(["a@example.com", "b@example.com"], "邮箱")[0] == "email"
    assert infer_type(["2024-01-01", "2024/02/02"], "日期")[0] == "date"
    assert infer_type(["¥1,000.00", "USD 2,000.00"], "信用额度")[0] == "decimal"
    assert infer_type(["1", "2", "3"], "数量")[0] == "integer"
    assert infer_type(["KA", "VIP", "KA", "VIP", "KA"], "等级")[0] == "enum"
    assert infer_type([], "空列")[0] == "string"


def test_type_inference_ignores_small_noise_but_confidence_drops():
    values = ["13800001111"] * 9 + ["1380000"]
    t, conf, evidence = infer_type(values, "电话")
    assert t == "phone"
    assert 0 < conf <= 1
    assert evidence["sampled"] == 10


def test_build_fields_marks_nullable_and_samples():
    fields = build_fields(["a", "b"], [["1", ""], ["2", ""], ["3", ""]])
    assert fields[0]["nullable"] is False
    assert fields[1]["nullable"] is True
    assert fields[0]["samples"] == ["1", "2", "3"]
    assert fields[0]["inferred_type"] == "integer"


def test_blank_row_and_identifier_safety():
    assert is_blank_row(["", " ", None])
    assert not is_blank_row(["", "x"])
    assert sanitize_identifier("客户 名称!") == "unknown" or sanitize_identifier("客户 名称!").startswith("_")
    assert sanitize_identifier("Order-Item 2").startswith("order_item")


def test_xlsx_requires_sheet(tmp_path):
    from openpyxl import Workbook

    from app.services.parsing import parse_file

    wb = Workbook()
    wb.active.title = "S1"
    wb.active.append(["a"])
    wb.active.append(["1"])
    path = tmp_path / "t.xlsx"
    wb.save(path)
    with pytest.raises(ValueError):
        parse_file(str(path), ".xlsx", None)
    headers, rows = parse_file(str(path), ".xlsx", "S1")
    assert headers == ["a"] and rows[0][1] == ["1"]
