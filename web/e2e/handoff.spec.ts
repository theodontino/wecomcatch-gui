import { expect, test } from "./fixtures";

// 中转仓库是 v0.3.0 离线转交的主入口；它直接写本地 .json + .sha256，
// 不调用 ST、不调用模型，但路径与契约必须严格。
//
// 覆盖：
//   - readyItems / packages 都拉到了
//   - 「发布全部」调 /handoff/publish，body 是 { limit }
//   - 「单项发布」调 /handoff/publish/<id>，body 是 "{}"
//   - 后端回 duplicate 时 toast 文案对

const readyItem = (id: string, name: string) => ({
  id,
  sourceId: "test-source",
  conversationTitle: `${name}家长`,
  messageCount: 3,
  decision: "student_related",
  reasonCodes: ["student_specific_fact", "feedback_priority_high"],
  students: [{ id: `stu-${id}`, name, studentId: `B-${id}` }],
  updatedAt: "2026-07-27T08:00:00Z",
});

const publishedPackage = (id: string, name: string, status: string | null) => ({
  packageId: id,
  sourceId: "test-source",
  conversationTitle: `${name}家长`,
  messageCount: 3,
  producedAt: "2026-07-27T07:30:00Z",
  receipt: status ? { status, processedAt: "2026-07-27T07:31:00Z" } : null,
});

const overview = (readyCount: number, publishedCount: number) => ({
  root: "/tmp/wcc-exchange",
  readyCount,
  publishedCount,
  readyItems: Array.from({ length: readyCount }, (_, index) => readyItem(`seg-${index + 1}`, ["张三", "李四", "王五", "赵六"][index] || `家长${index + 1}`)),
  packages: Array.from({ length: publishedCount }, (_, index) => publishedPackage(`pkg-${index + 1}`, "已归档", index === 0 ? "accepted" : null)),
});

