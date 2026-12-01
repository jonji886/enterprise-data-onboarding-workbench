import React from "react";
import { Button, Card, Form, Input, Typography, App as AntApp } from "antd";
import { LockOutlined, UserOutlined } from "@ant-design/icons";
import { useNavigate } from "react-router-dom";
import { useApp } from "../state";

export const LoginPage: React.FC = () => {
  const { login } = useApp();
  const { message } = AntApp.useApp();
  const navigate = useNavigate();
  const [loading, setLoading] = React.useState(false);

  const onFinish = async (values: { email: string; password: string }) => {
    setLoading(true);
    try {
      await login(values.email, values.password);
      message.success("登录成功");
      navigate("/");
    } catch (err) {
      message.error((err as Error).message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="login-page">
      <div className="login-panel">
        <div className="login-brand">
          <div className="brand-mark large">DF</div>
          <Typography.Title level={3} style={{ marginBottom: 4 }}>
            Enterprise Data Onboarding Workbench
          </Typography.Title>
          <Typography.Text type="secondary">
            AI 建议 · 确定性执行 · 全链路可追溯
          </Typography.Text>
        </div>
        <Card>
          <Form
            layout="vertical"
            onFinish={onFinish}
            initialValues={{ email: "admin@demo.local", password: "Demo1234!" }}
          >
            <Form.Item name="email" label="邮箱" rules={[{ required: true }]}>
              <Input prefix={<UserOutlined />} placeholder="admin@demo.local" />
            </Form.Item>
            <Form.Item name="password" label="密码" rules={[{ required: true }]}>
              <Input.Password prefix={<LockOutlined />} placeholder="Demo1234!" />
            </Form.Item>
            <Button type="primary" htmlType="submit" block loading={loading}>
              登录工作台
            </Button>
          </Form>
          <div className="login-hint">
            演示账号：admin@demo.local / Demo1234!（ADMIN，可回滚）
            <br />
            engineer@demo.local / Engineer1234! · viewer@demo.local / Viewer1234!
          </div>
        </Card>
      </div>
    </div>
  );
};
