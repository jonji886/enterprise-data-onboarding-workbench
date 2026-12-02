import React from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { Spin } from "antd";
import { AppLayout } from "./components/AppLayout";
import { useApp } from "./state";
import { LoginPage } from "./pages/LoginPage";
import { DashboardPage } from "./pages/DashboardPage";
import { ImportPage } from "./pages/ImportPage";
import { MappingPage } from "./pages/MappingPage";
import { CleaningPage } from "./pages/CleaningPage";
import { QualityPage } from "./pages/QualityPage";
import { MigrationPage } from "./pages/MigrationPage";
import { LineagePage } from "./pages/LineagePage";
import { ReportsPage } from "./pages/ReportsPage";
import { ReconciliationPage } from "./pages/ReconciliationPage";

const Guard: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { user, loadingUser } = useApp();
  if (loadingUser) {
    return (
      <div style={{ display: "grid", placeItems: "center", height: "100vh" }}>
        <Spin size="large" />
      </div>
    );
  }
  if (!user) return <Navigate to="/login" replace />;
  return <>{children}</>;
};

export const App: React.FC = () => (
  <Routes>
    <Route path="/login" element={<LoginPage />} />
    <Route
      path="/"
      element={
        <Guard>
          <AppLayout />
        </Guard>
      }
    >
      <Route index element={<DashboardPage />} />
      <Route path="import" element={<ImportPage />} />
      <Route path="mapping" element={<MappingPage />} />
      <Route path="cleaning" element={<CleaningPage />} />
      <Route path="quality" element={<QualityPage />} />
      <Route path="migration" element={<MigrationPage />} />
      <Route path="lineage" element={<LineagePage />} />
      <Route path="reconciliation" element={<ReconciliationPage />} />
      <Route path="reports" element={<ReportsPage />} />
    </Route>
    <Route path="*" element={<Navigate to="/" replace />} />
  </Routes>
);
