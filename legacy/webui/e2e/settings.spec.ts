import { expect, test } from "./fixtures";

// Settings 隐私删除是 v0.3.0 唯一会"清掉附加工具数据"的破坏性操作。
// 必须确认：
//   1. 不输入 DELETE 时按钮禁用
//   2. 输入 DELETE 后按钮启用、点击调 DELETE /api/v1/privacy/data
//      body 是 { confirmation: "DELETE" }
//   3. 归档数据库路径在 UI 中显示（path-box），且与 GET 响应一致
//
// 关键路径：input 初始值与 placeholder 都是 "DELETE"，区分大小写。

const settingsWithPath = (archivePath: string) => ({
  model: { cloudModelEnabled: false, baseUrl: "", model: "", reasoningEffort: "none" },
  keychainConfigured: false,
  authenticationRequired: false,
  modelProfiles: [],
  modelAssignments: {},
  privacy: { retentionDays: 30, noticeRead: false },
  // 前端 Settings 读 camelCase；用 snake_case 会让 `.allowConversationIds.join()` 崩
  conversationPolicy: {
    enabled: false,
    mode: "all_except_denylist",
    allowConversationIds: [],
    denyConversationIds: [],
    includeTitlePatterns: [],
    excludeTitlePatterns: [],
    excludeSubtitlePatterns: [],
  },
  studentTrack: { enabled: false, baseUrl: "", tokenConfigured: false },
  rosterPolicy: { enabled: false, refreshIntervalHours: 24, bindingMode: "suggest" },
  operations: {
    draftInsertionEnabled: false,
    draftAuthorizationVersion: null,
    draftAuthorizedAt: null,
    messageSendingEnabled: false,
  },
  paths: { archiveDatabase: archivePath },
});

test.describe("Settings 隐私", () => {
  test("服务重启导致 CSRF 令牌失配时，保存会刷新令牌并仅重试一次", async ({ page }) => {
    let csrfRequests = 0;
    let saveRequests = 0;
    await page.route("**/api/v1/security/csrf", async (route) => {
      csrfRequests += 1;
      const token = csrfRequests === 1 ? "stale-csrf" : "fresh-csrf";
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({ token }),
        headers: { "set-cookie": `wcc_csrf=${token}; Path=/` },
      });
    });
    await page.route("**/api/v1/settings", async (route) => {
      if (route.request().method() === "GET") {
        await route.fulfill({ json: settingsWithPath("/tmp/archive.sqlite3") });
        return;
      }
      if (route.request().method() === "POST") {
        saveRequests += 1;
        if (saveRequests === 1) {
          expect(route.request().headers()["x-csrf-token"]).toBe("stale-csrf");
          await route.fulfill({ status: 403, json: { detail: "CSRF token rejected" } });
          return;
        }
        expect(route.request().headers()["x-csrf-token"]).toBe("fresh-csrf");
        await route.fulfill({ json: {} });
        return;
      }
      await route.fallback();
    });

    await page.goto("/#settings");
    await page.getByRole("button", { name: "保存设置" }).click();

    await expect(page.locator(".toast")).toContainText("设置已保存在 WCC 本机数据库");
    expect(csrfRequests).toBe(2);
    expect(saveRequests).toBe(2);
  });

  test("删除二次确认：未输入 DELETE 时按钮禁用；输入后启用并调对的 path + body", async ({ page, apiCalls }) => {
    await page.route("**/api/v1/settings", async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      await route.fulfill({ json: settingsWithPath("/tmp/archive.sqlite3") });
    });
    await page.route("**/api/v1/privacy/data", async (route) => {
      if (route.request().method() !== "DELETE") return route.fallback();
      await route.fulfill({
        json: {
          deleted: { candidates: 0, summaries: 2, reports: 1 },
          archivePreserved: true,
          studentTrackPreserved: true,
        },
      });
    });

    await page.goto("/#settings");
    await expect(page.getByRole("heading", { name: "设置与隐私", level: 1 })).toBeVisible();

    const input = page.getByPlaceholder("DELETE");
    const button = page.getByRole("button", { name: "删除附加数据" });

    // 初始禁用
    await expect(button).toBeDisabled();
    // 输入错的字符串（区分大小写）依旧禁用
    await input.fill("delete");
    await expect(button).toBeDisabled();
    // 输入正确才启用
    await input.fill("DELETE");
    await expect(button).toBeEnabled();
    await button.click();

    const deleteCall = apiCalls.find((c) => c.method === "DELETE" && c.path === "/api/v1/privacy/data");
    expect(deleteCall).toBeTruthy();
    expect(deleteCall?.body).toBe(JSON.stringify({ confirmation: "DELETE" }));
    // 成功后输入框清空，toast 显示已删除项数
    await expect(input).toHaveValue("");
    await expect(page.locator(".toast")).toContainText("已删除");
    await expect(page.locator(".toast")).toContainText("候选");
    await expect(page.locator(".toast")).toContainText("摘要");
    await expect(page.locator(".toast")).toContainText("报表");
  });

  test("归档数据库路径与 settings 响应一致；不在 settings POST 中被改", async ({ page, apiCalls }) => {
    await page.route("**/api/v1/settings", async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      await route.fulfill({ json: settingsWithPath("[EXAMPLE]/wcc-archive.sqlite3") });
    });

    await page.goto("/#settings");
    await expect(page.getByRole("heading", { name: "设置与隐私", level: 1 })).toBeVisible();
    const pathBox = page.locator(".path-box");
    await expect(pathBox).toContainText("归档数据库");
    await expect(pathBox.locator("code")).toHaveText("[EXAMPLE]/wcc-archive.sqlite3");

    // 触发一次 settings POST（保存），确认 paths 没有被写入请求体
    await page.getByRole("button", { name: "保存设置" }).click();
    const saveCall = apiCalls.find((c) => c.method === "POST" && c.path === "/api/v1/settings");
    if (saveCall?.body) {
      const payload = JSON.parse(saveCall.body);
      expect(payload).not.toHaveProperty("paths");
      expect(payload).not.toHaveProperty("archiveDatabase");
    }
  });

  test("草稿能力只在首次启用时确认，授权不包含发送", async ({ page }) => {
    await page.route("**/api/v1/settings", async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      await route.fulfill({ json: settingsWithPath("/tmp/archive.sqlite3") });
    });
    await page.route("**/api/v1/settings/operations", async (route) => {
      expect(route.request().method()).toBe("POST");
      expect(JSON.parse(route.request().postData() || "{}")).toEqual({
        enabled: true,
        acknowledgeNoSendBoundary: true,
      });
      await route.fulfill({
        json: {
          draftInsertionEnabled: true,
          draftAuthorizationVersion: "draft-fill-v1",
          draftAuthorizedAt: "2026-07-31T00:00:00Z",
          messageSendingEnabled: false,
        },
      });
    });

    await page.goto("/#settings");
    await page.getByText("我确认启用 draft-fill-v1").click();
    await page.getByRole("button", { name: "确认并启用草稿操作" }).click();

    await expect(page.locator(".toast")).toContainText("不再逐次确认");
    await expect(page.getByRole("button", { name: "停用草稿操作" })).toBeVisible();
    await expect(page.getByText("我确认启用 draft-fill-v1")).toHaveCount(0);
  });
});
