import React, { useState } from "react";
import {
  Alert,
  Button,
  Card,
  Col,
  Descriptions,
  Empty,
  Form,
  InputNumber,
  Modal,
  Popconfirm,
  Progress,
  Row,
  Select,
  Space,
  Switch,
  Table,
  Tag,
  Typography, App as AntApp } from "antd";
import { CloudDownloadOutlined, DatabaseOutlined, RedoOutlined, RollbackOutlined } from "@ant-design/icons";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type { Batch, TargetSchema } from "../api/types";
import { NoProject, PageHeader, SectionTitle, StatCard, StatusTag } from "../components/ui";
import { useApp } from "../state";

export const MigrationPage: React.FC = () => {
  const { project, user } = useApp();
  const { message } = AntApp.useApp();
  const qc = useQueryClient();
  const [targetId, setTargetId] = useState<string | undefined>();
  const [selected, setSelected] = useState<Batch | null>(null);
  const [busy, setBusy] = useState(false);
  const [inject, setInject] = useState(false);
  const [chunk, setChunk] = useState(500);

  const targets = useQuery({
    queryKey: ["target-schemas", project?.id],
    queryFn: () => api.get<{ items: TargetSchema[] }>(`/projects/${project!.id}/target-schemas`),
    enabled: !!project,
  });
  const batches = useQuery({
    queryKey: ["batches", project?.id],
    queryFn: () => api.get<{ items: Batch[] }>(`/projects/${project!.id}/migrations`),
    enabled: !!project,
    refetchInterval: 4000,
  });
  const current = selected ?? batches.data?.items[0] ?? null;
  const targetRows = useQuery({
    queryKey: ["target-rows", current?.id],
    queryFn: () => api.get<{ items: Record<string, string>[]; total: number; table: string }>(`/migrations/${current!.id}/target-rows?page_size=10`),
    enabled: !!current,
  });

  if (!project) return <NoProject />;

  const create = async () => {
    if (!targetId) return;
    setBusy(true);
    try {
      const res = await api.post<Batch>(`/projects/${project.id}/migrations`, {
        target_schema_id: targetId,
        chunk_size: chunk,
        idempotency_key: `ui-${Date.now()}`,
        inject_fault_at: inject ? 15 : null,
      });
      setSelected(res);
      message.success(`批次 #${res.batch_no} 执行完成：${res.status}`);
      await qc.invalidateQueries({ queryKey: ["batches"] });
    } catch (err) {
      message.error((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const retry = async (b: Batch) => {
    try {
      const res = await api.post<Batch>(`/migrations/${b.id}/retry`);
      setSelected(res);
      message.success(`重试完成：${res.status}`);
      await qc.invalidateQueries({ queryKey: ["batches"] });
    } catch (err) {
      message.error((err as Error).message);
    }
  };

  const rollback = async (b: Batch) => {
    try {
      const res = await api.post<any>(`/migrations/${b.id}/rollback`, { confirm: true });
      setSelected(res.batch);
      message.success(`回滚完成：删除 ${res.deleted} 行`);
      await qc.invalidateQueries({ queryKey: ["batches"] });
    } catch (err) {
      message.error((err as Error).message);
    }
  };

  const progress = (b: Batch) => {
    const processed = b.succeeded + b.updated + b.failed + b.skipped + b.quarantined;
    return b.total_records ? Math.min(100, Math.round((processed / b.total_records) * 100)) : 0;
  };

  return (
    <>
      <PageHeader
        title="数据迁移"
        description="分块事务 + 自然键幂等 + 断点重试 + 批次级回滚。迁移前必须有已审批映射、已审批规则与已完成的质量校验。"
      />

      <Card size="small" style={{ marginBottom: 12 }}>
        <Row gutter={12} align="bottom">
          <Col span={10}>
            <SectionTitle>目标 Schema</SectionTitle>
            <Select
              style={{ width: "100%" }}
              placeholder="选择目标 Schema"
              value={targetId}
              onChange={setTargetId}
              options={(targets.data?.items ?? []).map((t) => ({ value: t.id, label: `${t.name} → ${t.physical_table}` }))}
            />
          </Col>
          <Col span={4}>
            <SectionTitle>分块大小</SectionTitle>
            <InputNumber min={1} max={5000} value={chunk} onChange={(v) => setChunk(v ?? 500)} style={{ width: "100%" }} />
          </Col>
          <Col span={5}>
            <SectionTitle>故障注入（演示）</SectionTitle>
            <Space>
              <Switch checked={inject} onChange={setInject} />
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                第 15 行失败
              </Typography.Text>
            </Space>
          </Col>
          <Col span={5}>
            <Button type="primary" icon={<DatabaseOutlined />} loading={busy} disabled={!targetId} onClick={create} block>
              创建并执行迁移
            </Button>
          </Col>
        </Row>
      </Card>

      <Row gutter={12}>
        <Col span={9}>
          <Card size="small" title="迁移批次" styles={{ body: { padding: 0 } }}>
            <Table
              size="small"
              rowKey="id"
              loading={batches.isLoading}
              dataSource={batches.data?.items ?? []}
              pagination={false}
              onRow={(r) => ({ onClick: () => setSelected(r) })}
              rowClassName={(r) => (r.id === current?.id ? "ant-table-row-selected" : "")}
              locale={{ emptyText: <Empty description="尚无迁移批次" /> }}
              columns={[
                { title: "批次", dataIndex: "batch_no", width: 66, render: (v) => `#${v}` },
                { title: "状态", dataIndex: "status", width: 130, render: (v) => <StatusTag status={v} /> },
                {
                  title: "进度",
                  render: (_, r) => <Progress percent={progress(r)} size="small" status={r.status === "FAILED" ? "exception" : undefined} />,
                },
                { title: "成功", dataIndex: "succeeded", width: 64 },
                { title: "失败", dataIndex: "failed", width: 64 },
              ]}
            />
          </Card>
        </Col>

        <Col span={15}>
          {current ? (
            <>
              <Card
                size="small"
                title={`批次 #${current.batch_no} 详情`}
                extra={
                  <Space>
                    <Button size="small" icon={<CloudDownloadOutlined />} onClick={() => api.download(`/migrations/${current.id}/report.md`, `report-${current.batch_no}.md`)}>
                      导出报告
                    </Button>
                    <Button
                      size="small"
                      icon={<RedoOutlined />}
                      disabled={!["PARTIAL_SUCCESS", "FAILED"].includes(current.status)}
                      onClick={() => retry(current)}
                    >
                      断点重试
                    </Button>
                    <Popconfirm
                      title="确认回滚该批次？"
                      description="仅删除本批写入且未被后续修改的数据；存在冲突将拒绝。"
                      onConfirm={() => rollback(current)}
                      okText="确认回滚"
                    >
                      <Button
                        size="small"
                        danger
                        icon={<RollbackOutlined />}
                        disabled={user?.role !== "ADMIN" || !["COMPLETED", "PARTIAL_SUCCESS", "FAILED"].includes(current.status)}
                      >
                        回滚
                      </Button>
                    </Popconfirm>
                  </Space>
                }
              >
                <Row gutter={12} style={{ marginBottom: 10 }}>
                  <Col span={5}>
                    <StatCard label="总记录" value={current.total_records} />
                  </Col>
                  <Col span={5}>
                    <StatCard label="新增" value={current.succeeded} tone="#237804" />
                  </Col>
                  <Col span={5}>
                    <StatCard label="更新" value={current.updated} />
                  </Col>
                  <Col span={5}>
                    <StatCard label="失败" value={current.failed} tone="#cf1322" />
                  </Col>
                  <Col span={4}>
                    <StatCard label="隔离/跳过" value={`${current.quarantined}/${current.skipped}`} />
                  </Col>
                </Row>
                <Descriptions size="small" column={3} bordered>
                  <Descriptions.Item label="状态"><StatusTag status={current.status} /></Descriptions.Item>
                  <Descriptions.Item label="幂等键"><span className="mono">{current.idempotency_key}</span></Descriptions.Item>
                  <Descriptions.Item label="重试次数">{current.retry_count}</Descriptions.Item>
                  <Descriptions.Item label="开始">{(current.started_at && new Date(current.started_at).toLocaleString()) || "-"}</Descriptions.Item>
                  <Descriptions.Item label="结束">{(current.finished_at && new Date(current.finished_at).toLocaleString()) || "-"}</Descriptions.Item>
                  <Descriptions.Item label="检查点">
                    <span className="mono">{JSON.stringify(current.checkpoint)}</span>
                  </Descriptions.Item>
                </Descriptions>
                {current.error_summary?.failures?.length ? (
                  <Alert
                    style={{ marginTop: 10 }}
                    type="error"
                    showIcon
                    message={`失败定位：共 ${current.error_summary.failures.length} 条`}
                    description={
                      <div style={{ maxHeight: 120, overflow: "auto", fontSize: 12 }}>
                        {current.error_summary.failures.map((f, i) => (
                          <div key={i}>
                            行 {f.row_number}：{f.error}
                          </div>
                        ))}
                      </div>
                    }
                  />
                ) : null}
              </Card>

              <Card
                size="small"
                style={{ marginTop: 12 }}
                title={`目标表数据（${targetRows.data?.table ?? ""}，共 ${targetRows.data?.total ?? 0} 行）`}
                styles={{ body: { padding: 0 } }}
              >
                <Table
                  size="small"
                  rowKey={(r) => String(r.id)}
                  dataSource={targetRows.data?.items ?? []}
                  pagination={false}
                  scroll={{ x: "max-content" }}
                  columns={Object.keys(targetRows.data?.items[0] ?? {})
                    .filter((k) => !k.startsWith("_"))
                    .slice(0, 9)
                    .map((k) => ({ title: k, dataIndex: k, ellipsis: true }))}
                />
              </Card>
            </>
          ) : (
            <Card size="small">
              <Empty description="选择左侧批次查看详情" />
            </Card>
          )}
        </Col>
      </Row>
    </>
  );
};
