import { expect, test } from "./fixtures";

test("历史反馈偏好只读预检后才允许显式确认重筛", async ({ page, apiCalls }) => {
  await page.route("**/api/v1/triage", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/v1/directory", (route) => route.fulfill({
    json: { version: "synthetic-directory", students: [], classes: [], semesters: [], sessions: [] },
  }));
  await page.route("**/api/v1/triage/progress", (route) => route.fulfill({
    json: {
      pendingTriage: 0,
      gatePending: 0,
      readyDelivery: 0,
      needsTriage: 0,
      pendingAlignment: 0,
      deliveryFailed: 0,
      archiveThresholdMonths: 6,
    },
  }));
  await page.route("**/api/v1/triage/retired-eligibility**", (route) => route.fulfill({
    json: { items: [], archived: [] },
  }));
  await page.route("**/api/v1/directory/refresh-status", (route) => route.fulfill({
    json: { available: true },
  }));
  await page.route("**/api/v1/triage/preference-recovery", async (route) => {
    if (route.request().method() === "GET") {
      await route.fulfill({ json: { archived: 120, eligible: 4, directEligible: 1, questionAnswerEligible: 3, limit: 25 } });
      return;
    }
    await route.fulfill({
      json: { attempted: 4, recovered: 4, published: 4, unchanged: 0, failed: 0, remaining: 0, errors: [] },
    });
  });

  await page.goto("/#tools");
  await page.locator(".tools-tab", { hasText: "处理流水线" }).click();
  await page.getByRole("button", { name: /02.*LLM 筛选/ }).click();
  await page.getByRole("button", { name: "只读预检历史回复" }).click();

  await expect(page.getByText("归档池 120 项 · 直接回复 1 项 · 问答证据对 3 项 · 可安全重筛 4 项")).toBeVisible();
  const confirmation = page.getByLabel("历史反馈偏好恢复确认词");
  const recover = page.getByRole("button", { name: "确认重筛最多 25 项" });
  await expect(recover).toBeDisabled();
  await confirmation.fill("REPROCESS_EXPLICIT_PREFERENCES");
  await expect(recover).toBeEnabled();
  await recover.click();

  await expect.poll(() => apiCalls.find((call) =>
    call.path === "/api/v1/triage/preference-recovery" && call.method === "POST"
  )?.body).toBe(JSON.stringify({
    confirmation: "REPROCESS_EXPLICIT_PREFERENCES",
    limit: 25,
  }));
  await expect(page.locator(".toast")).toContainText("4 项已发布到 ST 待教师复核");
});
