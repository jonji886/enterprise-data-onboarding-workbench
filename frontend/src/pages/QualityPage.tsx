import React, { useEffect, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Col,
  Descriptions,
  Empty,
  Input,
  Modal,
  Row,
  Select,
  Space,
  Table,
  Tabs,
  Tag,
  Typography, App as AntApp } from "antd";
import { RobotOutlined, SafetyCertificateOutlined } from "@ant-design/icons";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type { TargetSchema, ValidationResult, ValidationRun, ValidationRule } from "../api/types";
import { JsonBlock, NoProject, PageHeader, StatCard, StatusTag } from "../components/ui";
import { useApp } from "../state";

export const QualityPage: React.FC = () => {
  const { project } = useApp();
  const { message } = AntApp.useApp();
  const qc = useQueryClient();
  const [targetId, setTargetId] = useState<string | undefined>();
  const [runId, setRunId] = useState<string | undefined>();
  const [severity, setSeverity] = useState<string | undefined>();
  const [busy, setBusy] = useState(false);
  const [waive, setWaive] = useState<ValidationResult | null>(null);
  const [reason, setReason] = useState("");
  const [explain, setExplain] = useState<any>(null);

  const targets = useQuery({
    queryKey: ["target-schemas", project?.id],
    queryFn: () => api.get<{ items: TargetSchema[] }>(`/projects/${project!.id}/target-schemas`),
    enabled: !!project,
  });
  // 默认选中第一个目标 Schema，直接展示最近一次校验结果
  useEffect(() => {
    if (!targetId && targets.data?.items.length) setTargetId(targets.data.items[0].id);
  }, [targetId, targets.data]);

  const runs = useQuery({
    queryKey: ["validation-runs", project?.id, targetId],
    queryFn: () => api.get<{ items: ValidationRun[] }>(`/projects/${project!.id}/validation-runs?target_schema_id=${targetId}`),
    enabled: !!project && !!targetId,
  });
  const activeRunId = runId ?? runs.data?.items[0]?.id;
  const results = useQuery({
    queryKey: ["validation-results", project?.id, activeRunId, severity],
    queryFn: () =>
      api.get<{ items: ValidationResult[]; total: number }>(
        `/projects/${project!.id}/validation-results?run_id=${activeRunId}&page_size=100${severity ? `&severity=${severity}` : ""}`,
      ),
    enabled: !!project && !!activeRunId,
  });
  const quarantine = useQuery({
    queryKey: ["quarantine", project?.id, activeRunId],
    queryFn: () =>
      api.get<{ items: ValidationResult[]; total: number }>(`/projects/${project!.id}/quarantine?run_id=${activeRunId}&page_size=50`),
    enabled: !!project && !!activeRunId,
  });
  const rules = useQuery({
    queryKey: ["validation-rules", targetId],
    queryFn: () => api.get<{ items: ValidationRule[] }>(`/target-schemas/${targetId}/validation-rules`),
    enabled: !!targetId,
  });

  if (!project) return <NoProject />;

  const runValidation = async () => {
    if (!targetId) return;
    setBusy(true);
    try {
      const res = await api.post<ValidationRun>(`/projects/${project.id}/validation-runs`, { target_schema_id: targetId });
      setRunId(res.id);
      message.success(`校验完成：${res.rows_quarantined} 行被隔离`);
      await qc.invalidateQueries({ queryKey: ["validation-runs"] });
      await qc.invalidateQueries({ queryKey: ["validation-results"] });
      await qc.invalidateQueries({ queryKey: ["quarantine"] });
    } catch (err) {
      message.error((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const doWaive = async () => {
    if (!waive) return;
    try {
      await api.post(`/validation-results/${waive.id}/waive`, { reason });
      message.success("已豁免并记录审计");
      setWaive(null);
      setReason("");
      await qc.invalidateQueries({ queryKey: ["validation-results"] });
      await qc.invalidateQueries({ queryKey: ["quarantine"] });
    } catch (err) {
      message.error((err as Error).message);
    }
  };

  const askAi = async (r: ValidationResult) => {
    try {
      const res = await api.post("/ai/explain-anomaly", { validation_result_id: r.id });
      setExplain(res);
    } catch (err) {
      message.error((err as Error).message);
    }
  };

  const current = runs.data?.items.find((r) => r.id === activeRunId);

  return (
    <>
      <PageHeader
        title="数据质量"
        description="可配置规则（完整性/唯一性/格式/范围/一致性/关联性/表达式）。ERROR 行进入隔离区，绝不写入目标区。"
        extra={
          <Space>
            <Select
              style={{ width: 260 }}
              placeholder="选择目标 Schema"
              value={targetId}
              onChange={(v) => {
                setTargetId(v);
                setRunId(undefined);
              }}
              options={(targets.data?.items ?? []).map((t) => ({ value: t.id, label: t.name }))}
            />
            <Button type="primary" icon={<SafetyCertificateOutlined />} loading={busy} disabled={!targetId} onClick={runValidation}>
              执行质量校验
            </Button>
          </Space>
        }
      />

      {!targetId && <Alert type="info" showIcon message="请选择目标 Schema 后执行校验" style={{ marginBottom: 12 }} />}

      {current && (
        <>
          <Row gutter={12} style={{ marginBottom: 12 }}>
            <Col span={4}>
              <StatCard label="校验行数" value={current.rows_total} />
            </Col>
            <Col span={5}>
              <StatCard label="通过" value={current.rows_passed} tone="#237804" />
            </Col>
            <Col span={5}>
              <StatCard label="存在问题" value={current.rows_failed} tone="#d48806" />
            </Col>
            <Col span={5}>
              <StatCard label="隔离行数" value={current.rows_quarantined} tone="#cf1322" hint="ERROR 级且未豁免" />
            </Col>
            <Col span={5}>
              <StatCard label="耗时" value={`${current.duration_ms} ms`} hint={`最近一次：${new Date(current.created_at).toLocaleString()}`} />
            </Col>
          </Row>

          <Card size="small" style={{ marginBottom: 12 }}>
            <Space wrap>
              {Object.entries(current.summary.failures_by_rule ?? {}).map(([rule, count]) => (
                <Tag key={rule} color="volcano">
                  {rule}: {count}
                </Tag>
              ))}
              {!Object.keys(current.summary.failures_by_rule ?? {}).length && <Tag color="success">全部规则通过</Tag>}
            </Space>
          </Card>
        </>
      )}

      <Card size="small" styles={{ body: { paddingTop: 0 } }}>
        <Tabs
          items={[
            {
              key: "results",
              label: `异常记录 ${results.data?.total ?? 0}`,
              children: (
                <>
                  <Space style={{ marginBottom: 8 }}>
                    <Select
                      allowClear
                      placeholder="严重级别"
                      style={{ width: 140 }}
                      value={severity}
                      onChange={setSeverity}
                      options={[
                        { value: "ERROR", label: "ERROR" },
                        { value: "WARNING", label: "WARNING" },
                        { value: "INFO", label: "INFO" },
                      ]}
                    />
                  </Space>
                  <Table
                    size="small"
                    rowKey="id"
                    dataSource={results.data?.items ?? []}
                    pagination={{ pageSize: 20 }}
                    scroll={{ x: 1100 }}
                    expandable={{
                      expandedRowRender: (row) => (
                        <Row gutter={16}>
                          <Col span={8}>
                            <div className="section-title">规则与期望</div>
                            <Descriptions size="small" column={1} bordered>
                              <Descriptions.Item label="规则">{row.rule_code}</Descriptions.Item>
                              <Descriptions.Item label="类型">{row.rule_type}</Descriptions.Item>
                              <Descriptions.Item label="期望">{String(row.details.expected ?? "-")}</Descriptions.Item>
                            </Descriptions>
                            <Button
                              size="small"
                              icon={<RobotOutlined />}
                              style={{ marginTop: 8 }}
                              disabled={row.status === "WAIVED"}
                              onClick={() => askAi(row)}
                            >
                              AI / 规则引擎解释
                            </Button>
                          </Col>
                          <Col span={8}>
                            <div className="section-title">异常明细</div>
                            <JsonBlock value={row.details} />
                          </Col>
                          <Col span={8}>
                            <div className="section-title">原始行</div>
                            <JsonBlock value={row.row_data ?? {}} />
                          </Col>
                        </Row>
                      ),
                    }}
                    columns={[
                      { title: "行号", dataIndex: "row_number", width: 70 },
                      { title: "规则", dataIndex: "rule_code", width: 150 },
                      { title: "级别", dataIndex: "severity", width: 100, render: (v) => <StatusTag status={v} /> },
                      { title: "状态", dataIndex: "status", width: 100, render: (v) => <StatusTag status={v} /> },
                      { title: "消息", dataIndex: "message" },
                      {
                        title: "操作",
                        width: 110,
                        render: (_, r) => (
                          <Button size="small" type="link" disabled={r.status === "WAIVED" || r.severity !== "ERROR"} onClick={() => setWaive(r)}>
                            人工豁免
                          </Button>
                        ),
                      },
                    ]}
                  />
                </>
              ),
            },
            {
              key: "quarantine",
              label: `隔离区 ${quarantine.data?.total ?? 0}`,
              children: (
                <>
                  <Alert
                    type="warning"
                    showIcon
                    style={{ marginBottom: 8 }}
                    message="隔离数据不会进入目标数据区。处理方式：修正源数据后重跑校验，或填写理由人工豁免（全程审计）。"
                  />
                  <Table
                    size="small"
                    rowKey="id"
                    dataSource={quarantine.data?.items ?? []}
                    pagination={{ pageSize: 15 }}
                    columns={[
                      { title: "行号", dataIndex: "row_number", width: 70 },
                      { title: "规则", dataIndex: "rule_code", width: 160 },
                      { title: "消息", dataIndex: "message" },
                      {
                        title: "原始值",
                        render: (_, r) => <span className="mono">{String((r.details as any).value ?? "-")}</span>,
                      },
                      {
                        title: "",
                        width: 100,
                        render: (_, r) => (
                          <Button size="small" type="link" onClick={() => setWaive(r)}>
                            豁免
                          </Button>
                        ),
                      },
                    ]}
                  />
                </>
              ),
            },
            {
              key: "rules",
              label: `质量规则 ${rules.data?.items.length ?? 0}`,
              children: (
                <Table
                  size="small"
                  rowKey="id"
                  dataSource={rules.data?.items ?? []}
                  pagination={false}
                  columns={[
                    { title: "编码", dataIndex: "code", width: 170 },
                    { title: "名称", dataIndex: "name" },
                    { title: "类型", dataIndex: "rule_type", width: 130, render: (v) => <Tag>{v}</Tag> },
                    { title: "字段", dataIndex: "target_fields", render: (v: string[]) => v.join(", ") },
                    { title: "级别", dataIndex: "severity", width: 100, render: (v) => <StatusTag status={v} /> },
                    { title: "版本", dataIndex: "version", width: 60 },
                    { title: "状态", dataIndex: "status", width: 90, render: (v) => <StatusTag status={v} /> },
                  ]}
                />
              ),
            },
          ]}
        />
      </Card>

      <Modal
        title="人工豁免异常"
        open={!!waive}
        onCancel={() => setWaive(null)}
        onOk={doWaive}
        okText="确认豁免"
        okButtonProps={{ disabled: reason.trim().length < 2 }}
      >
        <Alert type="warning" showIcon message={`${waive?.rule_code}：${waive?.message}`} style={{ marginBottom: 8 }} />
        <Input.TextArea rows={3} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="请填写豁免理由（写入审计日志，不可删除）" />
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          豁免仅对当前校验运行有效；重新校验会重新评估。
        </Typography.Text>
      </Modal>

      <Modal
        title="异常解释"
        open={!!explain}
        onCancel={() => setExplain(null)}
        footer={null}
        width={640}
      >
        {explain && (
          <>
            <Alert
              type={explain.source === "llm" ? "info" : "success"}
              showIcon
              message={explain.source === "llm" ? "来源：LLM" : "来源：规则引擎（未配置 LLM，未使用模型）"}
              style={{ marginBottom: 12 }}
            />
            <Descriptions column={1} bordered size="small">
              <Descriptions.Item label="解释">{explain.explanation}</Descriptions.Item>
              <Descriptions.Item label="可能原因">{explain.likely_cause}</Descriptions.Item>
              <Descriptions.Item label="建议修复">{explain.suggested_fix}</Descriptions.Item>
              <Descriptions.Item label="风险">{explain.risk}</Descriptions.Item>
            </Descriptions>
            {explain.note && (
              <Typography.Paragraph type="secondary" style={{ marginTop: 8, fontSize: 12 }}>
                {explain.note}
              </Typography.Paragraph>
            )}
          </>
        )}
      </Modal>
    </>
  );
};
