import React from "react";
import { Avatar, Dropdown, Layout, Menu, Select, Space, Tag, Typography } from "antd";
import {
  ApartmentOutlined,
  BarChartOutlined,
  DiffOutlined,
  CloudUploadOutlined,
  DashboardOutlined,
  DatabaseOutlined,
  ExperimentOutlined,
  FileSearchOutlined,
  NodeIndexOutlined,
  SafetyCertificateOutlined,
} from "@ant-design/icons";
import { Link, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useApp } from "../state";

const { Sider, Header, Content } = Layout;

const MENU = [
  { key: "/", icon: <DashboardOutlined />, label: "项目仪表盘" },
  { key: "/import", icon: <CloudUploadOutlined />, label: "数据导入" },
  { key: "/mapping", icon: <ApartmentOutlined />, label: "Schema 映射" },
  { key: "/cleaning", icon: <ExperimentOutlined />, label: "数据清洗" },
  { key: "/quality", icon: <SafetyCertificateOutlined />, label: "数据质量" },
  { key: "/migration", icon: <DatabaseOutlined />, label: "数据迁移" },
  { key: "/lineage", icon: <NodeIndexOutlined />, label: "数据追溯" },
  { key: "/reconciliation", icon: <DiffOutlined />, label: "数据核对" },
  { key: "/reports", icon: <BarChartOutlined />, label: "迁移报告" },
];

export const AppLayout: React.FC = () => {
  const { user, projects, project, selectProject, logout, ai } = useApp();
  const location = useLocation();
  const navigate = useNavigate();

  return (
    <Layout style={{ minHeight: "100vh" }}>
      <Sider width={216} theme="light" className="app-sider">
        <div className="brand" onClick={() => navigate("/")}>
          <div className="brand-mark">DF</div>
          <div>
            <div className="brand-title">Data Onboarding</div>
            <div className="brand-sub">企业数据接入工作台</div>
          </div>
        </div>
        <Menu
          mode="inline"
          selectedKeys={[MENU.find((m) => m.key !== "/" && location.pathname.startsWith(m.key))?.key ?? "/"]}
          items={MENU.map((m) => ({ key: m.key, icon: m.icon, label: <Link to={m.key}>{m.label}</Link> }))}
          style={{ borderInlineEnd: 0 }}
        />
        <div className="sider-footer">
          <div className="sider-footer-title">AI Provider</div>
          <Tag color={ai?.enabled ? "green" : "default"} bordered={false}>
            {ai ? `${ai.provider} / ${ai.mode}` : "-"}
          </Tag>
          <div className="sider-footer-note">建议必须人工审批；AI 不写库</div>
        </div>
      </Sider>
      <Layout>
        <Header className="app-header">
          <Space size={12}>
            <FileSearchOutlined style={{ color: "#1f4e79" }} />
            <Typography.Text strong>当前项目</Typography.Text>
            <Select
              style={{ width: 300 }}
              placeholder="选择迁移项目"
              value={project?.id}
              onChange={selectProject}
              options={projects.map((p) => ({ value: p.id, label: `${p.name}（${p.industry}）` }))}
              notFoundContent="尚无项目"
            />
          </Space>
          <Space size={16}>
            <Tag color="blue" bordered={false}>
              {user?.role}
            </Tag>
            <Dropdown
              menu={{
                items: [
                  { key: "me", label: user?.email, disabled: true },
                  { key: "logout", label: "退出登录", onClick: logout },
                ],
              }}
            >
              <Space style={{ cursor: "pointer" }}>
                <Avatar size={28} style={{ background: "#1f4e79" }}>
                  {user?.full_name?.[0] ?? "U"}
                </Avatar>
                <span style={{ fontSize: 13 }}>{user?.full_name}</span>
              </Space>
            </Dropdown>
          </Space>
        </Header>
        <Content className="app-content">
          <Outlet />
        </Content>
      </Layout>
    </Layout>
  );
};
