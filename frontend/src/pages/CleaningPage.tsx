import React, { useEffect, useMemo, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Col,
  Empty,
  Form,
  Input,
  InputNumber,
  Modal,
  Row,
  Select,
  Space,
  Table,
  Tag,
  Typography, App as AntApp } from "antd";
import { CheckOutlined, ExperimentOutlined, PlayCircleOutlined, PlusOutlined } from "@ant-design/icons";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type { SourceSchema, TargetSchema, TransformRule } from "../api/types";
import { NoProject, PageHeader, SectionTitle, StatusTag } from "../components/ui";
import { useApp } from "../state";

export const CleaningPage: React.FC = () => {
  const { project } = useApp();
  const { message } = AntApp.useApp();
  const qc = useQueryClient();
  const [targetId, setTargetId] = useState<string | undefined>();
  const [sourceId, setSourceId] = useState<string | undefined>();
  const [preview, setPreview] = useState<any[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [testRule, setTestRule] = useState<TransformRule | null>(null);
  const [testValues, setTestValues] = useState("");
  const [testResults, setTestResults] = useState<any[]>([]);
  const [addOpen, setAddOpen] = useState(false);
  const [form] = Form.useForm();

  const sources = useQuery({
    queryKey: ["source-schemas", project?.id],
    queryFn: () => api.get<{ items: SourceSchema[] }>(`/projects/${project!.id}/source-schemas`),
    enabled: !!project,
  });
  const targets = useQuery({
    queryKey: ["target-schemas", project?.id],
    queryFn: () => api.get<{ items: TargetSchema[] }>(`/projects/${project!.id}/target-schemas`),
    enabled: !!project,
  });
  // 默认选中第一个目标 Schema / 数据集，进入页面即可看到规则链
  useEffect(() => {
    if (!targetId && targets.data?.items.length) setTargetId(targets.data.items[0].id);
  }, [targetId, targets.data]);
  useEffect(() => {
    if (!sourceId && sources.data?.items.length) setSourceId(sources.data.items[0].id);
  }, [sourceId, sources.data]);

  const rules = useQuery({
    queryKey: ["transform-rules", targetId],
    queryFn: () => api.get<{ items: TransformRule[]; catalog: Record<string, any>; fields: string[] }>(`/target-schemas/${targetId}/transform-rules`),
    enabled: !!targetId,
  });

  const grouped = useMemo(() => {
    const map = new Map<string, TransformRule[]>();
    (rules.data?.items ?? []).forEach((r) => {
      const list = map.get(r.target_field) ?? [];
      list.push(r);
      map.set(r.target_field, list);
    });
    return Array.from(map.entries()).map(([field, items]) => ({ field, items }));
  }, [rules.data]);

  if (!project) return <NoProject />;

  const approve = async (id: string) => {
    await api.post(`/transform-rules/${id}/approve`);
    await qc.invalidateQueries({ queryKey: ["transform-rules"] });
    message.success("规则已审批");
  };

  const approveAll = async () => {
    if (!targetId) return;
    const res = await api.post<{ approved: number }>(`/target-schemas/${targetId}/transform-rules/approve-all`);
    await qc.invalidateQueries({ queryKey: ["transform-rules"] });
    message.success(`已审批 ${res.approved} 条规则`);
  };

  const runPreview = async () => {
    if (!targetId || !sourceId) return;
    setBusy(true);
    try {
      const data = await api.post<{ items: any[]; approved_rules: number }>(
        `/target-schemas/${targetId}/transform-preview?source_schema_id=${sourceId}`,
        { rows: 20 },
      );
      setPreview(data.items);
      message.success(`预览 ${data.items.length} 行，执行了 ${data.approved_rules} 条已审批规则`);
    } catch (err) {
      message.error((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const submitTest = async () => {
    if (!testRule) return;
    const values = testValues.split("\n").map((v) => v.trim()).filter((v) => v !== "");
    const res = await api.post<{ results: any[] }>(`/transform-rules/${testRule.id}/test`, { values });
    setTestResults(res.results);
  };

  const createRule = async () => {
    const values = await form.validateFields();
    try {
      const config = values.config ? JSON.parse(values.config) : {};
      await api.post(`/target-schemas/${targetId}/transform-rules`, {
        target_field: values.target_field,
        name: values.name,
        rule_type: values.rule_type,
        config,
        priority: values.priority,
        rationale: values.rationale ?? "",
      });
      message.success("规则已创建（DRAFT，需审批）");
      setAddOpen(false);
      form.resetFields();
      await qc.invalidateQueries({ queryKey: ["transform-rules"] });
    } catch (err) {
      message.error((err as Error).message);
    }
  };

  return (
    <>
      <PageHeader
        title="数据清洗与转换"
        description="确定性规则引擎：JSON 配置 + 受限表达式（AST 白名单）。AI 只可建议，规则必须先预览、再审批、后执行。"
        extra={
          <Space>
            <Button icon={<PlusOutlined />} disabled={!targetId} onClick={() => setAddOpen(true)}>
              新增规则
            </Button>
            <Button icon={<CheckOutlined />} disabled={!targetId} onClick={approveAll}>
              审批全部 DRAFT
            </Button>
          </Space>
        }
      />

      <Card size="small" style={{ marginBottom: 12 }}>
        <Row gutter={12} align="bottom">
          <Col span={8}>
            <SectionTitle>目标 Schema</SectionTitle>
            <Select
              style={{ width: "100%" }}
              value={targetId}
              onChange={setTargetId}
              placeholder="选择目标 Schema"
              options={(targets.data?.items ?? []).map((t) => ({ value: t.id, label: t.name }))}
            />
          </Col>
          <Col span={8}>
            <SectionTitle>源数据集（预览用）</SectionTitle>
            <Select
              style={{ width: "100%" }}
              value={sourceId}
              onChange={setSourceId}
              placeholder="选择源数据集"
              options={(sources.data?.items ?? []).map((s) => ({ value: s.id, label: `${s.sheet_name || "CSV"} (${s.row_count} 行)` }))}
            />
          </Col>
          <Col span={8}>
            <Button type="primary" icon={<PlayCircleOutlined />} loading={busy} disabled={!targetId || !sourceId} onClick={runPreview}>
              执行清洗预览
            </Button>
          </Col>
        </Row>
      </Card>

      <Card size="small" title="规则链（按目标字段，priority 升序执行）" styles={{ body: { padding: 0 } }}>
        <Table
          size="small"
          rowKey="field"
          pagination={false}
          loading={rules.isLoading}
          dataSource={grouped}
          locale={{ emptyText: <Empty description="该目标 Schema 尚无清洗规则" /> }}
          expandable={{
            defaultExpandAllRows: true,
            expandedRowRender: (group) => (
              <Table
                size="small"
                rowKey="id"
                pagination={false}
                dataSource={group.items}
                columns={[
                  { title: "优先级", dataIndex: "priority", width: 70 },
                  { title: "规则", dataIndex: "name" },
                  { title: "类型", dataIndex: "rule_type", width: 140, render: (v) => <Tag>{v}</Tag> },
                  {
                    title: "配置",
                    dataIndex: "config",
                    render: (v) => (
                      <Typography.Text className="mono" ellipsis style={{ maxWidth: 380, fontSize: 11 }}>
                        {JSON.stringify(v)}
                      </Typography.Text>
                    ),
                  },
                  { title: "版本", dataIndex: "version", width: 60 },
                  { title: "状态", dataIndex: "status", width: 100, render: (v) => <StatusTag status={v} /> },
                  {
                    title: "操作",
                    width: 150,
                    render: (_, r) => (
                      <Space size={4}>
                        <Button
                          size="small"
                          type="text"
                          icon={<ExperimentOutlined />}
                          onClick={() => {
                            setTestRule(r);
                            setTestResults([]);
                            setTestValues("");
                          }}
                        />
                        <Button size="small" type="link" disabled={r.status === "APPROVED"} onClick={() => approve(r.id)}>
                          审批
                        </Button>
                      </Space>
                    ),
                  },
                ]}
              />
            ),
          }}
          columns={[
            { title: "目标字段", dataIndex: "field", width: 200, render: (v) => <span className="mono">{v}</span> },
            {
              title: "规则数",
              width: 80,
              render: (_, g) => g.items.length,
            },
            {
              title: "状态",
              render: (_, g) => {
                const draft = g.items.filter((r: TransformRule) => r.status !== "APPROVED").length;
                return draft ? <Tag color="warning">{draft} 条待审批</Tag> : <Tag color="success">全部已审批</Tag>;
              },
            },
            {
              title: "说明",
              render: (_, g) => (
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {g.items.map((r: TransformRule) => r.rule_type).join(" → ")}
                </Typography.Text>
              ),
            },
          ]}
        />
      </Card>

      {preview && (
        <Card size="small" title="清洗预览（前 20 行，仅执行 APPROVED 规则）" style={{ marginTop: 12 }} styles={{ body: { padding: 0 } }}>
          <Table
            size="small"
            rowKey="row_number"
            dataSource={preview}
            pagination={false}
            scroll={{ x: "max-content" }}
            columns={[
              { title: "#", dataIndex: "row_number", width: 60, fixed: "left" },
              { title: "源值（节选）", dataIndex: "source", width: 260, render: (v) => <span className="mono">{JSON.stringify(v).slice(0, 120)}</span> },
              { title: "转换结果", dataIndex: "transformed", render: (v) => <span className="mono">{JSON.stringify(v)}</span> },
              {
                title: "错误",
                dataIndex: "errors",
                width: 220,
                render: (v: string[]) => (v.length ? <Typography.Text type="danger">{v.join("; ")}</Typography.Text> : "-"),
              },
            ]}
          />
        </Card>
      )}

      <Modal
        title={`规则测试：${testRule?.name ?? ""}`}
        open={!!testRule}
        onCancel={() => setTestRule(null)}
        onOk={submitTest}
        okText="执行测试"
        width={720}
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 8 }}
          message="测试在隔离环境执行，不写入任何数据；每行一个输入值。"
        />
        <Input.TextArea rows={5} value={testValues} onChange={(e) => setTestValues(e.target.value)} placeholder={"USD 1,000.00\n¥12,345.67\n"} />
        {testResults.length > 0 && (
          <Table
            size="small"
            style={{ marginTop: 12 }}
            rowKey={(r, i) => String(i)}
            pagination={false}
            dataSource={testResults}
            columns={[
              { title: "输入", dataIndex: "input" },
              { title: "输出", dataIndex: "output" },
              { title: "结果", dataIndex: "ok", width: 80, render: (v) => (v ? <Tag color="success">OK</Tag> : <Tag color="error">FAIL</Tag>) },
              { title: "错误", dataIndex: "error" },
            ]}
          />
        )}
      </Modal>

      <Modal title="新增清洗规则" open={addOpen} onCancel={() => setAddOpen(false)} onOk={createRule} okText="创建（DRAFT）" width={640}>
        <Form form={form} layout="vertical" initialValues={{ priority: 10 }}>
          <Form.Item name="target_field" label="目标字段" rules={[{ required: true }]}>
            <Select options={(rules.data?.fields ?? []).map((f) => ({ value: f, label: f }))} />
          </Form.Item>
          <Form.Item name="rule_type" label="规则类型" rules={[{ required: true }]}>
            <Select
              options={Object.entries(rules.data?.catalog ?? {}).map(([key, meta]: any) => ({
                value: key,
                label: `${meta.label} (${key})`,
              }))}
            />
          </Form.Item>
          <Form.Item name="name" label="规则名称">
            <Input placeholder="例如：金额格式规范化" />
          </Form.Item>
          <Form.Item name="priority" label="优先级（小者先执行）">
            <InputNumber min={1} max={999} style={{ width: "100%" }} />
          </Form.Item>
          <Form.Item name="config" label="配置（JSON）" rules={[{ required: true, message: "请输入 JSON 配置" }]}>
            <Input.TextArea rows={5} className="mono" placeholder='{"quantize":"0.01","default":"0"}' />
          </Form.Item>
          <Form.Item name="rationale" label="说明">
            <Input />
          </Form.Item>
        </Form>
      </Modal>
    </>
  );
};
