import { expect, test } from "./fixtures";

test("同名会话要求教师手动选中后才使用当前会话填入草稿", async ({ page }) => {
  await page.route("**/api/v1/settings", async (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    await route.fulfill({
      json: {
        operations: {
          draftInsertionEnabled: true,
          draftAuthorizationVersion: "draft-fill-v1",
          draftAuthorizedAt: "2026-08-04T00:00:00Z",
          messageSendingEnabled: false,
        },
      },
    });
  });
  await page.route("**/api/v1/conversations?limit=250", async (route) => {
    await route.fulfill({
      json: [{ id: "conversation-1", title: "虚构同名家长", message_count: 1 }],
    });
  });
  await page.route(
    "**/api/v1/conversations/conversation-1/messages?limit=300",
    async (route) => {
      await route.fulfill({
        json: [{ id: "message-1", direction: "incoming", content: "合成消息" }],
      });
    },
  );

  const draftBodies: Array<Record<string, unknown>> = [];
  await page.route(
    "**/api/v1/conversations/conversation-1/draft",
    async (route) => {
      const body = JSON.parse(route.request().postData() || "{}");
      draftBodies.push(body);
      if (!body.useCurrentSelection) {
        await route.fulfill({
          status: 409,
          json: {
            detail: {
              code: "conversation_identity_ambiguous",
              message: "存在同名会话；请先在企微手动打开目标会话",
              scope: "item",
              retryable: false,
            },
          },
        });
        return;
      }
      await route.fulfill({
        json: {
          ok: true,
          conversationId: "conversation-1",
          draftLength: 4,
          targetVerified: true,
          messageSent: false,
        },
      });
    },
  );

  await page.goto("/#conversations");
  await page.getByRole("button", { name: /虚构同名家长/ }).click();
  await page.getByRole("textbox", { name: "企微草稿" }).fill("测试草稿");
  await page.getByRole("button", { name: "填入企微（不发送）" }).click();

  await expect(page.getByText("需要你确认同名会话")).toBeVisible();
  await page.getByRole("button", { name: "校验当前企微会话并填入" }).click();

  expect(draftBodies).toEqual([
    { text: "测试草稿", useCurrentSelection: false },
    { text: "测试草稿", useCurrentSelection: true },
  ]);
  await expect(page.getByRole("textbox", { name: "企微草稿" })).toHaveValue("");
  await expect(page.locator(".toast")).toContainText("没有发送");
});

test("导入 ST 已批准草稿后批量填入且保持不发送", async ({ page }) => {
  const liveMatchBodies: Array<Record<string, unknown>> = [];
  const events: string[] = [];
  await page.route("**/api/v1/settings", async (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    await route.fulfill({ json: { operations: { draftInsertionEnabled: true } } });
  });
  await page.route("**/api/v1/conversations?limit=250", async (route) => {
    await route.fulfill({ json: [] });
  });
  await page.route("**/api/v1/draft-packages/preview", async (route) => {
    await route.fulfill({
      json: {
        contractVersion: "student-track.wecom-draft-package.v1",
        packageId: "st-draft-test",
        messageSent: false,
        counts: { ready: 2, mapping_missing: 0, mapping_ambiguous: 0 },
        items: [{
          itemId: "test-item-1",
          studentId: "test-student-1",
          businessId: "TEST-001",
          displayName: "张三",
          conversationId: "test-conversation-1",
          status: "ready",
        }, {
          itemId: "test-item-2",
          studentId: "test-student-2",
          businessId: "TEST-002",
          displayName: "李四",
          conversationId: "test-conversation-2",
          status: "ready",
        }],
      },
    });
  });
  await page.route("**/api/v1/draft-packages/live-match", async (route) => {
    const body = JSON.parse(route.request().postData() || "{}");
    liveMatchBodies.push(body);
    events.push(`match:${body.scope}`);
    const conversationId = body.conversationIds[0];
    const isFallbackMiss = body.scope === "recent" && conversationId === "test-conversation-2";
    await route.fulfill({
      json: {
        scope: body.scope,
        limit: body.scope === "extended" ? 150 : 50,
        scannedCount: 12,
        totalRowCount: 460,
        matches: [{ conversationId, status: isFallbackMiss ? "not_found" : "ready", rowIndex: conversationId === "test-conversation-1" ? 3 : 104 }],
      },
    });
  });
  const draftBodies: Array<Record<string, unknown>> = [];
  await page.route("**/api/v1/conversations/*/draft", async (route) => {
    events.push("draft");
    draftBodies.push(JSON.parse(route.request().postData() || "{}"));
    await route.fulfill({
      json: {
        ok: true,
        conversationId: "test-conversation-1",
        draftLength: 9,
        targetVerified: true,
        messageSent: false,
      },
    });
  });

  await page.goto("/#conversations");
  await page.locator('.draft-package-import input[type="file"]').setInputFiles({
    name: "test-wecom-drafts.json",
    mimeType: "application/json",
    buffer: Buffer.from(JSON.stringify({
      contractVersion: "student-track.wecom-draft-package.v1",
      items: [
        { itemId: "test-item-1", text: "教师最终确认文本一。" },
        { itemId: "test-item-2", text: "教师最终确认文本二。" },
      ],
    })),
  });
  await expect(page.getByText("映射已确认，等待实时定位")).toHaveCount(2);
  await page.getByRole("button", { name: "批量填入 2 条（不发送）" }).click();

  await expect(page.getByText("已处理 2 / 2 · 成功 2 · 失败 0 · 转人工 0")).toBeVisible();
  expect(liveMatchBodies).toEqual([
    { conversationIds: ["test-conversation-1"], scope: "recent" },
    { conversationIds: ["test-conversation-2"], scope: "recent" },
    { conversationIds: ["test-conversation-2"], scope: "extended" },
  ]);
  expect(events).toEqual(["match:recent", "draft", "match:recent", "match:extended", "draft"]);
  expect(draftBodies).toEqual([
    { text: "教师最终确认文本一。", studentId: "test-student-1", useCurrentSelection: false, mappingDecision: "none", liveRowIndex: 3, liveExpectedSubtitle: "" },
    { text: "教师最终确认文本二。", studentId: "test-student-2", useCurrentSelection: false, mappingDecision: "none", liveRowIndex: 104, liveExpectedSubtitle: "" },
  ]);
  await expect(page.getByText("草稿已填入，尚未发送")).toHaveCount(2);
  await expect(page.locator(".toast")).toContainText("批量填入完成：已填入 2 条，失败 0 条，转人工 0 条；没有发送");
});
