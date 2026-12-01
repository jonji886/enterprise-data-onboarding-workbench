import React from "react";
import { Card, Empty, Progress, Space, Tag, Typography } from "antd";

export const PageHeader: React.FC<{ title: string; description?: string; extra?: React.ReactNode }> = ({
  title,
  description,
  extra,
}) => (
  <div className="page-header">
    <div>
      <Typography.Title level={4} style={{ margin: 0 }}>
        {title}
      </Typography.Title>
      {description && (
        <Typography.Text type="secondary" style={{ fontSize: 13 }}>
          {description}
        </Typography.Text>
      )}
    </div>
    <Space>{extra}</Space>
  </div>
);

export const StatCard: React.FC<{ label: string; value: React.ReactNode; hint?: string; tone?: string }> = ({
  label,
  value,
  hint,
  tone,
}) => (
  <Card size="small" className="stat-card">
    <div className="stat-label">{label}</div>
    <div className="stat-value" style={tone ? { color: tone } : undefined}>
      {value}
    </div>
    {hint && <div className="stat-hint">{hint}</div>}
  </Card>
);

const STATUS_COLORS: Record<string, string> = {
  CREATED: "default",
  VALIDATING: "processing",
  READY: "blue",
  RUNNING: "processing",
  COMPLETED: "success",
  PARTIAL_SUCCESS: "warning",
  FAILED: "error",
  ROLLED_BACK: "default",
  APPROVED: "success",
  SUGGESTED: "blue",
  NEEDS_REVIEW: "warning",
  REJECTED: "error",
  PENDING: "default",
  DRAFT: "default",
  ACTIVE: "green",
  INACTIVE: "default",
  PASS: "success",
  FAIL: "error",
  WAIVED: "warning",
  ERROR: "error",
  WARNING: "warning",
  INFO: "blue",
  SUCCESS: "success",
  UPDATED: "blue",
  SKIPPED_DUPLICATE: "default",
};

const STATUS_TEXT: Record<string, string> = {
  CREATED: "已创建",
  VALIDATING: "前置校验",
  READY: "就绪",
  RUNNING: "执行中",
  COMPLETED: "已完成",
  PARTIAL_SUCCESS: "部分成功",
  FAILED: "失败",
  ROLLED_BACK: "已回滚",
  APPROVED: "已通过",
  SUGGESTED: "待审批",
  NEEDS_REVIEW: "需复核",
  REJECTED: "已拒绝",
  PENDING: "待处理",
  DRAFT: "草稿",
  ACTIVE: "启用",
  INACTIVE: "停用",
  PASS: "通过",
  FAIL: "失败",
  WAIVED: "已豁免",
  ERROR: "错误",
  WARNING: "警告",
  INFO: "提示",
  SUCCESS: "成功",
  UPDATED: "更新",
  SKIPPED_DUPLICATE: "重复跳过",
};

export const StatusTag: React.FC<{ status: string; text?: string }> = ({ status, text }) => (
  <Tag color={STATUS_COLORS[status] ?? "default"} bordered={false}>
    {text ?? STATUS_TEXT[status] ?? status}
  </Tag>
);

export const Confidence: React.FC<{ value: number }> = ({ value }) => (
  <Space size={6}>
    <Progress
      percent={Math.round(value * 100)}
      size="small"
      showInfo={false}
      strokeColor={value >= 0.85 ? "#237804" : value >= 0.6 ? "#d48806" : "#cf1322"}
      style={{ width: 70 }}
    />
    <span style={{ fontSize: 12, fontVariantNumeric: "tabular-nums" }}>{value.toFixed(2)}</span>
  </Space>
);

export const JsonBlock: React.FC<{ value: unknown; maxHeight?: number }> = ({ value, maxHeight = 260 }) => (
  <pre className="json-block" style={{ maxHeight }}>
    {JSON.stringify(value, null, 2)}
  </pre>
);

export const NoProject: React.FC = () => (
  <Card>
    <Empty description="请先在「项目仪表盘」创建或选择一个迁移项目" />
  </Card>
);

export const SectionTitle: React.FC<{ children: React.ReactNode; hint?: string }> = ({ children, hint }) => (
  <div className="section-title">
    <span>{children}</span>
    {hint && <Typography.Text type="secondary">{hint}</Typography.Text>}
  </div>
);
