import React, { createContext, useContext, useEffect, useMemo, useState } from "react";
import { api, getToken, setToken } from "./api/client";
import type { Project, User } from "./api/types";

interface AppState {
  user: User | null;
  loadingUser: boolean;
  projects: Project[];
  project: Project | null;
  selectProject: (id: string) => void;
  refreshProjects: () => Promise<void>;
  login: (email: string, password: string) => Promise<void>;
  logout: () => void;
  ai: { provider: string; enabled: boolean; mode: string; note: string } | null;
}

const Ctx = createContext<AppState | null>(null);

export const AppProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<User | null>(null);
  const [loadingUser, setLoadingUser] = useState(true);
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState<string | null>(localStorage.getItem("edow_project"));
  const [ai, setAi] = useState<AppState["ai"]>(null);

  const refreshProjects = async () => {
    const data = await api.get<{ items: Project[] }>("/projects");
    setProjects(data.items);
    if (!projectId && data.items.length) {
      setProjectId(data.items[0].id);
    }
    if (projectId && !data.items.find((p) => p.id === projectId) && data.items.length) {
      setProjectId(data.items[0].id);
    }
  };

  useEffect(() => {
    const boot = async () => {
      if (getToken()) {
        try {
          setUser(await api.get<User>("/auth/me"));
          await refreshProjects();
          setAi(await api.get("/ai/config"));
        } catch {
          setToken(null);
        }
      }
      setLoadingUser(false);
    };
    void boot();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (projectId) localStorage.setItem("edow_project", projectId);
  }, [projectId]);

  const login = async (email: string, password: string) => {
    const data = await api.post<{ access_token: string; user: User }>("/auth/login", { email, password });
    setToken(data.access_token);
    setUser(data.user);
    await refreshProjects();
    setAi(await api.get("/ai/config"));
  };

  const logout = () => {
    void api.post("/auth/logout").catch(() => undefined);
    setToken(null);
    setUser(null);
    setProjects([]);
    setProjectId(null);
    localStorage.removeItem("edow_project");
  };

  const value = useMemo<AppState>(
    () => ({
      user,
      loadingUser,
      projects,
      project: projects.find((p) => p.id === projectId) ?? null,
      selectProject: setProjectId,
      refreshProjects,
      login,
      logout,
      ai,
    }),
    [user, loadingUser, projects, projectId, ai],
  );

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
};

export function useApp(): AppState {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("useApp must be used inside AppProvider");
  return ctx;
}
