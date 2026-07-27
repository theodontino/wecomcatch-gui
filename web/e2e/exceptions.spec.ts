import { expect, test } from "./fixtures";

// 异常中心是 v0.3.0 全新功能；这里覆盖：
//   - 默认进 needs_human，列表渲染
//   - 切到 trash 分类，UI 切换成"撤销归档"
//   - 单项 defer / trash：调对的 path + payload

const makeItem = (overrides: Record<string, unknown> = {}) => ({
  id: overrides.id ?? "seg-1",
  category: overrides.category ?? "needs_human",
  title: "家长反馈 - 张三",
  conversationId: "conv-1",
  students: [{ id: "stu-1", name: "张三" }],
  unmatchedStudentNames: [],
  messageCount: 3,
  errorCode: "evidence_mismatch",
  recommendedAction: "请人工确认",
  reasonCodes: ["feedback_category_parent_concern"],
  stage: "人工处理例外",
  deferredAt: null,
  trashedAt: null,
  updatedAt: "2026-07-27T08:00:00Z",
});

const makePayload = (items: unknown[], total = items.length) => ({
  labels: {
    needs_human: "需要人工确认",
    retryable: "可重试",
    trash: "已归档",
    system_blocking: "阻塞系统",
  },
  counts: { needs_human: 1, retryable: 0, trash: 0, system_blocking: 0 },
  total,
  items,
});

test.describe("异常中心", () => {
  test("默认显示 needs_human；分类切换触发正确 GET，UI 切换 action 按钮", async ({ page }) => {
    const calls: string[] = [];

    await page.route("**/api/v1/exceptions**", async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      const url = new URL(route.request().url());
      const category = url.searchParams.get("category") || "needs_human";
      const scope = url.searchParams.get("scope") || "active";
      calls.push(`${category}:${scope}`);
      const item = makeItem({ category });
      await route.fulfill({ json: makePayload([item]) });
    });

    await page.goto("/#exceptions");
    await expect(page.getByRole("heading", { name: "异常中心", level: 1 })).toBeVisible();
    await expect(page.getByText("家长反馈 - 张三")).toBeVisible();
    expect(calls[0]).toBe("needs_human:active");

    // 切到 trash 分类：API 重发、顶部批量区切到"撤销归档"按钮、batch 区不出现"归档到垃圾桶"
    await page.locator(".exception-category.trash").click();
    await expect.poll(() => calls).toContain("trash:active");
    await expect(page.locator(".exception-actions").getByRole("button", { name: "撤销归档" })).toBeVisible();
    await expect(page.locator(".exception-actions").getByRole("button", { name: "归档到垃圾桶" })).toHaveCount(0);
    // 顶部也不再有"暂缓所选"——trash 分类的 action 集合变了
    await expect(page.locator(".exception-actions").getByRole("button", { name: "暂缓所选" })).toHaveCount(0);
  });

  test("单项 defer / trash 调对的 path + payload，UI 显示状态变化", async ({ page }) => {
    const requests: Array<{ method: string; path: string; body?: string }> = [];
    const state = { ...makeItem() };

    // GET 拉列表：返回当前服务端 state
    await page.route("**/api/v1/exceptions**", async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      await route.fulfill({ json: makePayload([{ ...state }]) });
    });
    // POST 单项：写入服务端 state，调用方会再拉一次 GET 刷新
    await page.route(/\/api\/v1\/exceptions\/[^/]+\/(defer|trash|restore|resume)$/, async (route) => {
      const action = new URL(route.request().url()).pathname.split("/").pop() || "";
      const body = route.request().postData();
      requests.push({ method: "POST", path: new URL(route.request().url()).pathname, body: body ?? undefined });
      if (action === "defer") state.deferredAt = "2026-07-27T08:30:00Z";
      if (action === "trash") state.trashedAt = "2026-07-27T08:30:00Z";
      if (action === "restore") {
        state.deferredAt = null;
        state.trashedAt = null;
      }
      await route.fulfill({ json: { ok: true, action } });
    });

    await page.goto("/#exceptions");
    await expect(page.getByText("家长反馈 - 张三")).toBeVisible();

    // 单项 defer → POST /exceptions/seg-1/defer，body 为空对象
    await page.getByRole("button", { name: "暂缓", exact: true }).first().click();
    await expect.poll(() => requests.length).toBe(1);
    expect(requests[0]).toEqual({
      method: "POST",
      path: "/api/v1/exceptions/seg-1/defer",
      body: "{}",
    });
    // pill 出现说明 refresh 已完成、busy 已清空；之后 trash 按钮才会重新启用
    await expect(page.locator(".pill.amber", { hasText: /已暂缓/ })).toBeVisible();
    // 单项 trash → POST /exceptions/seg-1/trash（限定到 article 内，避开顶部批量按钮）
    const itemTrash = page.locator(".exception-item").getByRole("button", { name: "归档到垃圾桶" });
    await expect(itemTrash).toBeEnabled();
    await itemTrash.click();
    await expect.poll(() => requests.length).toBe(2);
    expect(requests[1]).toEqual({
      method: "POST",
      path: "/api/v1/exceptions/seg-1/trash",
      body: "{}",
    });
  });
});
