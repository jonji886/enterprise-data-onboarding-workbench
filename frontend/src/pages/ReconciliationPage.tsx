import React, { useState } from "react";
import { Alert, Button, Card, Empty, Select, Space, Table, Tag, Tooltip, Typography } from "antd";
import { CloudDownloadOutlined, PlayCircleOutlined, ReloadOutlined } from "@ant-design/icons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type { Batch } from "../api/types";
import { JsonBlock, NoProject, PageHeader, SectionTitle, StatCard } from "../components/ui";
import { useApp } from "../state";

interface Check {
  name: string;
  label: string;
  status: "PASS" | "FAIL" | "SKIP";
  expected: unknown;
  actual: unknown;
  difference: unknown;
  error_count: number;
  details: Record<string, any>;
  checked_at: string;
}

interface ReconciliationResult {
  run_id: string;
  batch_id: string;
  batch_no: number;
  status: "PASS" | "FAIL";
  summary: {
    status: string;
    check_count: number;
    passed: number;
    failed: number;
    skipped: number;
    differences: number;
    truncated: boolean;
    rows_checked?: number;
  };
  checks: Check[];
  differences: DiffItem[];
  duration_ms: number;
  difference_counts?: Record<string, number>;
}

interface DiffItem {
  id?: string;
  dimension: string;
  difference_type: string;
  severity: string;
  source_ref: Record<string, any>;
  target_ref: Record<string, any>;
  expected: Record<string, any>;
  actual: Record<string, any>;
  detail: string;
  detected_at?: string;
}

const STATUS_TAG: Record<string, { color: string; text: string }> = {
  PASS: { color: "green", text: "通过" },
  FAIL: { color: "red", text: "存在差异" },
  SKIP: { color: "default", text: "不适用" },
};

const TYPE_TEXT: Record<string, string> = {
  MISSING_IN_TARGET: "目标缺失",
  EXTRA_IN_TARGET: "目标多余",
  VALUE_MISMATCH: "值不一致",
  TYPE_MISMATCH: "类型不符",
  DUPLICATE_KEY: "自然键重复",
  NULL_VIOLATION: "空值违规",
  ORPHAN_REFERENCE: "引用孤儿",
  COUNT_MISMATCH: "数量/金额不符",
};

const renderValue = (value: unknown) => {
  if (value === null || value === undefined) return <Typography.Text type="secondary">—</Typography.Text>;
  if (typeof value === "object") {
    return (
      <Typography.Text style={{ fontSize: 12 }}>
        {JSON.stringify(value).slice(0, 80)}
      </Typography.Text>
    );
  }
  return <span>{String(value)}</span>;
};

