import React, { useEffect, useState } from "react";
import { Alert, Button, Card, Col, Descriptions, Empty, Input, Row, Select, Space, Table, Tag, Typography } from "antd";
import { SearchOutlined } from "@ant-design/icons";
import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import type { Lineage, TargetSchema } from "../api/types";
import { JsonBlock, NoProject, PageHeader, SectionTitle } from "../components/ui";
import { useApp } from "../state";

export const LineagePage: React.FC = () => {
  const { project } = useApp();
  const [recordId, setRecordId] = useState("");
  const [table, setTable] = useState<string | undefined>();
  const [query, setQuery] = useState<{ id: string; table?: string } | null>(null);
  const [searchParams] = useSearchParams();

  // 从「数据核对」的差异行跳转过来时，URL 会带 record / table，直接发起追溯查询
  useEffect(() => {
    const record = searchParams.get("record");
    if (!record) return;
    const table = searchParams.get("table") ?? undefined;
    setRecordId(record);
    setTable(table);
    setQuery({ id: record, table });
  }, [searchParams]);

  const targets = useQuery({
    queryKey: ["target-schemas", project?.id],
    queryFn: () => api.get<{ items: TargetSchema[] }>(`/projects/${project!.id}/target-schemas`),
    enabled: !!project,
  });

  const lineage = useQuery({
    queryKey: ["lineage", query],
    queryFn: () =>
      api.get<Lineage>(`/lineage/target/${encodeURIComponent(query!.id)}${query!.table ? `?table=${query!.table}` : ""}`),
    enabled: !!query,
    retry: false,
  });

  if (!project) return <NoProject />;

  const search = () => {
    if (!recordId.trim()) return;
    setQuery({ id: recordId.trim(), table });
    setTimeout(() => lineage.refetch(), 0);
  };

  const data = lineage.data;

  return (
    <>
      <PageHeader
        title="数据追溯"
        description="任一目标记录 → 原始文件 / Sheet / 行号 / 记录 ID → 字段映射 → 清洗规则版本 → 校验结果 → 审核 → 迁移批次 → 目标记录。"
      />

      <Card size="small" style={{ marginBottom: 12 }}>
        <Space wrap>
          <Input
            style={{ width: 320 }}
            placeholder="输入目标记录 ID，例如 C000002"
            value={recordId}
            onChange={(e) => setRecordId(e.target.value)}
            onPressEnter={search}
          />
          <Select
            allowClear
            style={{ width: 260 }}
            placeholder="目标表（可选）"
            value={table}
            onChange={setTable}
            options={(targets.data?.items ?? []).map((t) => ({ value: t.physical_table, label: t.physical_table }))}
          />
          <Button type="primary" icon={<SearchOutlined />} onClick={search}>
            查询链路
          </Button>
        </Space>
      </Card>

      {lineage.isError && <Alert type="error" showIcon message="未找到该目标记录的迁移记录" />}

      {data && (
        <Row gutter={12}>
          <Col span={14}>
            <Card size="small" title="迁移链路">
              <div className="chain-item">
                <h4>① 原始数据源</h4>
                <Descriptions size="small" column={2} bordered>
                  <Descriptions.Item label="文件">{data.source.file}</Descriptions.Item>
                  <Descriptions.Item label="Sheet">{data.source.sheet}</Descriptions.Item>
                  <Descriptions.Item label="原始行号">{data.source.row_number}</Descriptions.Item>
                  <Descriptions.Item label="源记录 ID">
                    <span className="mono">{data.source.source_record_id}</span>
                  </Descriptions.Item>
                </Descriptions>
                <div style={{ marginTop: 8 }}>
                  <SectionTitle>原始行数据</SectionTitle>
                  <JsonBlock value={data.source.row_data ?? {}} maxHeight={160} />
                </div>
              </div>

              <div className="chain-item">
                <h4>② 字段映射（已审批）</h4>
                <Table
                  size="small"
                  rowKey={(r) => `${r.source_field}-${r.target_field}`}
                  pagination={false}
                  dataSource={data.mappings}
                  columns={[
                    { title: "源字段", dataIndex: "source_field" },
                    { title: "目标字段", dataIndex: "target_field" },
                    { title: "方式", dataIndex: "method", width: 110, render: (v) => <Tag>{v}</Tag> },
                    { title: "置信度", dataIndex: "confidence", width: 80, render: (v) => v?.toFixed(2) },
                  ]}
                />
              </div>

              <div className="chain-item">
                <h4>③ 执行的清洗规则（按目标字段）</h4>
                <Space wrap>
                  {(data.rules_applied ?? []).map((r, i) => (
                    <Tag key={i} color="blue">
                      {r.target_field}: {r.rule_type} v{r.version}
                    </Tag>
                  ))}
                  {!data.rules_applied?.length && <Typography.Text type="secondary">该行未命中任何清洗规则</Typography.Text>}
                </Space>
              </div>

              <div className="chain-item">
                <h4>④ 校验结果</h4>
                {data.validation.length ? (
                  <Table
                    size="small"
                    rowKey={(r) => `${r.rule}-${r.message}`}
                    pagination={false}
                    dataSource={data.validation}
                    columns={[
                      { title: "规则", dataIndex: "rule" },
                      { title: "级别", dataIndex: "severity", width: 90 },
                      { title: "状态", dataIndex: "status", width: 90 },
                      { title: "消息", dataIndex: "message" },
                    ]}
                  />
                ) : (
                  <Typography.Text type="secondary">该行在本次迁移关联的校验中无失败记录。</Typography.Text>
                )}
              </div>

              <div className="chain-item">
                <h4>⑤ 迁移批次</h4>
                <Space split="·">
                  <span>批次 #{data.batch.batch_no}</span>
                  <Tag>{data.batch.status}</Tag>
                  <span>{data.batch.finished_at ? new Date(data.batch.finished_at).toLocaleString() : "-"}</span>
                </Space>
              </div>

              <div className="chain-item" style={{ paddingBottom: 0 }}>
                <h4>⑥ 目标记录</h4>
                <JsonBlock value={data.target_record ?? {}} maxHeight={240} />
              </div>
            </Card>
          </Col>
          <Col span={10}>
            <Card size="small" title="链路元数据">
              <Descriptions size="small" column={1} bordered>
                <Descriptions.Item label="目标表">{data.target_table}</Descriptions.Item>
                <Descriptions.Item label="目标记录 ID">{data.target_record_id}</Descriptions.Item>
                <Descriptions.Item label="映射条数">{data.mappings.length}</Descriptions.Item>
                <Descriptions.Item label="执行规则数">{data.rules_applied?.length ?? 0}</Descriptions.Item>
              </Descriptions>
            </Card>
            <Card size="small" title="说明" style={{ marginTop: 12 }}>
              <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
                链路数据来自 <span className="mono">migration_records.lineage</span> 快照与实时关联查询。
                规则版本取自执行时快照，即使后续规则被修改，也不会改变历史追溯结果。
              </Typography.Paragraph>
              <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
                敏感字段在审计、AI 请求与报告中已脱敏；原始行集保留明文以支持真实迁移，访问受鉴权与租户隔离约束。
              </Typography.Paragraph>
            </Card>
            <Card size="small" title="尝试输入" style={{ marginTop: 12 }}>
              <Space wrap>
                {(data.target_table && <Tag>{data.target_record_id}</Tag>) || <Empty description="先查询一条记录" />}
              </Space>
            </Card>
          </Col>
        </Row>
      )}

      {!data && !lineage.isError && (
        <Card size="small">
          <Empty description="输入目标记录 ID（例如客户编码 C000002）查询完整链路" />
        </Card>
      )}
    </>
  );
};
