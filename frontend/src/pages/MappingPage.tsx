import React, { useEffect, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Col,
  Empty,
  Modal,
  Progress,
  Row,
  Select,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography, App as AntApp } from "antd";
import { CheckOutlined, CloseOutlined, ThunderboltOutlined } from "@ant-design/icons";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type { Mapping, SourceSchema, TargetSchema } from "../api/types";
import { Confidence, NoProject, PageHeader, SectionTitle, StatCard, StatusTag } from "../components/ui";
import { useApp } from "../state";

export const MappingPage: React.FC = () => {
  const { project, ai } = useApp();
  const { message } = AntApp.useApp();
  const qc = useQueryClient();
  const [sourceId, setSourceId] = useState<string | undefined>();
  const [targetId, setTargetId] = useState<string | undefined>();
  const [busy, setBusy] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [template, setTemplate] = useState<{ code: string; entity: string } | null>(null);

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
  const templates = useQuery({
    queryKey: ["industry-templates"],
    queryFn: () => api.get<{ items: { code: string; name: string; entities: { entity: string; name: string }[] }[] }>("/industry-templates"),
  });

  // 默认选中第一个数据集/目标 Schema，避免用户进入页面看到空表
  useEffect(() => {
    if (!sourceId && sources.data?.items.length) setSourceId(sources.data.items[0].id);
  }, [sourceId, sources.data]);
  useEffect(() => {
    if (!targetId && targets.data?.items.length) setTargetId(targets.data.items[0].id);
  }, [targetId, targets.data]);

  const mappings = useQuery({
    queryKey: ["mappings", project?.id, sourceId, targetId],
    queryFn: () =>
      api.get<{ items: Mapping[] }>(`/projects/${project!.id}/mappings?source_schema_id=${sourceId}&target_schema_id=${targetId}`),
    enabled: !!project && !!sourceId && !!targetId,
  });

  if (!project) return <NoProject />;

  const currentTarget = targets.data?.items.find((t) => t.id === targetId);

  const createTarget = async () => {
    if (!template) return;
    try {
      const created = await api.post<TargetSchema>(`/projects/${project.id}/target-schemas`, {
        template_code: template.code,
        entity: template.entity,
      });
      message.success(`目标 Schema 已创建：${created.physical_table}`);
      setCreateOpen(false);
      setTargetId(created.id);
      await qc.invalidateQueries({ queryKey: ["target-schemas"] });
    } catch (err) {
      message.error((err as Error).message);
    }
  };

  const suggest = async () => {
    if (!sourceId || !targetId) return;
    setBusy(true);
    try {
      const data = await api.post<{ ai_status: string; ai_error?: string; mappings: Mapping[] }>("/mappings/suggest", {
        source_schema_id: sourceId,
        target_schema_id: targetId,
        use_ai: true,
        business_context: project.business_context,
      });
      if (data.ai_status === "DISABLED") {
        message.info("AI Provider 未启用，已使用名称/类型/同义词基线生成建议；仍需人工审批");
      } else if (data.ai_status === "FAILED" || data.ai_status === "PARTIAL") {
        message.warning(`AI 部分失败，已回退基线：${data.ai_error ?? ""}`);
      } else {
        message.success(`已生成 ${data.mappings.length} 条建议`);
      }
      await qc.invalidateQueries({ queryKey: ["mappings"] });
    } catch (err) {
      message.error((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const decide = async (ids: string[], status: "APPROVED" | "REJECTED") => {
    await api.post("/mappings/decisions", { ids, status, note: status === "APPROVED" ? "人工审批通过" : "人工拒绝" });
    await qc.invalidateQueries({ queryKey: ["mappings"] });
    message.success(`已${status === "APPROVED" ? "通过" : "拒绝"} ${ids.length} 条`);
  };

  const items = mappings.data?.items ?? [];
  const approved = items.filter((m) => m.status === "APPROVED");
  const pending = items.filter((m) => ["SUGGESTED", "NEEDS_REVIEW", "PENDING"].includes(m.status));
  const required = currentTarget?.fields.filter((f) => f.required).map((f) => f.name) ?? [];
  const missingRequired = required.filter((r) => !approved.find((m) => m.target_field === r));

  return (
    <>
      <PageHeader
        title="Schema 映射"
        description="AI 与名称基线只提供建议；映射必须人工审批后才可用于清洗与迁移。仅名称相似不会自动通过。"
        extra={
          <Button onClick={() => setCreateOpen(true)}>创建目标 Schema</Button>
        }
      />

      <Card size="small" style={{ marginBottom: 12 }}>
        <Row gutter={12} align="middle">
          <Col span={9}>
            <SectionTitle>源数据集</SectionTitle>
            <Select
              style={{ width: "100%" }}
              placeholder="选择已解析的源数据集"
              value={sourceId}
              onChange={setSourceId}
              options={(sources.data?.items ?? []).map((s) => ({
                value: s.id,
                label: `${s.sheet_name || "CSV"} · ${s.row_count} 行 · v${s.version}`,
              }))}
            />
          </Col>
          <Col span={9}>
            <SectionTitle>目标 Schema</SectionTitle>
            <Select
              style={{ width: "100%" }}
              placeholder="选择目标 Schema"
              value={targetId}
              onChange={setTargetId}
              options={(targets.data?.items ?? []).map((t) => ({
                value: t.id,
                label: `${t.name} · ${t.physical_table}`,
              }))}
            />
          </Col>
          <Col span={6} style={{ paddingTop: 24 }}>
            <Space>
              <Button type="primary" icon={<ThunderboltOutlined />} loading={busy} disabled={!sourceId || !targetId} onClick={suggest}>
                生成映射建议
              </Button>
              <Button disabled={!pending.length} onClick={() => decide(pending.map((m) => m.id), "APPROVED")}>
                全部通过
              </Button>
            </Space>
          </Col>
        </Row>
      </Card>

      {!targets.data?.items.length && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message="该项目还没有目标 Schema"
          description="请先点击右上角「创建目标 Schema」，从行业模板中选择实体。模板会同时写入默认清洗规则与质量规则。"
        />
      )}

      <Row gutter={12} style={{ marginBottom: 12 }}>
        <Col span={6}>
          <StatCard label="目标字段" value={currentTarget?.fields.length ?? "-"} />
        </Col>
        <Col span={6}>
          <StatCard label="已审批映射" value={approved.length} />
        </Col>
        <Col span={6}>
          <StatCard label="待处理" value={pending.length} tone="#d48806" />
        </Col>
        <Col span={6}>
          <StatCard
            label="必填覆盖"
            value={required.length ? `${Math.round(((required.length - missingRequired.length) / required.length) * 100)}%` : "-"}
            tone={missingRequired.length ? "#cf1322" : "#237804"}
            hint={missingRequired.length ? `缺失: ${missingRequired.join(", ")}` : "所有必填字段已映射"}
          />
        </Col>
      </Row>

      <Card
        size="small"
        title={
          <Space>
            <span>映射清单</span>
            {ai && <Tag color={ai.enabled ? "green" : "default"}>{ai.enabled ? `AI: ${ai.provider}` : "本地基线模式"}</Tag>}
            <Progress
              percent={items.length ? Math.round((approved.length / items.length) * 100) : 0}
              size="small"
              style={{ width: 120 }}
            />
          </Space>
        }
        styles={{ body: { padding: 0 } }}
      >
        <Table
          size="small"
          rowKey="id"
          loading={mappings.isLoading}
          dataSource={items}
          pagination={false}
          locale={{ emptyText: <Empty description="选择数据集与目标 Schema 后生成建议" /> }}
          columns={[
            { title: "源字段", dataIndex: "source_field", width: 160, render: (v) => <span className="mono">{v ?? "(常量)"}</span> },
            {
              title: "目标字段",
              dataIndex: "target_field",
              width: 190,
              render: (v) => (
                <Space size={4}>
                  <span className="mono">{v}</span>
                  {required.includes(v) && <Tag color="red" bordered={false}>必填</Tag>}
                </Space>
              ),
            },
            { title: "状态", dataIndex: "status", width: 130, render: (v) => <StatusTag status={v} /> },
            { title: "方式", dataIndex: "method", width: 110, render: (v) => <Tag bordered={false}>{v}</Tag> },
            { title: "置信度（模型估计）", dataIndex: "confidence", width: 150, render: (v) => <Confidence value={v} /> },
            {
              title: "依据",
              dataIndex: "reason",
              render: (v, r) => (
                <Tooltip title={r.reason}>
                  <Typography.Text ellipsis style={{ maxWidth: 320, fontSize: 12 }}>
                    {r.business_meaning ? `${r.business_meaning} · ` : ""}
                    {v}
                  </Typography.Text>
                </Tooltip>
              ),
            },
            {
              title: "操作",
              width: 150,
              render: (_, r) => (
                <Space size={4}>
                  <Button
                    size="small"
                    type="text"
                    icon={<CheckOutlined />}
                    disabled={r.status === "APPROVED"}
                    onClick={() => decide([r.id], "APPROVED")}
                  />
                  <Button
                    size="small"
                    type="text"
                    danger
                    icon={<CloseOutlined />}
                    disabled={r.status === "REJECTED"}
                    onClick={() => decide([r.id], "REJECTED")}
                  />
                </Space>
              ),
            },
          ]}
        />
      </Card>

      <Modal
        title="创建目标 Schema"
        open={createOpen}
        onCancel={() => setCreateOpen(false)}
        onOk={createTarget}
        okButtonProps={{ disabled: !template }}
        okText="创建"
      >
        <Space direction="vertical" style={{ width: "100%" }} size={12}>
          <Alert
            type="info"
            showIcon
            message="同一项目同一实体只允许一个目标 Schema。模板会预置清洗规则（DRAFT）与质量规则（ACTIVE）。"
          />
          <div>
            <div className="section-title">行业</div>
            <Select
              style={{ width: "100%" }}
              placeholder="选择行业模板"
              onChange={(code) => {
                const found = templates.data?.items.find((t) => t.code === code);
                setTemplate(found ? { code, entity: found.entities[0].entity } : null);
              }}
              options={(templates.data?.items ?? []).map((t) => ({ value: t.code, label: t.name }))}
            />
          </div>
          <div>
            <div className="section-title">实体</div>
            <Select
              style={{ width: "100%" }}
              value={template?.entity}
              onChange={(entity) => template && setTemplate({ ...template, entity })}
              options={
                templates.data?.items
                  .find((t) => t.code === template?.code)
                  ?.entities.map((e) => ({ value: e.entity, label: `${e.name} (${e.entity})` })) ?? []
              }
            />
          </div>
        </Space>
      </Modal>
    </>
  );
};
