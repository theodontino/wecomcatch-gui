import { expect, test } from "@playwright/test";

type Item = Record<string, any>;

function readyItem(id: string, name: string): Item {
  return {
    id,
    sourceId: "test-source",
    conversationId: `conversation-${id}`,
    conversationTitle: `${name}家长`,
    messageIds: [`message-${id}`],
    students: [{ id: `student-${id}`, name, studentId: `TEST-${id}` }],
    status: "ready_delivery",
    reasonCodes: [
      "feedback_category_parent_concern",
      "feedback_priority_high",
    ],
    classifier: "semantic-feedback-triage-v3",
    directoryVersion: "test-directory",
    createdAt: "2026-01-01T00:00:00Z",
    updatedAt: "2026-01-01T00:00:00Z",
  };
}

function pendingItem(id: string, name: string): Item {
  return { ...readyItem(id, name), status: "pending_triage", students: [] };
}

test("item failure is quarantined while the queue continues and activity survives navigation", async ({ page }) => {
  const items = [
    readyItem("good-1", "张三"),
    readyItem("bad-1", "李四"),
    readyItem("good-2", "王五"),
    pendingItem("pending-1", "赵六"),
    pendingItem("pending-2", "钱七"),
  ];
  const attempts: string[] = [];
  const requestOrder: string[] = [];
  let badFailedInBatch = false;

  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    if (path === "/api/v1/security/csrf") {
      return route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({ token: "test-csrf" }),
        headers: { "set-cookie": "wcc_csrf=test-csrf; Path=/" },
      });
    }
    if (path === "/api/v1/overview") {
      return route.fulfill({
        json: {
          tasks: [],
          sync: null,
          archive: {
            messages: 0,
            conversations: { complete: 0, pending: 0 },
          },
        },
      });
    }
    if (path === "/api/v1/message-packages") {
      return route.fulfill({
        json: {
          contractVersion: "wcc.candidate-message-package.v2",
          source: { label: "本机测试归档" },
          items: [],
        },
      });
    }
    if (path === "/api/v1/triage" && request.method() === "GET") {
      return route.fulfill({ json: items });
    }
    if (path === "/api/v1/directory") {
      return route.fulfill({
        json: {
          version: "test-directory",
          students: items.filter((item) => item.students[0]).map((item) => item.students[0]),
          classes: [],
          semesters: [],
          sessions: [],
        },
      });
    }
    if (path === "/api/v1/triage/progress") {
      const counts = items.reduce<Record<string, number>>((result, item) => {
        result[item.status] = (result[item.status] || 0) + 1;
        return result;
      }, {});
      return route.fulfill({
        json: {
          pendingTriage: counts.pending_triage || 0,
          gatePending: 0,
          readyDelivery: counts.ready_delivery || 0,
          needsTriage: 0,
          pendingAlignment: 0,
          deliveryFailed: counts.delivery_failed || 0,
          quarantinedDelivery: counts.delivery_failed || 0,
          delivered: counts.delivered || 0,
          archiveThresholdMonths: 6,
        },
      });
    }
    if (path === "/api/v1/triage/run" && request.method() === "POST") {
      requestOrder.push("triage");
      const pendingOne = items.find((item) => item.id === "pending-1") as Item;
      const pendingTwo = items.find((item) => item.id === "pending-2") as Item;
      pendingOne.status = "ready_delivery";
      pendingOne.students = [{ id: "student-pending-1", name: "赵六", studentId: "TEST-pending-1" }];
      pendingTwo.status = "archived_only";
      return route.fulfill({
        json: {
          processed: 2,
          remainingPending: 0,
          hasMore: false,
          segments: [pendingOne, pendingTwo],
        },
      });
    }
    if (path === "/api/v1/triage/retired-eligibility") {
      return route.fulfill({ json: { items: [], archived: [] } });
    }
    if (path === "/api/v1/directory/refresh-status") {
      return route.fulfill({ json: { available: true } });
    }
    if (path === "/api/v1/settings") {
      return route.fulfill({
        json: {
          modelProfiles: [{
            id: "local",
            name: "本机测试模型",
            location: "local",
            enabled: true,
          }],
          modelAssignments: { triageProfileId: "local" },
        },
      });
    }
    if (path === "/api/v1/handoff/publish" && request.method() === "POST") {
      requestOrder.push("publish");
      const ready = items.filter((item) => item.status === "ready_delivery");
      const failed = ready.find((item) => item.id === "bad-1") as Item;
      if (failed) {
        badFailedInBatch = true;
        failed.status = "delivery_failed";
        failed.delivery = { errorCode: "evidence_mismatch", attemptCount: 1 };
      }
      for (const item of ready.filter((candidate) => candidate.id !== "bad-1")) {
        item.status = "handoff_published";
      }
      return route.fulfill({
        json: {
          published: ready.length - (failed ? 1 : 0),
          duplicates: 0,
          failed: failed ? 1 : 0,
          attempted: ready.length,
          blockedRevisions: 0,
          remainingReady: 0,
          items: [],
          errors: failed ? [{ packageId: failed.id, code: "evidence_mismatch" }] : [],
        },
      });
    }
    const retryMatch = path.match(/^\/api\/v1\/triage\/([^/]+)\/retry$/);
    if (retryMatch && request.method() === "POST") {
      const item = items.find((candidate) => candidate.id === decodeURIComponent(retryMatch[1])) as Item;
      item.status = "ready_delivery";
      return route.fulfill({ json: item });
    }
    const deliveryMatch = path.match(/^\/api\/v1\/handoff\/publish\/([^/]+)$/);
    if (deliveryMatch && request.method() === "POST") {
      const id = decodeURIComponent(deliveryMatch[1]);
      attempts.push(id);
      const item = items.find((candidate) => candidate.id === id) as Item;
      if (id === "bad-1" && !badFailedInBatch && attempts.filter((value) => value === id).length === 1) {
        item.status = "delivery_failed";
        item.delivery = {
          errorCode: "evidence_mismatch",
          attemptCount: 1,
        };
        return route.fulfill({
          status: 422,
          contentType: "application/json",
          body: JSON.stringify({
            detail: {
              code: "evidence_mismatch",
              scope: "item",
              retryable: false,
              message: "模型证据与原始消息不一致",
            },
          }),
        });
      }
      item.status = "handoff_published";
      return route.fulfill({
        status: 200,
        json: { status: "published", packageId: id },
      });
    }
    return route.fulfill({ status: 404, json: { detail: "unhandled test route" } });
  });

  // v0.3.0 起流水线迁到 #tools 下的「处理流水线」tab
  await page.goto("/#tools");
  await page.locator(".tools-tab", { hasText: "处理流水线" }).click();
  // Pipeline 渲染就绪：01 步骤按钮 + 当前 view 的 h2 标题同时可见
  await expect(page.getByRole("button", { name: /01.*确定性初筛/ })).toBeVisible();
  await expect(page.getByRole("heading", { name: "确定性初筛", level: 2 })).toBeVisible();
  await page.getByRole("button", { name: /02.*LLM 筛选/ }).click();
  await page.getByRole("checkbox", { name: /持续筛选与发布/ }).check();
  await page.getByRole("button", { name: "开始持续筛选" }).click();

  // 同时存在待模型和旧发布项时，必须先调用 LLM，再批量发布。
  await expect.poll(() => requestOrder).toEqual(["triage", "publish"]);
  expect(attempts).toEqual([]);
  // 隔离后页面停在"需要你确认"视图，bad-1 的 errorCode 与 attemptCount 须如实出现
  await expect(page.getByText("转交失败")).toBeVisible();
  await expect(page.getByText(/原始消息不一致/)).toBeVisible();
  await expect(page.getByText(/已尝试 1 次/)).toBeVisible();
  // 只重试这一项，单项补发仍走显式安全入口，其他项不得被重新发起
  await page.getByRole("button", { name: "仅重试这一项" }).click();
  await expect.poll(() => attempts).toEqual(["bad-1"]);
  // 成功后隔离区不再显示该项目
  await expect(page.getByText("转交失败")).toHaveCount(0);
});
