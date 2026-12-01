import { describe, expect, it, vi } from "vitest";
import { ApiError, api, getToken, setToken } from "../api/client";

function mockFetch(status: number, body: unknown) {
  const fn = vi.fn(
    async (_input: RequestInfo | URL, _init?: RequestInit) =>
      new Response(body === undefined ? null : JSON.stringify(body), { status }),
  );
  vi.stubGlobal("fetch", fn);
  return fn;
}

describe("api client", () => {
  it("带上 Bearer Token 请求接口", async () => {
    setToken("abc123");
    const fetchMock = mockFetch(200, { ok: true });
    const data = await api.get<{ ok: boolean }>("/projects");
    expect(data).toEqual({ ok: true });
    const init = fetchMock.mock.calls[0]![1]!;
    const headers = new Headers(init.headers);
    expect(headers.get("Authorization")).toBe("Bearer abc123");
    expect(getToken()).toBe("abc123");
  });

  it("未登录时不发送 Authorization 头", async () => {
    const fetchMock = mockFetch(200, { items: [] });
    await api.get("/projects");
    const init = fetchMock.mock.calls[0]![1]!;
    expect(new Headers(init.headers).get("Authorization")).toBeNull();
  });

  it("POST 自动序列化 JSON 并设置 Content-Type", async () => {
    const fetchMock = mockFetch(201, { id: "1" });
    await api.post("/projects", { name: "客户迁移" });
    const init = fetchMock.mock.calls[0]![1]!;
    expect(init.method).toBe("POST");
    expect(init.body).toBe(JSON.stringify({ name: "客户迁移" }));
    expect(new Headers(init.headers).get("Content-Type")).toBe("application/json");
  });

  it("上传文件使用 multipart，不覆盖 Content-Type", async () => {
    const fetchMock = mockFetch(201, { id: "f1" });
    const file = new File(["a,b\n1,2"], "customer.csv", { type: "text/csv" });
    await api.upload("/projects/1/files", file);
    const init = fetchMock.mock.calls[0]![1]!;
    expect(init.body).toBeInstanceOf(FormData);
    expect(new Headers(init.headers).get("Content-Type")).toBeNull();
    expect((init.body as FormData).get("file")).toBeInstanceOf(File);
  });

  it("后端错误被转换成带 code 的 ApiError", async () => {
    mockFetch(409, { error: { code: "ROLLBACK_CONFLICT", message: "33 行已被修改", details: { conflict_count: 33 } } });
    await expect(api.post("/migrations/1/rollback", { confirm: true })).rejects.toMatchObject({
      name: "Error",
      status: 409,
      code: "ROLLBACK_CONFLICT",
      message: "33 行已被修改",
      details: { conflict_count: 33 },
    });
    await expect(api.get("/x")).rejects.toBeInstanceOf(ApiError);
  });

  it("401 时清除本地 Token 并跳转登录页", async () => {
    setToken("expired");
    mockFetch(401, { error: { code: "UNAUTHORIZED", message: "令牌过期" } });
    await expect(api.get("/projects")).rejects.toThrow("令牌过期");
    expect(getToken()).toBeNull();
  });

  it("空响应体不会让 JSON.parse 失败", async () => {
    mockFetch(200, undefined);
    await expect(api.del("/projects/1")).resolves.toEqual({});
  });
});
