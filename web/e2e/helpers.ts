import { type Page, type Route } from "@playwright/test";

export const CSRF_TOKEN = "test-csrf";

// 每个 spec 都需要 csrf；首页 /api/v1/overview 在 App 加载后会被
// 轮询，spec 自己可以 override。
export async function mockCsrf(page: Page) {
  await page.route("**/api/v1/security/csrf", async (route: Route) => {
    await route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({ token: CSRF_TOKEN }),
      headers: { "set-cookie": `wcc_csrf=${CSRF_TOKEN}; Path=/` },
    });
  });
}

// 默认安全的 /api/v1/overview：空任务、零水位。
export async function mockOverviewEmpty(page: Page) {
  await page.route("**/api/v1/overview", async (route: Route) => {
    await route.fulfill({
      json: {
        tasks: [],
        sync: null,
        archive: { messages: 0, conversations: { complete: 0, pending: 0 } },
      },
    });
  });
}

// 默认安全的 /api/v1/settings：未启用任何模型，无 keychain。
export async function mockSettingsMinimal(page: Page) {
  await page.route("**/api/v1/settings", async (route: Route) => {
    if (route.request().method() !== "GET") return route.fallback();
    await route.fulfill({
      json: {
        model: {
          cloudModelEnabled: false,
          baseUrl: "",
          model: "",
          reasoningEffort: "none",
        },
        keychainConfigured: false,
        authenticationRequired: false,
        modelProfiles: [],
        modelAssignments: {},
        privacy: { retentionDays: 30, noticeRead: false },
        conversationPolicy: {
          enabled: false,
          mode: "all_except_denylist",
          allow_conversation_ids: [],
          deny_conversation_ids: [],
          include_title_patterns: [],
          exclude_title_patterns: [],
          exclude_subtitle_patterns: [],
        },
        studentTrack: { enabled: false, baseUrl: "", tokenConfigured: false },
        rosterPolicy: { enabled: false, refreshIntervalHours: 24, bindingMode: "suggest" },
        operations: {
          draftInsertionEnabled: false,
          draftAuthorizationVersion: null,
          draftAuthorizedAt: null,
          messageSendingEnabled: false,
        },
        paths: { archiveDatabase: "/tmp/archive.sqlite3" },
      },
    });
  });
}

// 未处理的 /api/v1/* 返回 404，避免漏配导致隐性 pass。
export async function rejectUnmatchedApi(page: Page) {
  await page.route("**/api/v1/**", async (route: Route) => {
    if (route.request().method() === "OPTIONS") return route.fulfill({ status: 204 });
    return route.fulfill({ status: 404, json: { detail: `unhandled: ${route.request().method()} ${new URL(route.request().url()).pathname}` } });
  });
}

// 通用：拦截 GET 请求并返回指定 JSON。多次调用可叠加，顺序由 Playwright
// 决定（后注册的先生效），所以更具体的 path 应在更宽的 path 之后注册。
export async function mockGetJson(page: Page, path: string | RegExp, body: unknown) {
  const matcher = typeof path === "string" ? `**${path.startsWith("/") ? path : `/${path}`}` : path;
  await page.route(matcher, async (route: Route) => {
    if (route.request().method() !== "GET") return route.fallback();
    await route.fulfill({ json: body as object });
  });
}

export async function mockPostJson(page: Page, path: string | RegExp, body: unknown, status = 200) {
  const matcher = typeof path === "string" ? `**${path.startsWith("/") ? path : `/${path}`}` : path;
  await page.route(matcher, async (route: Route) => {
    if (route.request().method() !== "POST") return route.fallback();
    await route.fulfill({ status, json: body as object });
  });
}
