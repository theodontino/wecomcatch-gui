import { test as base, expect } from "@playwright/test";
import type { Page } from "@playwright/test";
import { CSRF_TOKEN, mockCsrf, mockOverviewEmpty, mockSettingsMinimal } from "./helpers";

// 任何 e2e 都默认需要 csrf / overview / settings 三条"安全默认"路由。
// auto: true 让 spec 拿到 page 之前已经注册好，spec 自己不用再写 setup。
//
// `apiCalls` 是按需记录所有 /api/v1/* 调用的辅助 fixture；spec 想要断言
// path / method / body 时直接拿这个数组，不用每个测试自己加 page.on("request")。
export type ApiCall = { method: string; path: string; body?: string };

type Fixtures = {
  baseApis: void;
  csrfToken: string;
  apiCalls: ApiCall[];
};

export const test = base.extend<Fixtures>({
  baseApis: [
    async ({ page }, use) => {
      await mockCsrf(page);
      await mockOverviewEmpty(page);
      await mockSettingsMinimal(page);
      await use();
    },
    { auto: true },
  ],
  csrfToken: [CSRF_TOKEN, { option: true }],
  apiCalls: async ({ page }, use) => {
    const calls: ApiCall[] = [];
    const onRequest = (request: { method: () => string; url: () => string; postData: () => string | null }) => {
      const url = request.url();
      if (!url.includes("/api/v1/")) return;
      calls.push({
        method: request.method(),
        path: new URL(url).pathname,
        body: request.postData() ?? undefined,
      });
    };
    page.on("request", onRequest);
    try {
      await use(calls);
    } finally {
      page.off("request", onRequest);
    }
  },
});

export { expect };
export type { Page };
