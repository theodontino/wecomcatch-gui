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
