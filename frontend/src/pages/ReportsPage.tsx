import React, { useState } from "react";
import { Alert, Button, Card, Col, Empty, Row, Select, Space, Table, Tag, Typography } from "antd";
import { CloudDownloadOutlined, FileTextOutlined } from "@ant-design/icons";
import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import type { Batch } from "../api/types";
import { NoProject, PageHeader, StatCard, StatusTag } from "../components/ui";
import { useApp } from "../state";

export const ReportsPage: React.FC = () => {
  const { project, ai } = useApp();
  const [batchId, setBatchId] = useState<string | undefined>();

  const batches = useQuery({
    queryKey: ["batches", project?.id],
    queryFn: () => api.get<{ items: Batch[] }>(`/projects/${project!.id}/migrations`),
    enabled: !!project,
  });
  const summary = useQuery({
    queryKey: ["reports-summary", project?.id],
    queryFn: () => api.get<any>(`/projects/${project!.id}/reports/summary`),
    enabled: !!project,
  });
  const evals = useQuery({
    queryKey: ["eval-runs"],
    queryFn: () => api.get<{ items: any[] }>("/ai/eval/runs"),
  });

  if (!project) return <NoProject />;

  const current = batchId ?? batches.data?.items[0]?.id;
  const batch = batches.data?.items.find((b) => b.id === current);
  const report = batch?.report;

  return (
    <>
      <PageHeader
        title="迁移报告"
        description="数量恒等式、主键核对、字段级差异、关联完整性、金额汇总。报告由真实迁移数据计算，可导出 Markdown / JSON。"
        extra={
          <Space>
            <Select
              style={{ width: 260 }}
              value={current}
              onChange={setBatchId}
              placeholder="选择迁移批次"
              options={(batches.data?.items ?? []).map((b) => ({
                value: b.id,
                label: `#${b.batch_no} · ${b.status}`,
              }))}
            />
            <Button
              icon={<CloudDownloadOutlined />}
              disabled={!batch}
              onClick={() => batch && api.download(`/migrations/${batch.id}/report.md`, `migration-report-${batch.batch_no}.md`)}
            >
              导出 Markdown
            </Button>
          </Space>
        }
      />

      <Row gutter={12} style={{ marginBottom: 12 }}>
        <Col span={6}>
          <StatCard label="项目批次" value={summary.data?.batches ?? "-"} />
        </Col>
        <Col span={6}>
          <StatCard label="累计成功迁移" value={(summary.data?.records_migrated ?? 0).toLocaleString()} />
        </Col>
        <Col span={6}>
          <StatCard label="累计失败" value={summary.data?.records_failed ?? 0} tone="#cf1322" />
        </Col>
        <Col span={6}>
          <StatCard label="累计隔离" value={summary.data?.quarantined ?? 0} tone="#d48806" />
        </Col>
      </Row>

      {!batch && (
        <Card size="small">
          <Empty description="尚无迁移批次，请先在「数据迁移」执行一次迁移" />
        </Card>
      )}

      {batch && (
        <>
          <Card size="small" title={`批次 #${batch.batch_no} 核对结论`} style={{ marginBottom: 12 }}>
            {!report ? (
              <Empty description="该批次尚未生成报告（可能仍在运行）" />
            ) : (
              <Row gutter={12}>
                <Col span={6}>
                  <StatCard
                    label="数量恒等式"
                    value={report.identity.ok ? "通过" : "不通过"}
                    tone={report.identity.ok ? "#237804" : "#cf1322"}
                    hint={`已解释 ${report.identity.accounted} / 差异 ${report.identity.difference}`}
                  />
                </Col>
                <Col span={6}>
                  <StatCard
                    label="主键核对"
                    value={report.primary_key_check.ok ? "通过" : "差异"}
                    tone={report.primary_key_check.ok ? "#237804" : "#cf1322"}
                    hint={`缺失 ${report.primary_key_check.missing_count} / 多余 ${report.primary_key_check.extra_count}`}
                  />
                </Col>
                <Col span={6}>
                  <StatCard
                    label="字段级核对"
                    value={report.field_level_diff.ok ? "通过" : "存在差异"}
                    tone={report.field_level_diff.ok ? "#237804" : "#d48806"}
                    hint={`检查 ${report.field_level_diff.fields_checked} 个字段`}
                  />
                </Col>
                <Col span={6}>
                  <StatCard
                    label="关联完整性"
                    value={
                      report.relationship_check.every((r) => r.orphan_rows === 0) ? "通过" : "存在孤儿"
                    }
                    tone={report.relationship_check.every((r) => r.orphan_rows === 0) ? "#237804" : "#cf1322"}
                    hint={`${report.relationship_check.length} 条外键规则`}
                  />
                </Col>
              </Row>
            )}
          </Card>

          {report && (
            <Row gutter={12}>
              <Col span={14}>
                <Card size="small" title="数量核对" style={{ marginBottom: 12 }} styles={{ body: { padding: 0 } }}>
                  <Table
                    size="small"
                    pagination={false}
                    rowKey="label"
                    dataSource={[
                      { label: "源数据（非空行）", value: report.counts.source_total },
                      { label: "新增成功", value: report.counts.succeeded },
                      { label: "更新成功", value: report.counts.updated },
                      { label: "失败", value: report.counts.failed },
                      { label: "重复跳过", value: report.counts.skipped_duplicate },
                      { label: "异常隔离", value: report.counts.quarantined },
                    ]}
                    columns={[
                      { title: "指标", dataIndex: "label" },
                      { title: "数量", dataIndex: "value", width: 120, align: "right" },
                    ]}
                  />
                  <div style={{ padding: "10px 14px", borderTop: "1px solid #f0f0f0", fontSize: 12 }}>
                    <Typography.Text type="secondary">
                      {report.identity.formula} → {report.identity.accounted}（差异 {report.identity.difference}）
                    </Typography.Text>
                  </div>
                </Card>

                <Card size="small" title="字段级差异" style={{ marginBottom: 12 }} styles={{ body: { padding: 0 } }}>
                  <Table
                    size="small"
                    rowKey="field"
                    pagination={false}
                    dataSource={report.field_level_diff.details}
                    columns={[
                      { title: "字段", dataIndex: "field" },
                      {
                        title: "不一致行数",
                        dataIndex: "mismatched_rows",
                        width: 120,
                        align: "right",
                        render: (v) => (v ? <Tag color="error">{v}</Tag> : <Tag color="success">0</Tag>),
                      },
                    ]}
                  />
                </Card>

                <Card size="small" title="关联关系核对" styles={{ body: { padding: 0 } }}>
                  <Table
                    size="small"
                    rowKey="rule"
                    pagination={false}
                    dataSource={report.relationship_check}
                    columns={[
                      { title: "规则", dataIndex: "rule", width: 160 },
                      { title: "字段", dataIndex: "field" },
                      { title: "引用", dataIndex: "reference" },
                      { title: "孤儿行", dataIndex: "orphan_rows", width: 100, align: "right" },
                    ]}
                  />
                </Card>
              </Col>

              <Col span={10}>
                <Card size="small" title="金额汇总核对（Decimal）" style={{ marginBottom: 12 }} styles={{ body: { padding: 0 } }}>
                  <Table
                    size="small"
                    rowKey="field"
                    pagination={false}
                    dataSource={report.amount_check}
                    columns={[
                      { title: "字段", dataIndex: "field" },
                      { title: "源合计", dataIndex: "source_total", align: "right" },
                      { title: "目标合计", dataIndex: "target_total", align: "right" },
                      {
                        title: "差异",
                        dataIndex: "difference",
                        align: "right",
                        render: (v) => (Number(v) === 0 ? <Tag color="success">0.00</Tag> : <Tag color="error">{v}</Tag>),
                      },
                    ]}
                  />
                </Card>

                <Card size="small" title="重复数据" style={{ marginBottom: 12 }}>
                  <Space direction="vertical" size={4}>
                    <span>源侧自然键重复组数：<strong>{report.duplicate_check.duplicate_natural_keys}</strong></span>
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      重复行由唯一性规则隔离，或在幂等写入时按自然键更新，不会产生重复目标记录。
                    </Typography.Text>
                  </Space>
                </Card>

                <Card size="small" title="AI 评测（最近一次）" style={{ marginBottom: 12 }} styles={{ body: { padding: 0 } }}>
                  {evals.data?.items?.length ? (
                    <Table
                      size="small"
                      pagination={false}
                      rowKey="id"
                      dataSource={evals.data.items.slice(0, 1)}
                      columns={[
                        { title: "Provider", dataIndex: "provider", width: 100 },
                        { title: "样本", dataIndex: "sample_count", width: 70 },
                        {
                          title: "Top-1",
                          width: 80,
                          render: (_, r) => `${(r.metrics.top1_accuracy * 100).toFixed(1)}%`,
                        },
                        {
                          title: "失败率",
                          width: 80,
                          render: (_, r) => `${(r.metrics.failure_rate * 100).toFixed(1)}%`,
                        },
                      ]}
                    />
                  ) : (
                    <div style={{ padding: 12 }}>
                      <Typography.Text type="secondary">尚未运行评测</Typography.Text>
                    </div>
                  )}
                </Card>

                <Alert
                  type="info"
                  showIcon
                  message="报告解读"
                  description={
                    <span style={{ fontSize: 12 }}>
                      数量一致不等于迁移正确。请同时查看主键集合差异、逐字段差异、外键孤儿与金额汇总差异。
                      当前 AI Provider：{ai?.provider ?? "-"}（{ai?.mode ?? "-"}）。
                    </span>
                  }
                />
              </Col>
            </Row>
          )}
        </>
      )}
    </>
  );
};
