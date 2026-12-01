import React, { useState } from "react";
import {
  Alert,
  Button,
  Card,
  Col,
  Descriptions,
  Empty,
  InputNumber,
  Modal,
  Row,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  Upload, App as AntApp } from "antd";
import { InboxOutlined, ReloadOutlined } from "@ant-design/icons";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type { Profile, SourceFile, SourceSchema } from "../api/types";
import { JsonBlock, NoProject, PageHeader, SectionTitle, StatCard, StatusTag } from "../components/ui";
import { useApp } from "../state";

const sizeText = (n: number) => (n > 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)} MB` : `${(n / 1024).toFixed(1)} KB`);

export const ImportPage: React.FC = () => {
  const { project } = useApp();
  const { message } = AntApp.useApp();
  const qc = useQueryClient();
  const [selectedFile, setSelectedFile] = useState<SourceFile | null>(null);
  const [sheet, setSheet] = useState<string | undefined>();
  const [headerRow, setHeaderRow] = useState(1);
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<{ headers: string[]; rows: { row_number: number; values: string[] }[] } | null>(null);
  const [previewOpen, setPreviewOpen] = useState(false);

  const files = useQuery({
    queryKey: ["files", project?.id],
    queryFn: () => api.get<{ items: SourceFile[] }>(`/projects/${project!.id}/files`),
    enabled: !!project,
  });

  const schemas = useQuery({
    queryKey: ["source-schemas", project?.id],
    queryFn: () => api.get<{ items: SourceSchema[] }>(`/projects/${project!.id}/source-schemas`),
    enabled: !!project,
  });

  const [activeSchema, setActiveSchema] = useState<string | null>(null);
  const profile = useQuery({
    queryKey: ["profile", activeSchema],
    queryFn: () => api.get<Profile>(`/source-schemas/${activeSchema}/profile`),
    enabled: !!activeSchema,
  });

  if (!project) return <NoProject />;

  const upload = async (file: File) => {
    setBusy(true);
    try {
      const result = await api.upload<SourceFile>(`/projects/${project.id}/files`, file);
      if (result.duplicate) {
        message.warning("检测到相同文件（SHA-256 一致），已返回历史版本，未重复存储");
      } else {
        message.success(`上传成功：${result.original_filename}（v${result.version}）`);
      }
      await qc.invalidateQueries({ queryKey: ["files"] });
      setSelectedFile(result);
      setSheet(result.sheet_names[0]);
    } catch (err) {
      message.error((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const ingest = async () => {
    if (!selectedFile) return;
    setBusy(true);
    try {
      const data = await api.post<{ items: SourceSchema[] }>(`/files/${selectedFile.id}/ingest`, {
        sheets: sheet ? [sheet] : undefined,
        header_row: headerRow,
      });
      message.success(`解析完成：${data.items[0]?.row_count ?? 0} 行`);
      await qc.invalidateQueries({ queryKey: ["source-schemas"] });
      setActiveSchema(data.items[0]?.id ?? null);
    } catch (err) {
      message.error((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const openPreview = async () => {
    if (!selectedFile) return;
    try {
      const data = await api.get<any>(
        `/files/${selectedFile.id}/preview?limit=20${sheet ? `&sheet=${encodeURIComponent(sheet)}` : ""}`,
      );
      setPreview(data);
      setPreviewOpen(true);
    } catch (err) {
      message.error((err as Error).message);
    }
  };

  return (
    <>
      <PageHeader
        title="数据导入"
        description="上传原始文件 → 识别 Sheet 与编码 → 解析入库 → 生成确定性数据画像。原始文件只读存档，不会被改写。"
        extra={
          <Button icon={<ReloadOutlined />} onClick={() => qc.invalidateQueries()}>
            刷新
          </Button>
        }
      />

      <Row gutter={12}>
        <Col span={9}>
          <Card size="small" title="1. 上传文件">
            <Upload.Dragger
              multiple={false}
              showUploadList={false}
              disabled={busy}
              beforeUpload={(file) => {
                void upload(file as File);
                return false;
              }}
              accept=".xlsx,.xlsm,.csv,.json"
            >
              <p className="ant-upload-drag-icon">
                <InboxOutlined />
              </p>
              <p className="ant-upload-text">点击或拖拽上传 xlsx / csv / json</p>
              <p className="ant-upload-hint" style={{ fontSize: 12 }}>
                单文件 ≤ 50MB；校验扩展名、MIME 与文件签名；同内容文件自动去重
              </p>
            </Upload.Dragger>

            <Table
              size="small"
              style={{ marginTop: 12 }}
              rowKey="id"
              pagination={false}
              dataSource={files.data?.items ?? []}
              locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="尚未上传文件" /> }}
              onRow={(record) => ({
                onClick: () => {
                  setSelectedFile(record);
                  setSheet(record.sheet_names[0]);
                },
              })}
              columns={[
                {
                  title: "文件",
                  dataIndex: "original_filename",
                  render: (v, r) => (
                    <div>
                      <div style={{ fontWeight: 500 }}>{v}</div>
                      <div style={{ fontSize: 11, color: "#667085" }}>
                        v{r.version} · {sizeText(r.size_bytes)} · {r.encoding}
                      </div>
                    </div>
                  ),
                },
                {
                  title: "Sheet",
                  dataIndex: "sheet_names",
                  width: 150,
                  render: (v: string[]) => (v.length ? v.map((s) => <Tag key={s}>{s}</Tag>) : <Tag>CSV</Tag>),
                },
              ]}
            />
          </Card>
        </Col>

        <Col span={7}>
          <Card size="small" title="2. 选择 Sheet 并解析">
            {selectedFile ? (
              <Space direction="vertical" style={{ width: "100%" }} size={12}>
                <Descriptions column={1} size="small" colon={false}>
                  <Descriptions.Item label="文件">{selectedFile.original_filename}</Descriptions.Item>
                  <Descriptions.Item label="版本">v{selectedFile.version}</Descriptions.Item>
                  <Descriptions.Item label="编码">
                    {selectedFile.encoding}（{Math.round((selectedFile.encoding_confidence || 0) * 100)}%）
                  </Descriptions.Item>
                  <Descriptions.Item label="SHA-256">
                    <span className="mono">{selectedFile.content_sha256.slice(0, 24)}…</span>
                  </Descriptions.Item>
                </Descriptions>
                {selectedFile.sheet_names.length > 0 && (
                  <div>
                    <div className="section-title">Sheet</div>
                    <Select
                      style={{ width: "100%" }}
                      value={sheet}
                      onChange={setSheet}
                      options={selectedFile.sheet_names.map((s) => ({ value: s, label: s }))}
                    />
                  </div>
                )}
                <div>
                  <div className="section-title">表头所在行</div>
                  <InputNumber min={1} max={20} value={headerRow} onChange={(v) => setHeaderRow(v ?? 1)} />
                </div>
                <Space>
                  <Button type="primary" onClick={ingest} loading={busy}>
                    解析并入库
                  </Button>
                  <Button onClick={openPreview}>原始预览</Button>
                </Space>
                <Alert
                  type="info"
                  showIcon
                  message="解析会把每一行写入行集（含原始行号与 record_id），后续映射、清洗、追溯都基于行集，不再读取原文件内容。"
                />
              </Space>
            ) : (
              <Empty description="请先选择左侧文件" />
            )}
          </Card>
        </Col>

        <Col span={8}>
          <Card size="small" title="3. 已解析数据集">
            <Table
              size="small"
              rowKey="id"
              pagination={false}
              dataSource={schemas.data?.items ?? []}
              locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="尚无已解析数据集" /> }}
              columns={[
                { title: "Sheet", dataIndex: "sheet_name", render: (v, r) => `${v || "CSV"} (v${r.version})` },
                { title: "行数", dataIndex: "row_count", width: 70 },
                { title: "列数", dataIndex: "column_count", width: 60 },
                {
                  title: "",
                  width: 80,
                  render: (_, r) => (
                    <Button size="small" type={activeSchema === r.id ? "primary" : "default"} onClick={() => setActiveSchema(r.id)}>
                      画像
                    </Button>
                  ),
                },
              ]}
            />
          </Card>
        </Col>
      </Row>

      {activeSchema && profile.data && (
        <Card size="small" style={{ marginTop: 12 }} title="数据画像（确定性统计）">
          <Row gutter={12} style={{ marginBottom: 12 }}>
            <Col span={6}>
              <StatCard label="总记录数" value={profile.data.total_rows} />
            </Col>
            <Col span={6}>
              <StatCard label="字段数" value={profile.data.column_count} />
            </Col>
            <Col span={6}>
              <StatCard
                label="存在空值的字段"
                value={profile.data.columns.filter((c) => c.null_count > 0).length}
              />
            </Col>
            <Col span={6}>
              <StatCard
                label="格式异常总数"
                value={profile.data.columns.reduce((sum, c) => sum + c.format_anomalies.count, 0)}
                tone="#cf1322"
              />
            </Col>
          </Row>
          <Table
            size="small"
            rowKey="name"
            pagination={false}
            dataSource={profile.data.columns}
            expandable={{
              expandedRowRender: (row) => (
                <Row gutter={16}>
                  <Col span={8}>
                    <SectionTitle>Top 值分布</SectionTitle>
                    <JsonBlock value={row.top_values} maxHeight={140} />
                  </Col>
                  <Col span={8}>
                    <SectionTitle>样例值（PII 已脱敏）</SectionTitle>
                    <JsonBlock value={row.samples} maxHeight={140} />
                  </Col>
                  <Col span={8}>
                    <SectionTitle>格式异常样例</SectionTitle>
                    <JsonBlock value={row.format_anomalies.samples} maxHeight={140} />
                  </Col>
                </Row>
              ),
            }}
            columns={[
              { title: "字段", dataIndex: "name", width: 160 },
              { title: "推断类型", dataIndex: "inferred_type", width: 100, render: (v) => <Tag>{v}</Tag> },
              {
                title: "空值",
                dataIndex: "null_ratio",
                width: 130,
                render: (v, r) => `${r.null_count}（${(v * 100).toFixed(1)}%）`,
              },
              { title: "唯一值", dataIndex: "unique_count", width: 80 },
              { title: "重复值", dataIndex: "duplicate_count", width: 80 },
              {
                title: "长度 min/p50/p95/max",
                dataIndex: "length",
                width: 170,
                render: (v: Profile["columns"][number]["length"]) => `${v.min}/${v.p50}/${v.p95}/${v.max}`,
              },
              {
                title: "格式异常",
                dataIndex: "format_anomalies",
                width: 100,
                render: (v: Profile["columns"][number]["format_anomalies"]) =>
                  v.count ? <Typography.Text type="danger">{v.count}</Typography.Text> : "0",
              },
              {
                title: "样例",
                dataIndex: "samples",
                render: (v: string[]) => <span className="mono">{v.slice(0, 2).join(" · ")}</span>,
              },
            ]}
          />
        </Card>
      )}

      <Modal open={previewOpen} onCancel={() => setPreviewOpen(false)} footer={null} width={900} title="原始文件预览（前 20 行）">
        {preview && (
          <Table
            size="small"
            rowKey="row_number"
            pagination={false}
            scroll={{ x: "max-content" }}
            dataSource={preview.rows}
            columns={[
              { title: "#", dataIndex: "row_number", width: 60, fixed: "left" },
              ...preview.headers.map((h, idx) => ({
                title: h,
                dataIndex: "values",
                render: (values: string[]) => values[idx],
              })),
            ]}
          />
        )}
      </Modal>
    </>
  );
};
