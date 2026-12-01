import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { Confidence, JsonBlock, StatusTag } from "../components/ui";

describe("StatusTag", () => {
  it("把后端状态码翻译成中文", () => {
    render(<StatusTag status="PARTIAL_SUCCESS" />);
    expect(screen.getByText("部分成功")).toBeInTheDocument();
  });

  it("回滚状态可见", () => {
    render(<StatusTag status="ROLLED_BACK" />);
    expect(screen.getByText("已回滚")).toBeInTheDocument();
  });

  it("未知状态原样展示，避免前端白屏", () => {
    render(<StatusTag status="SOMETHING_NEW" />);
    expect(screen.getByText("SOMETHING_NEW")).toBeInTheDocument();
  });

  it("允许覆盖显示文案", () => {
    render(<StatusTag status="FAILED" text="规则不通过" />);
    expect(screen.getByText("规则不通过")).toBeInTheDocument();
  });
});

describe("Confidence", () => {
  it("按两位小数展示置信度", () => {
    render(<Confidence value={0.876} />);
    expect(screen.getByText("0.88")).toBeInTheDocument();
  });

  it("置信度 0 也能渲染", () => {
    render(<Confidence value={0} />);
    expect(screen.getByText("0.00")).toBeInTheDocument();
  });
});

describe("JsonBlock", () => {
  it("结构化展示后端返回的 JSON", () => {
    render(<JsonBlock value={{ ok: true, count: 3 }} />);
    const text = screen.getByText(/"ok": true/);
    expect(text).toBeInTheDocument();
  });
});