export const ReconciliationPage: React.FC = () => {
  const { project } = useApp();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [batchId, setBatchId] = useState<string | undefined>();
  const [dimension, setDimension] = useState<string | undefined>();
  const [differenceType, setDifferenceType] = useState<string | undefined>();
  const [page, setPage] = useState(1);

  const batches = useQuery({
    queryKey: ["batches", project?.id],
    queryFn: () => api.get<{ items: Batch[] }>(`/projects/${project!.id}/migrations`),
    enabled: !!project,
  });

  const current = batchId ?? batches.data?.items[0]?.id;

  const result = useQuery<ReconciliationResult | null>({
    queryKey: ["reconciliation", current],
    queryFn: async () => {
      try {
        return await api.get<ReconciliationResult>(`/migrations/${current}/reconciliation`);
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) return null;
        throw err;
      }
    },
    enabled: !!current,
    retry: false,
  });

  const runId = result.data?.run_id;

  const differences = useQuery<{ items: DiffItem[]; total: number }>({
    queryKey: ["recon-diffs", runId, dimension, differenceType, page],
    queryFn: () =>
      api.get<{ items: DiffItem[]; total: number }>(
        `/reconciliation/runs/${runId}/differences?page=${page}&page_size=20` +
          `${dimension ? `&dimension=${dimension}` : ""}${differenceType ? `&difference_type=${differenceType}` : ""}`,
      ),
    enabled: !!runId && (result.data?.summary.differences ?? 0) > 0,
  });

  const run = useMutation({
    mutationFn: () => api.post<ReconciliationResult>(`/migrations/${current}/reconciliation`),
    onSuccess: () => {
      setPage(1);
      qc.invalidateQueries({ queryKey: ["reconciliation", current] });
      qc.invalidateQueries({ queryKey: ["recon-diffs"] });
    },
  });

  if (!project) return <NoProject />;

  const data = result.data;
  const summary = data?.summary;

  const jumpToSource = (item: DiffItem) => {
    const record = item.target_ref?.natural_key;
    const table = item.target_ref?.table;
    if (!record) return;
    navigate(`/lineage?record=${encodeURIComponent(String(record))}${table ? `&table=${table}` : ""}`);
  };

  return (
    <>
      <PageHeader
        title="数据核对"
        description="12 个维度逐项核对：预期值由「已审批映射 + 已审批转换规则」重算，不是拿源数据直接比；每条差异可定位到源文件行与目标行。"
        extra={
          <Space>
            <Select
              style={{ width: 240 }}
              value={current}
              onChange={(v) => {
                setBatchId(v);
                setPage(1);
              }}
              placeholder="选择迁移批次"
              options={(batches.data?.items ?? []).map((b) => ({ value: b.id, label: `#${b.batch_no} · ${b.status}` }))}
            />
            <Button
              type="primary"
              icon={<PlayCircleOutlined />}
              loading={run.isPending}
              disabled={!current}
              onClick={() => run.mutate()}
            >
              运行核对
            </Button>
            <Button
              icon={<ReloadOutlined />}
              onClick={() => result.refetch()}
              disabled={!current}
            >
              刷新
            </Button>
            {runId && (
              <Button
                icon={<CloudDownloadOutlined />}
                onClick={() => api.download(`/reconciliation/runs/${runId}/export.csv`, `reconciliation-${runId}.csv`)}
              >
                导出差异 CSV
              </Button>
            )}
          </Space>
        }
      />

      {run.isError && (
        <Alert type="error" showIcon style={{ marginBottom: 12 }} message={(run.error as Error).message} />
      )}

      {!current && (
        <Card size="small">
          <Empty description="尚无迁移批次，请先在「数据迁移」执行一次迁移" />
        </Card>
      )}

      {current && !data && !result.isLoading && (
        <Card size="small">
          <Empty description="该批次还没有核对记录，点击右上角「运行核对」" />
        </Card>
      )}

      {data && summary && (
        <>
          <Alert
            type={data.status === "PASS" ? "success" : "error"}
            showIcon
            style={{ marginBottom: 12 }}
            message={
              data.status === "PASS"
                ? `核对通过：${summary.check_count} 个维度全部符合预期（${summary.skipped} 项不适用）`
                : `核对未通过：${summary.failed} 个维度存在差异，共 ${summary.differences} 条差异记录`
            }
            description={
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                运行 #{data.run_id.slice(0, 8)} · 耗时 {data.duration_ms}ms · 核对目标行 {summary.rows_checked ?? 0} 行
                {summary.truncated ? " · 差异过多，仅保留前 500 条明细" : ""}
              </Typography.Text>
            }
          />

          <Space size={12} style={{ marginBottom: 12, width: "100%" }} wrap>
            <StatCard label="核对结论" value={data.status === "PASS" ? "通过" : "不通过"} tone={data.status === "PASS" ? "#237804" : "#cf1322"} />
            <StatCard label="通过维度" value={`${summary.passed}/${summary.check_count}`} />
            <StatCard label="差异记录" value={summary.differences} tone={summary.differences ? "#cf1322" : undefined} />
            <StatCard label="不适用维度" value={summary.skipped} hint="如无外键规则/无金额字段" />
          </Space>

          <Card size="small" style={{ marginBottom: 12 }}>
            <SectionTitle hint="expected 为映射+规则重算结果，actual 为目标库当前值">核对维度</SectionTitle>
            <Table<Check>
              size="small"
              rowKey="name"
              pagination={false}
              dataSource={data.checks}
              columns={[
                { title: "维度", dataIndex: "label", width: 160 },
                {
                  title: "结论",
                  dataIndex: "status",
                  width: 110,
                  render: (s: string) => <Tag color={STATUS_TAG[s]?.color}>{STATUS_TAG[s]?.text ?? s}</Tag>,
                },
                { title: "预期", dataIndex: "expected", width: 140, render: renderValue },
                { title: "实际", dataIndex: "actual", width: 140, render: renderValue },
                { title: "差异", dataIndex: "difference", width: 100, render: renderValue },
                { title: "错误数", dataIndex: "error_count", width: 90 },
                {
                  title: "详情",
                  dataIndex: "details",
                  render: (details: Record<string, unknown>) => (
                    <Tooltip title="展开查看该维度的样本与说明">
                      <Typography.Text style={{ fontSize: 12 }} ellipsis>
                        {JSON.stringify(details).slice(0, 110)}
                      </Typography.Text>
                    </Tooltip>
                  ),
                },
              ]}
              expandable={{
                expandedRowRender: (row) => <JsonBlock value={row.details} maxHeight={220} />,
              }}
            />
          </Card>

          <Card size="small">
            <SectionTitle hint={`共 ${summary.differences} 条`}>差异明细</SectionTitle>
            <Space wrap style={{ marginBottom: 8 }}>
              <Select
                allowClear
                placeholder="全部维度"
                style={{ width: 200 }}
                value={dimension}
                onChange={(v) => {
                  setDimension(v);
                  setPage(1);
                }}
                options={data.checks.map((c) => ({ value: c.name, label: c.label }))}
              />
              <Select
                allowClear
                placeholder="全部差异类型"
                style={{ width: 200 }}
                value={differenceType}
                onChange={(v) => {
                  setDifferenceType(v);
                  setPage(1);
                }}
                options={Object.entries(TYPE_TEXT).map(([value, label]) => ({ value, label }))}
              />
            </Space>
            <Table<DiffItem>
              size="small"
              rowKey={(r) => r.id ?? `${r.dimension}-${r.difference_type}-${r.detail}`}
              loading={differences.isLoading}
              dataSource={differences.data?.items ?? []}
              pagination={{
                current: page,
                pageSize: 20,
                total: differences.data?.total ?? 0,
                onChange: setPage,
                showSizeChanger: false,
              }}
              columns={[
                { title: "维度", dataIndex: "dimension", width: 150 },
                {
                  title: "类型",
                  dataIndex: "difference_type",
                  width: 130,
                  render: (t: string) => <Tag color={t === "EXTRA_IN_TARGET" ? "orange" : "red"}>{TYPE_TEXT[t] ?? t}</Tag>,
                },
                { title: "字段", width: 120, render: (_, r) => r.target_ref?.field ?? "—" },
                { title: "自然键", width: 150, render: (_, r) => r.target_ref?.natural_key ?? "—" },
                { title: "源行号", width: 90, render: (_, r) => r.source_ref?.row_number ?? r.source_ref?.lineage_row ?? "—" },
                { title: "预期", width: 130, render: (_, r) => renderValue(r.expected?.value) },
                { title: "实际", width: 130, render: (_, r) => renderValue(r.actual?.value) },
                { title: "说明", dataIndex: "detail", ellipsis: true },
                {
                  title: "操作",
                  width: 120,
                  render: (_, r) =>
                    r.target_ref?.natural_key ? (
                      <Button type="link" size="small" onClick={() => jumpToSource(r)}>
                        查看追溯
                      </Button>
                    ) : (
                      "—"
                    ),
                },
              ]}
            />
          </Card>
        </>
      )}
    </>
  );
};
