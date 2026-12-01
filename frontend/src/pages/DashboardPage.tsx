import React, { useState } from "react";
import { Button, Card, Col, Empty, Form, Input, Modal, Row, Select, Space, Table, Tag, Typography, App as AntApp } from "antd";
import { PlusOutlined, ArrowRightOutlined } from "@ant-design/icons";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { DashboardSummary } from "../api/types";
import { PageHeader, StatCard, StatusTag } from "../components/ui";
import { useApp } from "../state";

export const DashboardPage: React.FC = () => {
  const { project, projects, refreshProjects, selectProject } = useApp();
  const { message } = AntApp.useApp();
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [form] = Form.useForm();

  const summary = useQuery({
    queryKey: ["dashboard"],
    queryFn: () => api.get<DashboardSummary>("/dashboard/summary"),
  });

  const detail = useQuery({
    queryKey: ["project-detail", project?.id],
    queryFn: () => api.get<any>(`/projects/${project!.id}`),
    enabled: !!project,
  });

  const createProject = async () => {
    const values = await form.validateFields();
    const created = await api.post<{ id: string }>("/projects", values);
    message.success("项目已创建");
    setOpen(false);
    form.resetFields();
    await refreshProjects();
    selectProject(created.id);
    await qc.invalidateQueries();
  };

  return (
    <>
      <PageHeader
        title="项目仪表盘"
        description="企业数据接入与迁移的总体状态。所有统计来自真实迁移批次，不包含模拟数据。"
        extra={
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>
            新建迁移项目
          </Button>
        }
      />

      <Row gutter={12} style={{ marginBottom: 12 }}>
        <Col span={4}>
          <StatCard label="项目总数" value={summary.data?.projects ?? "-"} />
        </Col>
        <Col span={5}>
          <StatCard label="迁移批次" value={summary.data?.batches_total ?? "-"} />
        </Col>
        <Col span={5}>
          <StatCard label="成功迁移记录" value={(summary.data?.records_migrated ?? 0).toLocaleString()} />
        </Col>
        <Col span={5}>
          <StatCard
            label="异常隔离记录"
            value={(summary.data?.quarantined_records ?? 0).toLocaleString()}
            tone="#cf1322"
            hint="未通过 ERROR 规则，不会进入目标区"
          />
        </Col>
        <Col span={5}>
          <StatCard
            label="批次成功率"
            value={summary.data?.success_rate != null ? `${(summary.data.success_rate * 100).toFixed(1)}%` : "-"}
            hint="成功行 / 尝试行"
          />
        </Col>
      </Row>

      <Row gutter={12}>
        <Col span={15}>
          <Card
            size="small"
            title="最近迁移任务"
            extra={<Link to="/migration">全部批次 <ArrowRightOutlined /></Link>}
            styles={{ body: { padding: 0 } }}
          >
            <Table
              size="small"
              rowKey="id"
              pagination={false}
              dataSource={summary.data?.recent_batches ?? []}
              locale={{ emptyText: <Empty description="尚无迁移批次" /> }}
              columns={[
                { title: "批次", dataIndex: "batch_no", width: 70, render: (v) => `#${v}` },
                { title: "项目", dataIndex: "project_name" },
                { title: "状态", dataIndex: "status", width: 130, render: (v) => <StatusTag status={v} /> },
                { title: "成功", dataIndex: "succeeded", width: 70 },
                { title: "失败", dataIndex: "failed", width: 70 },
                { title: "隔离", dataIndex: "quarantined", width: 70 },
                {
                  title: "完成时间",
                  dataIndex: "finished_at",
                  width: 160,
                  render: (v) => (v ? new Date(v).toLocaleString() : "-"),
                },
              ]}
            />
          </Card>

          <Card size="small" title="当前项目" style={{ marginTop: 12 }}>
            {project ? (
              <Row gutter={16}>
                <Col span={12}>
                  <Typography.Paragraph style={{ marginBottom: 6 }}>
                    <strong>{project.name}</strong>
                    <Tag style={{ marginLeft: 8 }}>{project.industry}</Tag>
                  </Typography.Paragraph>
                  <Typography.Text type="secondary">{project.description || "无描述"}</Typography.Text>
                  <div style={{ marginTop: 10, fontSize: 12 }}>
                    <Space split="·" wrap>
                      <span>源系统：{project.source_system || "-"}</span>
                      <span>目标系统：{project.target_system || "-"}</span>
                      <span>文件 {project.files ?? 0}</span>
                      <span>目标 Schema {detail.data?.target_schemas?.length ?? 0}</span>
                    </Space>
                  </div>
                </Col>
                <Col span={12}>
                  <div className="section-title">下一步</div>
                  <Space direction="vertical" size={6}>
                    <Link to="/import">① 上传历史数据并生成画像</Link>
                    <Link to="/mapping">② 复核 AI 字段映射建议</Link>
                    <Link to="/cleaning">③ 审批清洗规则</Link>
                    <Link to="/quality">④ 执行质量校验与异常隔离</Link>
                    <Link to="/migration">⑤ 执行迁移、回滚与核对</Link>
                  </Space>
                </Col>
              </Row>
            ) : (
              <Empty description="尚未选择项目" />
            )}
          </Card>
        </Col>

        <Col span={9}>
          <Card size="small" title="迁移状态分布">
            {summary.data?.status_distribution && Object.keys(summary.data.status_distribution).length ? (
              <Space direction="vertical" style={{ width: "100%" }}>
                {Object.entries(summary.data.status_distribution).map(([status, count]) => (
                  <div key={status} style={{ display: "flex", justifyContent: "space-between" }}>
                    <StatusTag status={status} />
                    <strong>{count}</strong>
                  </div>
                ))}
              </Space>
            ) : (
              <Empty description="暂无数据" />
            )}
          </Card>

          <Card size="small" title="AI 能力状态" style={{ marginTop: 12 }}>
            <Space direction="vertical" size={8} style={{ fontSize: 12 }}>
              <div>
                Provider：<Tag>{summary.data?.ai.provider ?? "-"}</Tag>
                <Tag color={summary.data?.ai.enabled ? "green" : "default"}>
                  {summary.data?.ai.enabled ? "LLM 已启用" : "本地基线（未配置 Key）"}
                </Tag>
              </div>
              <Typography.Text type="secondary">
                LLM 仅输出结构化建议；映射、规则、迁移全部由确定性程序执行。未配置 API Key 时自动降级为本地基线，流程不中断。
              </Typography.Text>
              <Link to="/reports">查看 AI 评测与迁移报告 →</Link>
            </Space>
          </Card>

          <Card size="small" title="已有项目" style={{ marginTop: 12 }} styles={{ body: { padding: 8 } }}>
            <Space direction="vertical" style={{ width: "100%" }}>
              {projects.map((p) => (
                <div
                  key={p.id}
                  onClick={() => selectProject(p.id)}
                  style={{
                    padding: "8px 10px",
                    borderRadius: 6,
                    cursor: "pointer",
                    background: p.id === project?.id ? "#eef4fa" : "transparent",
                    border: "1px solid " + (p.id === project?.id ? "#cfe0ee" : "transparent"),
                  }}
                >
                  <div style={{ fontWeight: 500 }}>{p.name}</div>
                  <div style={{ fontSize: 11, color: "#667085" }}>
                    {p.industry} · 文件 {p.files ?? 0} · 批次 {p.batches ?? 0} · 已迁移 {p.migrated ?? 0}
                  </div>
                </div>
              ))}
              {!projects.length && <Empty description="暂无项目" />}
            </Space>
          </Card>
        </Col>
      </Row>

      <Modal title="新建迁移项目" open={open} onOk={createProject} onCancel={() => setOpen(false)} okText="创建">
        <Form form={form} layout="vertical" initialValues={{ industry: "crm" }}>
          <Form.Item name="name" label="项目名称" rules={[{ required: true, message: "请输入项目名称" }]}>
            <Input placeholder="例如：CRM 客户历史数据迁移" />
          </Form.Item>
          <Form.Item name="industry" label="行业模板">
            <Select
              options={[
                { value: "crm", label: "CRM / 客户主数据（演示）" },
                { value: "manufacturing", label: "制造业（物料/BOM）" },
                { value: "ecommerce", label: "电商（商品/订单）" },
                { value: "marketing", label: "红人营销（红人/活动/效果）" },
              ]}
            />
          </Form.Item>
          <Form.Item name="source_system" label="源系统">
            <Input placeholder="LegacyCRM 4.2" />
          </Form.Item>
          <Form.Item name="target_system" label="目标系统">
            <Input placeholder="CloudCRM 2026" />
          </Form.Item>
          <Form.Item name="description" label="描述">
            <Input.TextArea rows={2} />
          </Form.Item>
          <Form.Item name="business_context" label="业务背景（用于 AI 语义理解）">
            <Input.TextArea rows={3} placeholder="例如：客户等级需要从等级表补齐，联系人必须挂到有效客户上。" />
          </Form.Item>
        </Form>
      </Modal>
    </>
  );
};