test.describe("中转仓库", () => {
  test("「发布全部」调对的 path + payload，UI 反映 published/duplicates 计数", async ({ page, apiCalls }) => {
    const calls: string[] = [];

    await page.route("**/api/v1/handoff", async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      calls.push("get");
      await route.fulfill({ json: overview(2, 1) });
    });
    await page.route("**/api/v1/handoff/publish", async (route) => {
      if (route.request().method() !== "POST") return route.fallback();
      await route.fulfill({
        json: { published: 1, duplicates: 1, failed: 0, items: [], errors: [] },
      });
    });

    await page.goto("/#handoff");
    await expect(page.getByRole("heading", { name: "Student Track 中转仓库", level: 1 })).toBeVisible();
    await expect(page.getByText("张三家长")).toBeVisible();
    await expect(page.getByText("李四家长")).toBeVisible();
    await expect(page.getByText("已发布证据包")).toBeVisible();
    expect(calls).toContain("get");

    // 顶部 publish 按钮文案带计数；点击调 /handoff/publish，body 含 limit
    const publishAll = page.getByRole("button", { name: /发布全部待转交/ });
    await expect(publishAll).toBeEnabled();
    await publishAll.click();
    await expect.poll(() => apiCalls.find((c) => c.path === "/api/v1/handoff/publish" && c.method === "POST")).toBeTruthy();
    const publishCall = apiCalls.find((c) => c.path === "/api/v1/handoff/publish" && c.method === "POST");
    expect(publishCall?.body).toBe(JSON.stringify({ limit: 200 }));
    // toast 文案："已发布 1 项，跳过重复 1 项"
    await expect(page.locator(".toast")).toContainText(/已发布 1 项/);
    await expect(page.locator(".toast")).toContainText(/跳过重复 1 项/);
  });

  test("readyItems 为空时「发布全部」禁用；空仓库不渲染「待发布候选」表", async ({ page }) => {
    await page.route("**/api/v1/handoff", async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      await route.fulfill({ json: overview(0, 0) });
    });

    await page.goto("/#handoff");
    await expect(page.getByText("中转仓库为空")).toBeVisible();
    await expect(page.getByRole("button", { name: /发布全部待转交/ })).toBeDisabled();
  });

  test("「单项发布」调 /handoff/publish/<id>；duplicate 时显示对应 toast", async ({ page, apiCalls }) => {
    const calls: string[] = [];
    let nextResponse: { status: string } = { status: "published" };

    await page.route("**/api/v1/handoff", async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      calls.push("get");
      await route.fulfill({ json: overview(2, 0) });
    });
    await page.route(/\/api\/v1\/handoff\/publish\/[^/]+$/, async (route) => {
      await route.fulfill({ json: { ...nextResponse, packageId: "seg-1" } });
    });

    await page.goto("/#handoff");
    await expect(page.getByText("张三家长")).toBeVisible();

    // 单项发布：调 /handoff/publish/seg-1，body 为空对象
    const row = page.locator("tr", { hasText: "张三家长" });
    await row.getByRole("button", { name: "发布" }).click();
    await expect.poll(() => apiCalls.filter((c) => c.method === "POST" && /^\/api\/v1\/handoff\/publish\/seg-1$/.test(c.path)).length).toBe(1);
    const singleCall = apiCalls.find((c) => c.method === "POST" && c.path === "/api/v1/handoff/publish/seg-1");
    expect(singleCall?.body).toBe("{}");
    await expect(page.locator(".toast")).toContainText(/发布成功/);

    // duplicate 路径：后端回 duplicate 时 toast 走"已发布（重复跳过）"
    nextResponse = { status: "duplicate" };
    // 重新进入触发 GET 刷新列表
    await page.route("**/api/v1/handoff", async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      await route.fulfill({ json: overview(1, 0) });
    });
    // 同一个 path 的 POST 路由会保留上一次注册（Playwright：后注册的先生效）
    await page.locator("tr", { hasText: "张三家长" }).getByRole("button", { name: "发布" }).click();
    await expect(page.locator(".toast")).toContainText(/已发布（重复跳过）/);
  });

  test("修订只有在新鲜 ST 能力确认后才能显式发布", async ({ page, apiCalls }) => {
    let capabilityReady = false;
    const revisionOverview = () => ({
      ...overview(0, 1),
      revisionCapabilityReady: capabilityReady,
      revisionCandidates: [{
        packageId: "pkg-1.r2",
        rootPackageId: "pkg-1",
        parentPackageId: "pkg-1",
        revisionNumber: 2,
        evidenceFingerprint: "a".repeat(64),
        updatedAt: "2026-07-29T08:00:00Z",
        diffSummary: {
          previousMessageCount: 2,
          currentMessageCount: 3,
          classificationChanged: false,
          timeRangeChanged: true,
        },
      }],
    });
    await page.route("**/api/v1/handoff", async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      await route.fulfill({ json: revisionOverview() });
    });
    await page.route("**/api/v1/handoff/revisions/pkg-1.r2/publish", async (route) => {
      await route.fulfill({ json: { status: "published", packageId: "pkg-1.r2" } });
    });

    await page.goto("/#handoff");
    await expect(page.getByRole("heading", { name: "待确认修订" })).toBeVisible();
    await expect(page.getByText("消息 2 → 3；时间范围有变化")).toBeVisible();
    await expect(page.getByRole("button", { name: "确认并发布" })).toBeDisabled();

    capabilityReady = true;
    await page.reload();
    const publish = page.getByRole("button", { name: "确认并发布" });
    await expect(publish).toBeEnabled();
    await publish.click();
    await expect.poll(() => apiCalls.find((call) =>
      call.method === "POST"
      && call.path === "/api/v1/handoff/revisions/pkg-1.r2/publish",
    )).toBeTruthy();
    expect(apiCalls.find((call) =>
      call.method === "POST"
      && call.path === "/api/v1/handoff/revisions/pkg-1.r2/publish",
    )?.body).toBe(JSON.stringify({ evidenceFingerprint: "a".repeat(64) }));
    await expect(page.locator(".toast")).toContainText("修订 pkg-1.r2 已发布");
  });
});
