import { useEffect, useMemo, useRef, useState } from "react";

type Json = Record<string, any>;
type Page = "overview" | "sync" | "conversations" | "handoff" | "exceptions" | "summaries" | "reports" | "settings" | "about" | "tools";

const nav: Array<{ id: Page; label: string; glyph: string; group?: string }> = [
  { id: "overview", label: "概览", glyph: "◇" },
  { id: "sync", label: "同步与日志", glyph: "↻", group: "工作流" },
  { id: "tools", label: "处理流水线", glyph: "⇥" },
  { id: "exceptions", label: "异常中心", glyph: "△" },
  { id: "handoff", label: "中转仓库", glyph: "⇄" },
  { id: "summaries", label: "批量增量摘要", glyph: "≋", group: "附加工具" },
  { id: "reports", label: "日报与周报", glyph: "▤" },
  { id: "settings", label: "设置与隐私", glyph: "⚙", group: "系统" },
  { id: "about", label: "关于与使用须知", glyph: "i" },
];

let csrf = "";
let csrfRefresh: Promise<string> | null = null;

async function refreshCsrfToken() {
  if (csrfRefresh) return csrfRefresh;
  csrfRefresh = fetch("/api/v1/security/csrf", { credentials: "same-origin" })
    .then(async (response) => {
      const data = await response.json().catch(() => ({}));
      if (!response.ok || typeof data.token !== "string" || !data.token) {
        throw new Error("无法建立本机安全会话，请刷新页面后重试");
      }
      csrf = data.token;
      return csrf;
    })
    .finally(() => { csrfRefresh = null; });
  return csrfRefresh;
}
class ApiFailure extends Error {
  code: string;
  scope: "system" | "item";
  retryable: boolean;

  constructor(detail: Json, fallback: string) {
    super(typeof detail?.message === "string" ? detail.message : fallback);
    this.name = "ApiFailure";
    this.code = typeof detail?.code === "string" ? detail.code : "internal_error";
    this.scope = detail?.scope === "item" ? "item" : "system";
    this.retryable = Boolean(detail?.retryable);
  }
}

async function api(path: string, options: RequestInit = {}) {
  const method = (options.method ?? "GET").toUpperCase();
  const isMutation = !["GET", "HEAD", "OPTIONS"].includes(method);
  const request = async () => {
    const headers = new Headers(options.headers);
    if (options.body) headers.set("Content-Type", "application/json");
    if (isMutation) headers.set("X-CSRF-Token", csrf);
    const response = await fetch(path, { ...options, headers, credentials: "same-origin" });
    return { response, data: await response.json().catch(() => ({})) };
  };

  // A GUI-server restart intentionally rotates the CSRF secret.  A loaded page
  // can then hold an old header token while its cookie is already new (or vice
  // versa).  Refreshing and replaying the request once keeps the protection
  // strict without forcing the teacher to manually reload the whole page.
  if (isMutation && !csrf) await refreshCsrfToken();
  let { response, data } = await request();
  if (isMutation && response.status === 403 && data.detail === "CSRF token rejected") {
    await refreshCsrfToken();
    ({ response, data } = await request());
  }
  if (!response.ok) {
    const detail = data.detail;
    if (detail && typeof detail === "object") {
      throw new ApiFailure(detail, `请求失败（${response.status}）`);
    }
    throw new Error(typeof detail === "string" ? detail : `请求失败（${response.status}）`);
  }
  return data;
}

function App() {
  const [page, setPage] = useState<Page>((location.hash.slice(1) as Page) || "overview");
  const [ready, setReady] = useState(false);
  const [dark, setDark] = useState(() => localStorage.getItem("wcc-theme") === "dark" || (!localStorage.getItem("wcc-theme") && matchMedia("(prefers-color-scheme: dark)").matches));
  const [toast, setToast] = useState("");
  const [backgroundState, setBackgroundState] = useState<Json>({ tasks: [], sync: null });
  const [pipelineActivity, setPipelineActivity] = useState<Json | null>(null);
  const [, setClockTick] = useState(0);

  useEffect(() => {
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    localStorage.setItem("wcc-theme", dark ? "dark" : "light");
  }, [dark]);
  useEffect(() => {
    refreshCsrfToken().then(() => setReady(true)).catch((error) => setToast(error.message));
  }, []);
  useEffect(() => { location.hash = page; }, [page]);
  useEffect(() => {
    if (!ready) return;
    let active = true;
    const refreshBackground = () => api("/api/v1/overview")
      .then((data) => { if (active) setBackgroundState({ tasks: data.tasks || [], sync: data.sync || null }); })
      .catch(() => undefined);
    refreshBackground();
    const poll = window.setInterval(refreshBackground, 2500);
    const clock = window.setInterval(() => setClockTick((value) => value + 1), 1000);
    const source = new EventSource("/api/v1/events");
    source.addEventListener("task", (event) => {
      const task = JSON.parse((event as MessageEvent).data);
      setBackgroundState((old: Json) => ({
        ...old,
        tasks: [task, ...(old.tasks || []).filter((item: Json) => item.id !== task.id)].slice(0, 20),
      }));
    });
    return () => {
      active = false;
      window.clearInterval(poll);
      window.clearInterval(clock);
      source.close();
    };
  }, [ready]);

  const notify = (message: string) => { setToast(message); window.setTimeout(() => setToast(""), 3600); };
  const content = page === "overview" ? <Overview onNavigate={setPage} />
    : page === "sync" ? <SyncPage notify={notify} />
    : page === "conversations" ? <Conversations notify={notify} />
    : page === "exceptions" ? <ExceptionsPage notify={notify} />
    : page === "handoff" ? <HandoffPage notify={notify} />
    : page === "summaries" ? <Summaries notify={notify} />
    : page === "reports" ? <Reports notify={notify} />
    : page === "settings" ? <Settings notify={notify} onNavigate={setPage as (page: string) => void} />
    : page === "tools" ? <ToolsDiagnostics notify={notify} onNavigate={setPage as (page: string) => void} onPipelineActivity={setPipelineActivity} />
    : <About />;

  return <div className="app-shell">
    <aside className="sidebar">
      <div className="brand"><BrandMark /><div><strong>WeComCatch</strong><span>本机消息工作台</span></div></div>
      <nav>{nav.map((item, index) => <div key={item.id}>
        {item.group && <div className="nav-group">{item.group}</div>}
        <button className={`nav-item ${page === item.id ? "active" : ""}`} onClick={() => setPage(item.id)}>
          <span className="nav-glyph">{item.glyph}</span>{item.label}
        </button>
        {index === 0 && <div className="nav-divider" />}
      </div>)}</nav>
      <div className="sidebar-foot"><span className="status-dot" />仅本机 · 草稿不发送</div>
    </aside>
    <main className="main">
      <header className="topbar"><div className="crumb">WeComCatch <span>/</span> {nav.find((item) => item.id === page)?.label}</div>
        <button className="icon-button" aria-label="切换主题" onClick={() => setDark(!dark)}>{dark ? "☀" : "◐"}</button>
      </header>
      {ready && <GlobalActivityBar
        pipelineActivity={pipelineActivity}
        backgroundState={backgroundState}
        onNavigate={setPage}
      />}
      <div className="page">
        {!ready ? <Loading /> : <>
          {content}
        </>}
      </div>
    </main>
    {toast && <div className="toast">{toast}</div>}
  </div>;
}

function GlobalActivityBar({
  pipelineActivity,
  backgroundState,
  onNavigate,
}: {
  pipelineActivity: Json | null;
  backgroundState: Json;
  onNavigate: (page: Page) => void;
}) {
  const sync = backgroundState.sync;
  const batch = sync?.batch || {};
  const syncDone = Number(batch.completed || 0) + Number(batch.failed || 0) + Number(batch.partial || 0);
  const syncTotal = Number(batch.task_count || sync?.target_count || 0);
  const syncActivity = sync?.job_status === "running" ? {
    kind: "sync",
    title: "正在拉取企微消息",
    phase: syncTotal ? `已处理 ${syncDone} / ${syncTotal} 个会话` : "正在扫描并建立归档任务",
    progress: syncTotal ? Math.min(99, Math.round((syncDone / syncTotal) * 100)) : null,
    etaSeconds: Number(sync.estimate?.remaining_seconds || 0),
    startedAt: sync.started_at,
    page: "sync" as Page,
  } : null;
  const runningTask = (backgroundState.tasks || []).find((task: Json) =>
    task.status === "running"
    && !(task.command === "sync-start" && syncActivity)
  );
  const taskActivity = runningTask ? {
    kind: runningTask.command,
    title: runningTask.command === "summarize-batch" ? "正在生成增量摘要"
      : runningTask.command === "export" ? "正在导出归档"
        : "正在启动企微同步",
    phase: runningTask.phase,
    progress: Number(runningTask.progress || 0),
    etaSeconds: 0,
    startedAt: runningTask.startedAt,
    page: runningTask.command === "summarize-batch" ? "summaries" as Page : "sync" as Page,
  } : null;
  const activity = pipelineActivity || syncActivity || taskActivity;
  if (!activity) return null;
  const elapsedSeconds = activity.startedAt
    ? Math.max(0, Math.floor((Date.now() - new Date(activity.startedAt).getTime()) / 1000))
    : 0;
  return <button className="global-activity" onClick={() => onNavigate(activity.page)}>
    <span className="global-activity-orb"><i /></span>
    <span className="global-activity-copy">
      <strong>{activity.title}</strong>
      <small>{activity.phase}</small>
    </span>
    <span className="global-activity-time">
      <small>已运行 {formatElapsed(elapsedSeconds)}</small>
      <strong>{activity.etaSeconds ? `剩余 ${formatDuration(activity.etaSeconds)}` : "正在运行"}</strong>
    </span>
    <span className={`global-activity-progress ${activity.progress == null ? "indeterminate" : ""}`}>
      <i style={{ width: activity.progress == null ? "32%" : `${activity.progress}%` }} />
    </span>
    <b>{activity.progress == null ? "···" : `${activity.progress}%`}</b>
  </button>;
}

function formatElapsed(seconds: number) {
  if (!Number.isFinite(seconds) || seconds < 60) return `${Math.max(0, seconds)} 秒`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} 分 ${seconds % 60} 秒`;
  return `${Math.floor(minutes / 60)} 小时 ${minutes % 60} 分`;
}

function BrandMark() { return <div className="brand-mark"><i /><i /><i /></div>; }
function Loading() { return <div className="loading"><span className="spinner" />正在建立本机安全会话…</div>; }
function Empty({ title, body }: { title: string; body: string }) { return <div className="empty"><div className="empty-icon">◇</div><strong>{title}</strong><p>{body}</p></div>; }
function PageTitle({ eyebrow, title, description, action }: { eyebrow?: string; title: string; description: string; action?: React.ReactNode }) { return <div className="page-heading"><div><span className="eyebrow">{eyebrow}</span><h1>{title}</h1><p>{description}</p></div>{action}</div>; }
function Pill({ children, tone = "neutral" }: { children: React.ReactNode; tone?: string }) { return <span className={`pill ${tone}`}>{children}</span>; }

function Overview({ onNavigate }: { onNavigate: (page: Page) => void }) {
  const [data, setData] = useState<Json | null>(null);
  useEffect(() => { Promise.all([api("/api/v1/overview"), api("/api/v1/message-packages?limit=1")]).then(([overview,packages])=>setData({...overview,packageContract:packages.contractVersion,source:packages.source})); }, []);
  if (!data) return <Loading />;
  const conversations = data.archive?.conversations ?? {};
  const latestTask = data.tasks?.[0];
  return <>
    <PageTitle eyebrow="WCC 理想工作流" title="把散落的企微消息，变成下游可直接处理的信息流" description="WeComCatch 负责采集、整理和减负：发现新增消息，保存可追溯原文，完成去重、切段与基础过滤，再交付通用候选消息包。" action={<div className="button-row"><button className="secondary" onClick={() => onNavigate("tools")}>查看诊断页</button><button className="primary" onClick={() => onNavigate("sync")}>立即同步 <span>→</span></button></div>} />
    <section className="core-answer card"><div><span className="eyebrow">一句话理解</span><h2>WCC 是企业微信消息的本机整理与对齐层</h2><p>输入是企业微信原始消息，输出是去重、按时间切段、经过语义减负并按唯一精确姓名对齐的候选包。业务事实、课次和正式入库仍由 StudentTrack 负责。</p></div><div className="contract-stamp"><span>核心输出</span><strong>{data.packageContract||'wcc.candidate-message-package.v2'}</strong><small>{data.source?.label||'本机企业微信'} · 可追溯消息 ID</small></div></section>
    <section className="ideal-flow card">
      <div className="card-head"><div><span className="eyebrow">从左到右的一条主链</span><h2>一次理想工作流</h2></div><Pill tone="green">无自动外发</Pill></div>
      <div className="workflow-map">
        <div className="workflow-stage passive"><span className="stage-number">01</span><div className="stage-icon">◎</div><strong>确定数据源</strong><p>为账号或运行档案设置稳定来源 ID，水位彼此隔离。</p><small>{data.source?.accountLabel||'default'} · 配置一次</small></div>
        <span className="flow-arrow">→</span>
        <button className="workflow-stage" onClick={()=>onNavigate('sync')}><span className="stage-number">02</span><div className="stage-icon">↻</div><strong>扫描新增消息</strong><p>快速扫描会话列表，只打开变化会话，维护同步水位。</p><small>{conversations.pending??0} 个会话待归档</small></button>
        <span className="flow-arrow">→</span>
        <button className="workflow-stage" onClick={()=>onNavigate('conversations')}><span className="stage-number">03</span><div className="stage-icon">≡</div><strong>归档与整理</strong><p>保留原文、发送者、时间、消息 ID；去重并按会话时间切段。</p><small>{data.archive.messages??0} 条可追溯消息</small></button>
        <span className="flow-arrow">→</span>
        <button className="workflow-stage" onClick={()=>onNavigate('tools')}><span className="stage-number">04</span><div className="stage-icon">⇥</div><strong>交付候选消息包</strong><p>排除系统通知、广告和无正文内容，用通用信号降低噪音。</p><small>在「高级诊断 → 候选消息包」冷处理查看</small></button>
      </div>
      <div className="downstream-lane"><span>WCC 对齐后下游接手</span><strong>StudentTrack</strong><p>业务提取 → 证据校验 → 课次选择 → 教师复核 → 沟通记录 / 学生画像 / VPS 证据 / AI 反馈</p></div>
    </section>
    <section className="metric-grid">
      <Metric label="已归档会话" value={conversations.complete ?? 0} detail={`${data.archive.messages ?? 0} 条消息证据`} accent="blue" />
      <Metric label="消息证据" value={data.archive.messages ?? 0} detail="原文、发送者、时间与消息 ID" accent="amber" />
      <Metric label="候选消息包 API" value="v2" detail="语义初筛与唯一姓名对齐" accent="green" compact />
      <Metric label="归档水位" value={conversations.pending ? `${conversations.pending} 待归档` : "已追平"} detail="以消息回执判断增量" accent="violet" compact />
    </section>
    <section className="boundary-grid">
      <div className="card boundary-card"><div className="card-head"><div><span className="eyebrow">WCC 核心能力</span><h2>它真正帮你省掉什么</h2></div><Pill tone="blue">主产品</Pill></div><ul><li><b>少找消息：</b>自动发现新增会话并维护水位。</li><li><b>少做清洗：</b>去重、按时间切段、排除明显噪音。</li><li><b>少丢证据：</b>保留原文、发送者、时间和稳定消息 ID。</li><li><b>少做搬运：</b>通过版本化 API 让下游增量读取。</li></ul></div>
      <div className="card boundary-card muted-boundary"><div className="card-head"><div><span className="eyebrow">明确不做</span><h2>这些判断交给 StudentTrack</h2></div><Pill tone="amber">业务边界</Pill></div><ul><li>不自动判断会话对应哪个学生。</li><li>不提取课次、沟通记录或学生画像。</li><li>不替教师确认业务事实或证据。</li><li>不直接写入 StudentTrack 数据库。</li></ul></div>
      <div className="card boundary-card addon-card"><div className="card-head"><div><span className="eyebrow">可选添头</span><h2>摘要、日报与周报</h2></div><Pill tone="neutral">非主链</Pill></div><p>需要快速浏览大量会话时可以使用；关闭也完全不影响扫描、归档和候选消息包 API。</p><div className="button-row"><button className="secondary" onClick={()=>onNavigate('summaries')}>增量摘要</button><button className="secondary" onClick={()=>onNavigate('reports')}>日报周报</button></div></div>
      <div className="card boundary-card"><div className="card-head"><div><span className="eyebrow">最近任务</span><h2>运行记录</h2></div></div>{latestTask ? <div className="task-summary"><div className="task-orb">↻</div><div><strong>{latestTask.command}</strong><p>{latestTask.phase} · {latestTask.progress}%</p></div><Pill tone={latestTask.status === 'failed' ? 'amber' : 'blue'}>{latestTask.status}</Pill></div> : <Empty title="还没有 GUI 任务" body="首次同步后，这里会显示阶段与检查点。" />}</div>
    </section>
  </>;
}
function Metric({ label, value, detail, accent, compact }: any) { return <div className={`metric card ${accent}`}><div className="metric-top"><span>{label}</span><i /></div><strong className={compact ? "compact" : ""}>{value}</strong><small>{detail}</small></div>; }

function SyncPage({ notify }: { notify: (x: string) => void }) {
  const [tasks, setTasks] = useState<Json[]>([]);
  const [busy, setBusy] = useState(false);
  const refresh = () => api("/api/v1/overview").then((d) => setTasks(d.tasks ?? []));
  useEffect(() => { refresh(); const source = new EventSource("/api/v1/events"); source.addEventListener("task", (event) => { const task = JSON.parse((event as MessageEvent).data); setTasks((old) => [task, ...old.filter((item) => item.id !== task.id)].slice(0, 20)); setBusy(task.status === 'running'); }); return () => source.close(); }, []);
  const start = async (command: string) => { setBusy(true); try { const task = await api(`/api/v1/tasks/${command}`, { method: "POST", body: "{}" }); setTasks((old) => [task, ...old]); notify(command === 'sync-start' ? "同步任务已启动" : "导出任务已启动"); } catch (e: any) { notify(e.message); setBusy(false); } };
  return <><PageTitle eyebrow="工作流" title="同步与日志" description="一次只允许一个实例控制企微；任务进度通过本机事件流更新。" action={<button className="primary" disabled={busy} onClick={() => start("sync-start")}>{busy ? '任务运行中…' : '启动同步'}</button>} />
    <div className="amber-banner"><span>!</span><div><strong>同步会移动和滚动企微窗口</strong><p>请保持 Mac 解锁且不要同时手动调整企微窗口。系统不会发送任何消息。</p></div></div>
    <div className="card table-card"><div className="card-head"><div><span className="eyebrow">实时状态</span><h2>任务与检查点</h2></div><button className="secondary" onClick={() => start('export')} disabled={busy}>刷新归档导出</button></div>
      {tasks.length ? <div className="task-list">{tasks.map((task) => <div className="task-row" key={task.id}><div className={`task-state ${task.status}`}><span /></div><div className="task-main"><strong>{task.command === 'sync-start' ? '企微增量同步' : '归档文件导出'}</strong><small>{task.phase} · {new Date(task.startedAt).toLocaleString()}</small><div className="progress"><i style={{ width: `${task.progress}%` }} /></div></div><Pill tone={task.status === 'failed' ? 'amber' : task.status === 'complete' ? 'green' : 'blue'}>{task.status}</Pill><span className="task-percent">{task.progress}%</span></div>)}</div> : <Empty title="暂无任务" body="启动同步后会展示扫描、归档和完成状态。" />}
    </div></>;
}

function Conversations({ notify }: { notify: (message: string) => void }) {
  const [items, setItems] = useState<Json[]>([]); const [selected, setSelected] = useState<Json | null>(null); const [messages, setMessages] = useState<Json[]>([]); const [operations, setOperations] = useState<Json>({ draftInsertionEnabled: false }); const [query, setQuery] = useState(""); const [draft, setDraft] = useState(""); const [draftBusy, setDraftBusy] = useState(false); const [requiresCurrentSelection, setRequiresCurrentSelection] = useState(false);
  const [draftPackage, setDraftPackage] = useState<Json | null>(null); const [draftPackagePreview, setDraftPackagePreview] = useState<Json | null>(null); const [draftPackageBusyId, setDraftPackageBusyId] = useState<string | null>(null); const [draftPackageBatchBusy, setDraftPackageBatchBusy] = useState(false); const [draftPackageProgress, setDraftPackageProgress] = useState<Json | null>(null);
  const [draftMappingQueries, setDraftMappingQueries] = useState<Record<string, string>>({});
  useEffect(() => { Promise.all([api("/api/v1/conversations?limit=250"), api("/api/v1/settings")]).then(([conversations, settings]) => { setItems(conversations); setOperations(settings.operations || {}); }); }, []);
  const open = async (item: Json) => { setSelected(item); setRequiresCurrentSelection(false); setMessages(await api(`/api/v1/conversations/${encodeURIComponent(item.id)}/messages?limit=300`)); };
  const fillDraft = async (useCurrentSelection = false) => { if (!selected || !draft.trim()) return; setDraftBusy(true); try { const result = await api(`/api/v1/conversations/${encodeURIComponent(selected.id)}/draft`, { method: "POST", body: JSON.stringify({ text: draft, useCurrentSelection }) }); setDraft(""); setRequiresCurrentSelection(false); notify(`草稿已填入「${selected.title}」的企微输入框，共 ${result.draftLength} 个字符；没有发送`); } catch (error: any) { if (error instanceof ApiFailure && ["conversation_identity_ambiguous", "conversation_not_available", "conversation_changed", "current_conversation_not_target"].includes(error.code)) { setRequiresCurrentSelection(true); } notify(error.message); } finally { setDraftBusy(false); } };
  const locateDraftItems = async (group: Json[]): Promise<Json[]> => {
    const conversationIds = [...new Set(group.map((item: Json) => item.conversationId).filter(Boolean))] as string[];
    if (!conversationIds.length) return group;
    const scan = async (ids: string[], scope: "recent" | "extended") => api("/api/v1/draft-packages/live-match", { method: "POST", body: JSON.stringify({ conversationIds: ids, scope }) });
    const recent = await scan(conversationIds, "recent");
    const recentMatches = new Map<string, Json>((recent.matches || []).map((match: Json): [string, Json] => [match.conversationId, match]));
    const fallbackIds = conversationIds.filter((id) => recentMatches.get(id)?.status === "not_found");
    const extended = fallbackIds.length ? await scan(fallbackIds, "extended") : null;
    const matches = new Map<string, Json>([...(recent.matches || []), ...((extended?.matches || []) as Json[])].map((match: Json): [string, Json] => [match.conversationId, match]));
    return group.map((item: Json): Json => {
      const match = matches.get(item.conversationId);
      return match?.status === "ready"
        ? { ...item, status: "ready", liveRowIndex: match.rowIndex, liveExpectedSubtitle: match.expectedSubtitle || "", error: "" }
        : { ...item, status: "needs_current_selection", liveRowIndex: null, liveExpectedSubtitle: "", error: match?.status === "ambiguous" ? "会话匹配存在歧义，请人工确认" : "当前前 150 个会话均未找到，请人工确认" };
    });
  };
  const mergeLocatedItems = (located: Json[]) => setDraftPackagePreview((current: Json | null) => current ? { ...current, items: current.items.map((item: Json) => located.find((entry: Json) => entry.itemId === item.itemId) || item) } : current);
  const importDraftPackage = async (file?: File) => { if (!file) return; if (file.size > 1024 * 1024) return notify("企微草稿包超过 1 MB，已拒绝读取"); try { const parsed = JSON.parse(await file.text()); const preview = await api("/api/v1/draft-packages/preview", { method: "POST", body: JSON.stringify(parsed) }); setDraftPackage(parsed); setDraftPackagePreview(preview); setDraftPackageProgress(null); notify(`已校验 ${preview.items.length} 条草稿；每条先查前 50 个，未找到再查前 150 个会话`); } catch (error: any) { setDraftPackage(null); setDraftPackagePreview(null); setDraftPackageProgress(null); notify(error.message || "企微草稿包无效"); } };
  const runPackageDraft = async (previewItem: Json, useCurrentSelection = false, mappingDecision: "none" | "once" | "remember" = "none") => { const packageItem = draftPackage?.items?.find((item: Json) => item.itemId === previewItem.itemId); if (!packageItem || !previewItem.conversationId) return { ok: false, system: false, retryable: false, message: "请先选择企微会话" }; try { const result = await api(`/api/v1/conversations/${encodeURIComponent(previewItem.conversationId)}/draft`, { method: "POST", body: JSON.stringify({ text: packageItem.text, studentId: previewItem.studentId, useCurrentSelection, mappingDecision, liveRowIndex: previewItem.liveRowIndex ?? null, liveExpectedSubtitle: previewItem.liveExpectedSubtitle || "" }) }); if (result.messageSent !== false) throw new Error("草稿接口返回了未知发送状态，已停止"); setDraftPackagePreview((current: Json | null) => current ? { ...current, items: current.items.map((item: Json) => item.itemId === previewItem.itemId ? { ...item, status: "filled", error: result.mappingWarning, mappingSaved: result.mappingSaved === true } : item) } : current); return { ok: true, system: false, retryable: false, message: result.mappingSaved ? "会话映射已记住" : result.mappingWarning || "" }; } catch (error: any) { const needsSelection = error instanceof ApiFailure && ["conversation_identity_ambiguous", "conversation_not_available", "conversation_changed", "current_conversation_not_target"].includes(error.code); const status = needsSelection ? "needs_current_selection" : "failed"; const message = error.message || "草稿填入失败"; const retryable = error instanceof ApiFailure && error.retryable && error.code !== "existing_draft_present"; setDraftPackagePreview((current: Json | null) => current ? { ...current, items: current.items.map((item: Json) => item.itemId === previewItem.itemId ? { ...item, status, error: message, errorCode: error instanceof ApiFailure ? error.code : "internal_error", retryable, mappingDecision, useCurrentSelection } : item) } : current); return { ok: false, system: !(error instanceof ApiFailure && error.scope === "item"), retryable, message }; } };
  const fillPackageDraft = async (previewItem: Json, useCurrentSelection = false, mappingDecision: "none" | "once" | "remember" = "none") => { setDraftPackageBusyId(previewItem.itemId); let item = previewItem; if (!useCurrentSelection && item.liveRowIndex == null) { item = (await locateDraftItems([item]))[0]; mergeLocatedItems([item]); if (item.status !== "ready") { setDraftPackageBusyId(null); notify(item.error); return; } } const result = await runPackageDraft(item, useCurrentSelection, mappingDecision); setDraftPackageBusyId(null); notify(result.ok ? `${item.displayName}的草稿已填入企微；没有发送${result.message ? `；${result.message}` : ""}` : result.message); };
  const fillReadyPackageDrafts = async () => { const ready = (draftPackagePreview?.items || []).filter((item: Json) => item.status === "ready"); if (!ready.length) return; setDraftPackageBatchBusy(true); let filled = 0; let failed = 0; let manual = 0; let stopped = false; setDraftPackageProgress({ completed: 0, total: ready.length, filled: 0, failed: 0, manual: 0, currentDisplayName: ready[0].displayName }); try { for (const item of ready) { setDraftPackageBusyId(item.itemId); setDraftPackageProgress({ completed: filled + failed + manual, total: ready.length, filled, failed, manual, currentDisplayName: `正在定位 ${item.displayName}` }); const located = (await locateDraftItems([item]))[0]; mergeLocatedItems([located]); if (located.status !== "ready") { manual += 1; setDraftPackageProgress({ completed: filled + failed + manual, total: ready.length, filled, failed, manual, currentDisplayName: null }); continue; } setDraftPackageProgress({ completed: filled + failed + manual, total: ready.length, filled, failed, manual, currentDisplayName: item.displayName }); const result = await runPackageDraft(located); if (result.ok) filled += 1; else failed += 1; setDraftPackageProgress({ completed: filled + failed + manual, total: ready.length, filled, failed, manual, currentDisplayName: null }); if (result.system) { stopped = true; break; } } } finally { setDraftPackageBusyId(null); setDraftPackageBatchBusy(false); } notify(stopped ? `批量填入因系统异常停止：已填入 ${filled} 条，失败 ${failed} 条，转人工 ${manual} 条；没有发送` : `批量填入完成：已填入 ${filled} 条，失败 ${failed} 条，转人工 ${manual} 条；没有发送`); };
  const retryFailedPackageDrafts = async () => {
    const failedItems = (draftPackagePreview?.items || []).filter((item: Json) => item.status === "failed" && item.conversationId && item.retryable === true && item.errorCode !== "existing_draft_present");
    if (!failedItems.length) return;
    setDraftPackageBatchBusy(true);
    let filled = 0; let failed = 0; let manual = 0; let stopped = false;
    setDraftPackageProgress({ completed: 0, total: failedItems.length, filled: 0, failed: 0, manual: 0, currentDisplayName: "正在统一定位待重试会话" });
    try {
      for (const item of failedItems) {
          const located = item.useCurrentSelection === true ? item : (await locateDraftItems([item]))[0];
          mergeLocatedItems([located]);
          if (located.status === "needs_current_selection" && located.useCurrentSelection !== true) { manual += 1; continue; }
          setDraftPackageBusyId(located.itemId);
          const result = await runPackageDraft(located, located.useCurrentSelection === true, located.mappingDecision || "none");
          if (result.ok) filled += 1; else failed += 1;
          setDraftPackageProgress({ completed: filled + failed + manual, total: failedItems.length, filled, failed, manual, currentDisplayName: null });
          if (result.system) { stopped = true; break; }
      }
    } finally { setDraftPackageBusyId(null); setDraftPackageBatchBusy(false); }
    notify(stopped ? `失败重试因系统异常停止：已填入 ${filled} 条，仍失败 ${failed} 条，转人工 ${manual} 条；没有发送` : `失败重试完成：已填入 ${filled} 条，仍失败 ${failed} 条，转人工 ${manual} 条；没有发送`);
  };
  const mappingCandidates = (item: Json) => {
    const candidates = item.status === "mapping_ambiguous"
      ? item.conversationCandidates || []
      : items;
    const query = (draftMappingQueries[item.itemId] || "").trim().toLocaleLowerCase();
    if (!query) return candidates;
    return candidates.filter((candidate: Json) => `${candidate.conversationTitle || candidate.title || ""} ${candidate.subtitle || ""}`.toLocaleLowerCase().includes(query));
  };
  const filtered = items.filter((item) => `${item.title} ${item.subtitle}`.toLowerCase().includes(query.toLowerCase()));
  const retryableDraftItems = (draftPackagePreview?.items || []).filter((item: Json) => item.status === "failed" && item.conversationId && item.retryable === true && item.errorCode !== "existing_draft_present");
  return <><PageTitle eyebrow="证据库 · 草稿操作" title="已归档会话" description="浏览本机消息证据，并可在一次授权后把草稿填入已校验的企微会话；WCG 不会发送。" />
    {retryableDraftItems.length > 0 && <div className="button-row draft-package-retry"><button className="warning" disabled={!operations.draftInsertionEnabled || draftPackageBatchBusy} onClick={retryFailedPackageDrafts}>{draftPackageBatchBusy ? "正在重试失败项…" : `重试失败 ${retryableDraftItems.length} 条（不发送）`}</button></div>}
    <section className="card draft-package-import">
      <div className="card-head"><div><span className="eyebrow">Student Track · no-send</span><h2>导入已批准反馈草稿</h2></div><div className="button-row"><label className="secondary file-button">选择 JSON<input type="file" accept="application/json,.json" onChange={(event) => { void importDraftPackage(event.target.files?.[0]); event.currentTarget.value = ""; }} /></label>{draftPackagePreview && <button className="primary" disabled={!operations.draftInsertionEnabled || draftPackageBatchBusy || !draftPackagePreview.items.some((item: Json) => item.status === "ready")} onClick={fillReadyPackageDrafts}>{draftPackageBatchBusy ? `批量填入中 ${draftPackageProgress?.completed || 0}/${draftPackageProgress?.total || 0}` : `批量填入 ${draftPackagePreview.items.filter((item: Json) => item.status === "ready").length} 条（不发送）`}</button>}</div></div>
      <p>每条草稿先重新读取当前前 50 个会话；明确未找到时再扩大到前 150 个。两次都找不到或存在歧义的条目转人工，并同时核对左侧会话行与聊天顶部标题；已有输入框文本只检查一次且绝不覆盖，最终仍由你在企微点击发送。</p>
      {draftPackageProgress && <div className="draft-package-progress"><div className="progress"><i style={{ width: `${draftPackageProgress.total ? draftPackageProgress.completed / draftPackageProgress.total * 100 : 0}%` }} /></div><small>{draftPackageProgress.currentDisplayName ? `正在处理 ${draftPackageProgress.currentDisplayName} · ` : ""}已处理 {draftPackageProgress.completed} / {draftPackageProgress.total} · 成功 {draftPackageProgress.filled} · 失败 {draftPackageProgress.failed} · 转人工 {draftPackageProgress.manual || 0}</small></div>}
      {draftPackagePreview && <div className="draft-package-list">{draftPackagePreview.items.map((item: Json) => <div className="draft-package-row" key={item.itemId}>
        <div><strong>{item.displayName}</strong><small>{item.businessId} · {item.status === "ready" ? "映射已确认，等待实时定位" : item.status === "filled" ? `草稿已填入，尚未发送${item.mappingSaved ? "；会话映射已记住" : ""}` : item.status === "mapping_missing" ? "没有已确认会话映射" : item.status === "mapping_ambiguous" ? "存在多个会话映射" : item.status === "failed" ? `填入失败：${item.error || "请重试"}` : item.error || "请先在企微手动打开目标会话"}</small></div>
        {["mapping_missing", "mapping_ambiguous"].includes(item.status) && <div className="draft-package-mapping-choice">
          <input type="search" aria-label={`${item.displayName}搜索会话`} placeholder="搜索会话…" value={draftMappingQueries[item.itemId] || ""} onChange={(event) => setDraftMappingQueries((current) => ({ ...current, [item.itemId]: event.target.value }))} />
          <select aria-label={`${item.displayName}目标会话`} value={item.conversationId || ""} onChange={(event) => setDraftPackagePreview((current: Json | null) => current ? { ...current, items: current.items.map((entry: Json) => entry.itemId === item.itemId ? { ...entry, conversationId: event.target.value || null } : entry) } : current)}><option value="">选择归档会话…</option>{mappingCandidates(item).map((candidate: Json) => <option key={candidate.conversationId || candidate.id} value={candidate.conversationId || candidate.id}>{candidate.conversationTitle || candidate.title || "未命名会话"}</option>)}</select>
          <button className="secondary" disabled={!operations.draftInsertionEnabled || !item.conversationId || draftPackageBatchBusy || draftPackageBusyId === item.itemId} onClick={() => fillPackageDraft(item, true, "once")}>{draftPackageBusyId === item.itemId ? "正在校验…" : "仅本次使用"}</button>
          <button className="warning" disabled={!operations.draftInsertionEnabled || !item.conversationId || draftPackageBatchBusy || draftPackageBusyId === item.itemId} onClick={() => fillPackageDraft(item, true, "remember")}>{draftPackageBusyId === item.itemId ? "正在校验…" : "确认并记住"}</button>
        </div>}
        {item.status === "ready" && <button className="primary" disabled={!operations.draftInsertionEnabled || draftPackageBatchBusy || draftPackageBusyId === item.itemId} onClick={() => fillPackageDraft(item)}>{draftPackageBusyId === item.itemId ? "正在填入…" : "填入企微（不发送）"}</button>}
        {item.status === "needs_current_selection" && <div className="button-row"><button className="secondary" disabled={!operations.draftInsertionEnabled || draftPackageBatchBusy || draftPackageBusyId === item.itemId} onClick={() => fillPackageDraft(item, true, "once")}>{draftPackageBusyId === item.itemId ? "正在校验…" : "仅本次使用"}</button><button className="warning" disabled={!operations.draftInsertionEnabled || draftPackageBatchBusy || draftPackageBusyId === item.itemId} onClick={() => fillPackageDraft(item, true, "remember")}>{draftPackageBusyId === item.itemId ? "正在校验…" : "确认并记住"}</button></div>}
        {item.status === "filled" && <Pill tone="green">未发送</Pill>}{item.status === "failed" && <Pill tone="amber">失败</Pill>}
      </div>)}</div>}
    </section>
    <div className="master-detail card"><div className="master"><div className="search"><span>⌕</span><input placeholder="搜索会话标题" value={query} onChange={(e) => setQuery(e.target.value)} /></div><div className="conversation-list">{filtered.map((item) => <button key={item.id} className={selected?.id === item.id ? 'selected' : ''} onClick={() => open(item)}><div className="avatar">{(item.title || '?').slice(0,1)}</div><div><strong>{item.title || '未命名会话'}</strong><small>{item.subtitle || `${item.message_count ?? 0} 条消息`}</small></div><time>{item.archive_status}</time></button>)}</div></div>
      <div className="detail">{selected ? <><div className="detail-head"><div><h2>{selected.title}</h2><p>{messages.length} 条可见证据 · <Pill tone="green">本机归档</Pill></p></div></div><div className="message-stream">{messages.map((message) => <div className={`message ${message.direction || 'unknown'}`} key={message.id}><div className="message-meta"><span>{message.sender || (message.direction === 'outbound' ? '我方' : '对方')}</span><time>{message.sent_at || message.time_context || '时间未解析'}</time></div><p>{message.content}</p><small>证据 ID · {message.id}</small></div>)}</div><div className="draft-composer"><label><span>企微草稿</span><textarea rows={3} maxLength={5000} value={draft} onChange={(event) => setDraft(event.target.value)} placeholder={operations.draftInsertionEnabled ? "草稿只会填入当前目标会话，不会发送" : "请先在“设置与隐私”中完成一次授权"} disabled={!operations.draftInsertionEnabled || draftBusy} /></label>{requiresCurrentSelection && <div className="amber-banner slim"><span>!</span><div><strong>需要你确认同名会话</strong><p>请先在企业微信里手动打开正确的目标会话，保持选中，然后点击下方校验按钮。WCG 不会按姓名猜测。</p></div></div>}<div><small>{draft.length} / 5000 · 已有企微草稿不会被覆盖</small>{requiresCurrentSelection ? <button className="warning" disabled={!operations.draftInsertionEnabled || !draft.trim() || draftBusy} onClick={() => fillDraft(true)}>{draftBusy ? "正在校验当前会话…" : "校验当前企微会话并填入"}</button> : <button className="primary" disabled={!operations.draftInsertionEnabled || !draft.trim() || draftBusy} onClick={() => fillDraft(false)}>{draftBusy ? "正在校验并填入…" : "填入企微（不发送）"}</button>}</div></div></> : <Empty title="选择一个会话" body="右侧会显示消息证据、时间和稳定消息 ID。" />}</div>
    </div></>;
}

function MessagePackages() {
  const [data,setData]=useState<Json|null>(null);
  useEffect(()=>{api('/api/v1/message-packages?limit=100&includeLowValue=true').then(setData)},[]);
  if(!data)return<Loading/>;
  return <><PageTitle eyebrow="WCC 切段输出" title="待初筛消息包" description="按会话和上海时区切段，只做确定性清洗；进入处理流水线后先执行 ST 花名册白名单。" />
    <div className="amber-banner slim"><span>→</span><div><strong>先花名册门控，再轻量模型分流</strong><p>没有当前在册姓名或确认映射的片段直接归档；命中花名册后，模型只判断是否值得交给 ST，不提取业务字段。</p></div></div>
    <div className="batch-bar"><span>等待花名册白名单初筛</span><span>契约 {data.contractVersion} · 水位 {data.nextWatermark} · 返回 {data.packages.length} 包</span></div>
    <div className="package-list">{data.packages.map((item:Json)=><article className="card package-card" key={item.id}><div className="card-head"><div><span className="eyebrow">{item.conversation.title}</span><h2>{item.messages.length} 条消息 · {item.timeRange.start?.slice(0,16).replace('T',' ')||'时间未知'}</h2></div><Pill tone="neutral">待初筛</Pill></div><div className="package-meta"><code>{item.id}</code><span>{item.classification.classifier}</span><span>{item.completeness.archiveStatus}</span></div><details><summary>查看原文与消息 ID</summary><div className="package-messages">{item.messages.map((message:Json)=><div key={message.id}><span>{message.sender||message.direction||'未知'} · {message.sentAt||message.timeContext||'时间未知'}</span><p>{message.content}</p><code>{message.id}</code></div>)}</div></details></article>)}{!data.packages.length&&<Empty title="当前没有待初筛消息包" body="完成同步后，新增消息段会显示在这里。"/>}</div>
  </>;
}

type PipelineView = "screen" | "triage" | "align" | "history";

const pipelineStatusLabels: Record<string, string> = {
  pending_alignment: "待姓名对齐",
  ready_delivery: "等待发布",
  delivery_failed: "转交失败",
  other_review: "其他重要信息",
  needs_triage: "模型未判定",
  delivered: "已交付",
  handoff_published: "已发布到中转仓库",
  archived_only: "仅归档",
  retired_archived: "过去学生 · 停止追踪",
};

function HandoffPage({ notify }: { notify: (message: string) => void }) {
  const [data, setData] = useState<Json | null>(null);
  const [publishing, setPublishing] = useState(false);
  const [publishingId, setPublishingId] = useState<string | null>(null);
  const refresh = () => api("/api/v1/handoff").then(setData).catch((error) => notify(error.message));
  useEffect(() => { refresh(); }, []);
  const publish = async () => {
    setPublishing(true);
    try {
      const result = await api("/api/v1/handoff/publish", {
        method: "POST",
        body: JSON.stringify({ limit: 200 }),
      });
      notify(`已发布 ${result.published} 项${result.duplicates ? `，跳过重复 ${result.duplicates} 项` : ""}${result.failed ? `，失败 ${result.failed} 项` : ""}`);
      await refresh();
    } catch (error: any) {
      notify(error.message);
    } finally {
      setPublishing(false);
    }
  };
  const publishOne = async (id: string) => {
    setPublishingId(id);
    try {
      const result = await api(`/api/v1/handoff/publish/${encodeURIComponent(id)}`, {
        method: "POST",
        body: "{}",
      });
      notify(result.status === "duplicate" ? "已发布（重复跳过）" : "发布成功");
      await refresh();
    } catch (error: any) {
      notify(error.message);
    } finally {
      setPublishingId(null);
    }
  };
  const publishRevision = async (item: Json) => {
    const packageId = item.packageId;
    setPublishingId(packageId);
    try {
      await api(`/api/v1/handoff/revisions/${encodeURIComponent(packageId)}/publish`, {
        method: "POST",
        body: JSON.stringify({ evidenceFingerprint: item.evidenceFingerprint }),
      });
      notify(`修订 ${packageId} 已发布；原包和原回执保持不变`);
      await refresh();
    } catch (error: any) {
      notify(error.message);
    } finally {
      setPublishingId(null);
    }
  };
  const readyItems = data?.readyItems || [];
  const publishedItems = data?.packages || [];
  const revisionCandidates = data?.revisionCandidates || [];
  return <>
    <PageTitle
      eyebrow="离线转交"
      title="Student Track 中转仓库"
      description="WCC 只写入经过筛选的证据包；Student Track 可在 WCC 关闭后继续读取并写回安全回执。"
      action={<button className="primary" disabled={publishing || !readyItems.length} onClick={publish}>
        {publishing ? "正在发布…" : `发布全部待转交${readyItems.length ? `（${readyItems.length}）` : ""}`}
      </button>}
    />
    <div className="card table-card">
      <div className="card-head"><div><span className="eyebrow">共享目录</span><h2>待发布候选</h2></div><span className="muted">LLM 初筛后可直接发布到中转目录</span></div>
      <div className="contract-stats">
        <span><strong>{readyItems.length}</strong> 待发布</span>
        <span><strong>{publishedItems.length}</strong> 已落盘</span>
        <span><strong>v1</strong> 文件协议</span>
      </div>
      {readyItems.length > 0 && (
        <div className="table-wrap"><table><thead><tr><th>会话</th><th>消息</th><th>关联学生</th><th>判定理由</th><th></th></tr></thead><tbody>
          {readyItems.map((item: Json) => <tr key={item.id}>
            <td><strong>{item.conversationTitle}</strong><small>{item.id}</small></td>
            <td>{item.messageCount}</td>
            <td>{(item.students || []).map((s: Json) => s.name).join("、") || "—"}</td>
            <td>{(item.reasonCodes || []).slice(0, 2).map((code: string) => (
              <Pill key={code}>{reasonLabels[code] || code}</Pill>
            ))}</td>
            <td>
              <button className="secondary" disabled={publishingId === item.id} onClick={() => publishOne(item.id)}>
                {publishingId === item.id ? "发布中…" : "发布"}
              </button>
            </td>
          </tr>)}
        </tbody></table></div>
      )}
      {!readyItems.length && !publishedItems.length && (
        <Empty title="中转仓库为空" body="处理流水线完成初筛后，待发布候展会出现在这里。" />
      )}
    </div>
    {revisionCandidates.length > 0 && <div className="card table-card">
      <div className="card-head"><div><span className="eyebrow">受控纠错</span><h2>待确认修订</h2></div><Pill tone={data?.revisionCapabilityReady ? "green" : "amber"}>{data?.revisionCapabilityReady ? "ST 能力已确认" : "等待新鲜 ST 目录能力"}</Pill></div>
      <p className="muted">修订沿用 handoff v1，只使用 <code>.r2</code>、<code>.r3</code> 递增 ID。发布前会再次核对证据指纹；证据变化时必须重新确认。</p>
      <div className="table-wrap"><table><thead><tr><th>修订</th><th>来源</th><th>差异摘要</th><th>更新时间</th><th></th></tr></thead><tbody>
        {revisionCandidates.map((item: Json) => <tr key={item.packageId}>
          <td><strong>{item.packageId}</strong><small>handoff-evidence-v1</small></td>
          <td>{item.parentPackageId}</td>
          <td>消息 {item.diffSummary?.previousMessageCount ?? "—"} → {item.diffSummary?.currentMessageCount ?? "—"}{item.diffSummary?.classificationChanged ? "；分类有变化" : ""}{item.diffSummary?.timeRangeChanged ? "；时间范围有变化" : ""}</td>
          <td>{new Date(item.updatedAt).toLocaleString("zh-CN")}</td>
          <td><button className="secondary" disabled={!data?.revisionCapabilityReady || publishingId === item.packageId} onClick={() => publishRevision(item)}>{publishingId === item.packageId ? "发布中…" : "确认并发布"}</button></td>
        </tr>)}
      </tbody></table></div>
    </div>}
    {publishedItems.length > 0 && (
      <div className="card table-card">
        <div className="card-head"><div><span className="eyebrow">共享目录</span><h2>已发布证据包</h2></div><button className="secondary" onClick={refresh}>刷新回执</button></div>
        <p className="muted">目录由配置项 <code>WECOMCATCH_ST_EXCHANGE_ROOT</code> 指定。WCC 不移动、不覆盖、不删除已发布文件。</p>
        <div className="table-wrap"><table><thead><tr><th>会话</th><th>消息</th><th>ST 回执</th><th>发布时间</th></tr></thead><tbody>
          {publishedItems.map((item: Json) => <tr key={`${item.sourceId}-${item.packageId}`}>
            <td><strong>{item.conversationTitle}</strong><small>{item.packageId}</small></td>
            <td>{item.messageCount}</td>
            <td><Pill tone={item.receipt?.status === "accepted" || item.receipt?.status === "duplicate" ? "green" : item.receipt ? "amber" : "blue"}>
              {item.receipt?.status === "accepted" ? "已接收"
                : item.receipt?.status === "duplicate" ? "重复已跳过"
                  : item.receipt?.status === "rejected" ? "需人工处理"
                    : item.receipt?.status === "retryable_failure" ? "稍后重试"
                      : "等待 ST"}
            </Pill></td>
            <td>{item.producedAt ? new Date(item.producedAt).toLocaleString("zh-CN") : "—"}</td>
          </tr>)}
        </tbody></table></div>
      </div>
    )}
  </>;
}

const reasonLabels: Record<string, string> = {
  student_specific_fact: "学生具体信息",
  student_academic_update: "学习进展",
  student_attendance: "出勤与请假",
  student_assignment: "作业与任务",
  operational_notice: "运营通知",
  system_notice: "系统通知",
  advertising: "推广信息",
  generic_acknowledgement: "简单确认",
  empty_or_attachment: "无正文或附件",
  ambiguous_context: "上下文不足",
  name_not_in_directory: "姓名不在当前目录",
  past_student_archived: "过去学生已归档",
  past_message_without_current_student: "过期且无当前在库学生",
  not_in_current_roster: "未命中当前 ST 花名册，已直接归档",
};

function readableReasons(item: Json) {
  const reasons = (item.reasonCodes || []).map((reason: string) => {
    if (reason === "model_failed:ValueError") return "旧版姓名校验失败";
    if (reason === "model_failed:JSONDecodeError" || reason === "model_failed:invalid_json") return "模型返回了非法 JSON";
    if (reason === "model_failed:timeout") return "模型调用超时";
    if (reason === "model_failed:connection") return "无法连接模型服务";
    if (reason.startsWith("model_failed:http_")) return `模型服务 HTTP ${reason.slice(18)}`;
    if (reason === "model_failed:invalid_message_reference") return "模型引用了无效消息";
    if (reason === "model_failed:missing_evidence") return "模型没有返回证据消息";
    if (reason === "model_failed:invalid_output") return "模型输出未通过校验";
    if (reason.startsWith("model_failed")) return "模型调用失败";
    return reasonLabels[reason] || "模型语义判断";
  });
  return [...new Set(reasons)].slice(0, 3);
}

function formatDuration(seconds: number) {
  if (!Number.isFinite(seconds) || seconds <= 0) return "不到 1 分钟";
  if (seconds < 60) return `约 ${Math.ceil(seconds)} 秒`;
  const minutes = Math.ceil(seconds / 60);
  if (minutes < 60) return `约 ${minutes} 分钟`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return `约 ${hours} 小时${rest ? ` ${rest} 分钟` : ""}`;
}

function deliveryFailureHint(message: string, code = "") {
  const known: Record<string, string> = {
    auth_failed: "Student Track 集成凭据无效，请在设置中重新配置",
    directory_conflict: "学生身份已变化，需要重新对齐后再入库",
    invalid_batch: "这一项候选数据未通过校验，已单独隔离",
    evidence_mismatch: "这一项的模型证据与原始消息不一致，已单独隔离",
    package_conflict: "同一交接编号已存在不同证据包。为保护已交付内容，系统没有覆盖旧包；请先在 Student Track 检查原草案，如需使用当前证据请走更正包流程",
    revision_requires_confirmation: "这一项代表已发布证据的更正，需要先在中转仓库确认更正包",
    model_not_found: "Student Track 配置的模型不存在或不可用",
    model_output_invalid: "这一项的模型结果未通过校验，已单独隔离",
    service_unavailable: "Student Track 或模型服务暂时不可用",
    internal_error: "Student Track 返回了无法安全识别的错误",
  };
  if (known[code]) return known[code];
  if (message === "CSRF token rejected") {
    return "页面安全令牌已过期，请刷新页面后重试";
  }
  if (message === "Student Track candidate delivery failed") {
    return "无法连接 StudentTrack 或 ST 拒绝了候选数据，请确认 ST 正在运行并检查集成配置";
  }
  if (message === "Failed to fetch") {
    return "无法连接本机 WCC 服务，请确认服务仍在运行并刷新页面";
  }
  return message || "未知交付错误";
}

function Pipeline({
  notify,
  onActivityChange,
}: {
  notify: (x: string) => void;
  onActivityChange: (activity: Json | null) => void;
}) {
  const [items, setItems] = useState<Json[]>([]);
  const [directory, setDirectory] = useState<Json | null>(null);
  const [view, setView] = useState<PipelineView>("screen");
  const [historyStatus, setHistoryStatus] = useState("");
  const [alignments, setAlignments] = useState<Record<string, string>>({});
  const [remember, setRemember] = useState<Record<string, boolean>>({});
  const [running, setRunning] = useState(false);
  const [runProgress, setRunProgress] = useState<Json | null>(null);
  const [scanningQueue, setScanningQueue] = useState(false);
  const [screenProgress, setScreenProgress] = useState<Json | null>(null);
  const [pipelineStats, setPipelineStats] = useState<Json | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [retrying, setRetrying] = useState("");
  const [selectedRetries, setSelectedRetries] = useState<string[]>([]);
  const [retryProgress, setRetryProgress] = useState<Json | null>(null);
  const [archiveMonths, setArchiveMonths] = useState(6);
  const [continuousRun, setContinuousRun] = useState(
    () => localStorage.getItem("wcc-continuous-triage") === "true",
  );
  const [retiredData, setRetiredData] = useState<Json>({ items: [], archived: [] });
  const [archivingRetired, setArchivingRetired] = useState(false);
  const [rosterStatus, setRosterStatus] = useState<Json | null>(null);
  const [modelRouting, setModelRouting] = useState<Json | null>(null);
  const [scanningRoster, setScanningRoster] = useState(false);
  const [preferenceRecovery, setPreferenceRecovery] = useState<Json | null>(null);
  const [preferenceRecoveryConfirmation, setPreferenceRecoveryConfirmation] = useState("");
  const [recoveringPreferences, setRecoveringPreferences] = useState(false);
  const stopRequested = useRef(false);
  const screenStopRequested = useRef(false);

  useEffect(() => {
    localStorage.setItem("wcc-continuous-triage", String(continuousRun));
  }, [continuousRun]);
  useEffect(() => {
    if (scanningQueue) {
      onActivityChange({
        kind: "deterministic-screen",
        title: "正在确定性初筛",
        phase: screenProgress?.phase || "正在按花名册扫描归档",
        progress: null,
        etaSeconds: 0,
        startedAt: screenProgress?.startedAt,
        page: "pipeline",
      });
    } else if (running) {
      onActivityChange({
        kind: "llm-ingestion",
        title: "正在运行 LLM 筛选",
        phase: runProgress?.phase || "正在消费初筛队列",
        progress: Number(runProgress?.percent || 0),
        etaSeconds: Number(runProgress?.etaSeconds || 0),
        startedAt: runProgress?.startedAt,
        page: "pipeline",
      });
    } else {
      onActivityChange(null);
    }
  }, [
    scanningQueue,
    screenProgress?.phase,
    screenProgress?.startedAt,
    running,
    runProgress?.phase,
    runProgress?.percent,
    runProgress?.etaSeconds,
    runProgress?.startedAt,
    onActivityChange,
  ]);

  const refresh = () => Promise.all([
    api("/api/v1/triage"),
    api("/api/v1/directory"),
    api("/api/v1/triage/progress"),
    api(`/api/v1/triage/retired-eligibility?thresholdMonths=${archiveMonths}`),
    api("/api/v1/directory/refresh-status"),
    api("/api/v1/settings"),
  ]).then(([segments, roster, progress, retired, rosterRefresh, settings]) => {
    setItems(segments);
    setDirectory(roster);
    setPipelineStats(progress);
    setArchiveMonths(progress.archiveThresholdMonths || 6);
    setRetiredData(retired);
    setRosterStatus(rosterRefresh);
    const profiles = settings.modelProfiles || [];
    const primary = profiles.find((profile: Json) =>
      profile.id === settings.modelAssignments?.triageProfileId
    );
    const cloudFallback = profiles.find((profile: Json) =>
      profile.id !== primary?.id && profile.enabled !== false && profile.location === "cloud"
    );
    setModelRouting({ primary, cloudFallback });
    setHasMore((progress.pendingTriage || 0) > 0 || (progress.readyDelivery || 0) > 0 || (progress.gatePending || 0) > 0);
    return segments;
  }).catch((error) => {
    notify(error.message);
    return [];
  });

  useEffect(() => { refresh(); }, []);
  useEffect(() => {
    api(`/api/v1/triage/retired-eligibility?thresholdMonths=${archiveMonths}`)
      .then(setRetiredData)
      .catch((error) => notify(error.message));
  }, [archiveMonths]);

  const previewPreferenceRecovery = async () => {
    try {
      const result = await api("/api/v1/triage/preference-recovery");
      setPreferenceRecovery(result);
      notify(result.eligible
        ? `发现 ${result.eligible} 个可由明确提问与家长回复重建的反馈偏好证据对`
        : "没有发现可安全自动重筛的历史反馈偏好回复");
    } catch (error: any) {
      notify(error.message);
    }
  };

  const recoverPreferenceReplies = async () => {
    setRecoveringPreferences(true);
    try {
      const result = await api("/api/v1/triage/preference-recovery", {
        method: "POST",
        body: JSON.stringify({
          confirmation: preferenceRecoveryConfirmation,
          limit: 25,
        }),
      });
      setPreferenceRecovery((current: Json | null) => ({
        ...(current || {}),
        eligible: result.remaining,
      }));
      setPreferenceRecoveryConfirmation("");
      await refresh();
      notify(`已重筛 ${result.attempted} 项；${result.published} 项已发布到 ST 待教师复核，${result.unchanged || 0} 项仍保持归档，${result.failed} 项需人工处理`);
    } catch (error: any) {
      notify(error.message);
    } finally {
      setRecoveringPreferences(false);
    }
  };

  const counts = useMemo(() => items.reduce((result: Record<string, number>, item) => {
    result[item.status] = (result[item.status] || 0) + 1;
    return result;
  }, {}), [items]);
  const attentionCount = (counts.pending_alignment || 0) + (counts.needs_triage || 0) + (counts.delivery_failed || 0);
  const deliverableCount = counts.ready_delivery || 0;
  const ingestionCount = (counts.pending_triage || 0) + deliverableCount;
  const suggestedView: PipelineView = attentionCount ? "align" : ingestionCount ? "triage" : "screen";

  useEffect(() => {
    if (!items.length) return;
    setView((current) => current === "align" && !attentionCount ? suggestedView : current);
  }, [items.length, attentionCount, suggestedView]);

  const runDeterministicScreen = async () => {
    const scanStartedAt = new Date().toISOString();
    let page = 0;
    let queued = 0;
    let staleArchived = 0;
    let previousWatermark = -1;
    let scanComplete = false;

    setScanningQueue(true);
    setView("screen");
    screenStopRequested.current = false;
    setScreenProgress({
      phase: "正在按当前花名册扫描归档",
      page: 0,
      queued: 0,
      staleArchived: 0,
      complete: false,
      startedAt: scanStartedAt,
    });

    try {
      while (!screenStopRequested.current) {
        const result = await api("/api/v1/roster-gate/run", {
          method: "POST",
          body: "{}",
        });
        page += 1;
        queued += Number(result.gated || 0);
        staleArchived += Number(result.staleArchived || 0);
        const nextWatermark = Number(result.nextWatermark ?? previousWatermark);
        const hasNextPage = Boolean(result.hasMore);
        scanComplete = !hasNextPage;
        setScreenProgress({
          phase: scanComplete ? "确定性初筛已追平" : "已保存一页，继续扫描",
          page,
          queued,
          staleArchived,
          scopedConversations: Number(result.scopedConversations || 0),
          complete: scanComplete,
          startedAt: scanStartedAt,
        });
        if (scanComplete) break;
        if (nextWatermark <= previousWatermark) {
          throw new Error("扫描水位没有前进，已安全停止以避免重复循环");
        }
        previousWatermark = nextWatermark;
      }
      await refresh();
      if (screenStopRequested.current) {
        notify(`已在安全检查点停止扫描；本次建立 ${queued} 个待处理消息段`);
      } else {
        notify(`确定性初筛完成；本次建立 ${queued} 个待处理消息段${staleArchived ? `，归档 ${staleArchived} 个已失效消息段` : ""}`);
      }
    } catch (error: any) {
      setScreenProgress((old: Json) => ({
        ...old,
        phase: `已停止：${error.message}`,
        failed: true,
      }));
      notify(error.message);
    } finally {
      setScanningQueue(false);
    }
  };

  const runTriage = async () => {
    if (!modelRouting?.primary) {
      const message = "请先在「设置与隐私」保存并选定初筛模型，再开始 LLM 筛选";
      setRunProgress({ phase: message, failed: true });
      notify(message);
      return;
    }
    const runStartedAt = new Date().toISOString();
    const runContinuously = continuousRun;
    const llmChunkSize = 5;
    const deliveryChunkSize = 25;
    const batchLimit = runContinuously ? Number.POSITIVE_INFINITY : 100;
    const startedAt = Date.now();
    let operations = 0;
    let llmProcessed = 0;
    let pendingTriage = 0;
    let readyDelivery = 0;
    let enteredReview = 0;
    let noValue = 0;
    let deliveryFailed = 0;
    let needsAttention = 0;
    let archived = 0;
    let stoppedWithoutProgress = false;
    let deliveryFailureMessage = "";
    let publishProcessed = 0;
    let publishTarget = 0;

    setRunning(true);
    setView("triage");
    stopRequested.current = false;
    setRunProgress({
      completed: 0,
      target: 0,
      llmProcessed: 0,
      publishProcessed: 0,
      continuous: runContinuously,
      phase: "正在检查待入库队列",
      percent: 0,
      startedAt: runStartedAt,
    });

    try {
      let latestStats: Json = await api("/api/v1/triage/progress");
      pendingTriage = Number(latestStats.pendingTriage || 0);
      readyDelivery = Number(latestStats.readyDelivery || 0);
      const initialPending = pendingTriage;

      while (pendingTriage > 0 && operations < batchLimit && !stopRequested.current) {
        const remainingBatchCapacity = batchLimit - operations;
        const requestLimit = Math.min(llmChunkSize, pendingTriage, remainingBatchCapacity);
        setRunProgress((old: Json) => ({
          ...old,
          stage: "llm",
          completed: llmProcessed,
          target: initialPending,
          llmProcessed,
          publishProcessed,
          continuous: runContinuously,
          phase: `阶段 1/2：LLM 正在判断反馈价值（${requestLimit} 条）`,
          percent: initialPending ? Math.round((llmProcessed / initialPending) * 100) : 100,
          remaining: pendingTriage + readyDelivery,
          readyRemaining: readyDelivery,
        }));
        const result = await api("/api/v1/triage/run", {
          method: "POST",
          body: JSON.stringify({ limit: requestLimit }),
        });
        const processed = Number(result.processed || 0);
        operations += processed;
        llmProcessed += processed;
        pendingTriage = Number(result.remainingPending ?? Math.max(0, pendingTriage - processed));
        for (const segment of result.segments || []) {
          if (segment.status === "ready_delivery") {
            readyDelivery += 1;
          } else {
            if (segment.status === "needs_triage" || segment.status === "pending_alignment") {
              needsAttention += 1;
            } else if (segment.status === "archived_only" || segment.status === "retired_archived") {
              noValue += 1;
              archived += 1;
            } else {
              archived += 1;
            }
          }
        }
        const secondsPerItem = llmProcessed
          ? (Date.now() - startedAt) / 1000 / llmProcessed
          : Number(latestStats.baselineSecondsPerItem || 3);
        const remaining = pendingTriage + readyDelivery;
        setRunProgress({
          stage: "llm",
          completed: llmProcessed,
          target: initialPending,
          llmProcessed,
          publishProcessed,
          continuous: runContinuously,
          phase: pendingTriage ? "阶段 1/2：LLM 判断结果已保存，继续消费队列" : "阶段 1/2：LLM 判断完成",
          percent: initialPending ? Math.min(100, Math.round((llmProcessed / initialPending) * 100)) : 100,
          remaining,
          readyRemaining: readyDelivery,
          enteredReview,
          noValue,
          deliveryFailed,
          needsAttention,
          archived,
          etaSeconds: pendingTriage * secondsPerItem,
          secondsPerItem,
          startedAt: runStartedAt,
        });
        setHasMore(pendingTriage > 0 || readyDelivery > 0);
        if (!processed) {
          stoppedWithoutProgress = true;
          break;
        }
      }

      if (!stopRequested.current && !stoppedWithoutProgress && pendingTriage === 0) {
        latestStats = await api("/api/v1/triage/progress");
        readyDelivery = Number(latestStats.readyDelivery || readyDelivery);
        publishTarget = readyDelivery;
        while (readyDelivery > 0 && operations < batchLimit && !stopRequested.current) {
          const remainingBatchCapacity = batchLimit - operations;
          const requestLimit = Math.min(deliveryChunkSize, readyDelivery, remainingBatchCapacity);
          setRunProgress((old: Json) => ({
            ...old,
            stage: "publish",
            completed: publishProcessed,
            target: publishTarget,
            llmProcessed,
            publishProcessed,
            continuous: runContinuously,
            phase: `阶段 2/2：正在批量发布中转包（${requestLimit} 条）`,
            percent: publishTarget ? Math.round((publishProcessed / publishTarget) * 100) : 0,
            remaining: pendingTriage + readyDelivery,
            readyRemaining: readyDelivery,
          }));
          const result = await api("/api/v1/handoff/publish", {
            method: "POST",
            body: JSON.stringify({ limit: requestLimit }),
          });
          const attempted = Number(
            result.attempted ?? Number(result.published || 0) + Number(result.duplicates || 0) + Number(result.failed || 0),
          );
          operations += attempted;
          publishProcessed += attempted;
          enteredReview += Number(result.published || 0) + Number(result.duplicates || 0);
          deliveryFailed += Number(result.failed || 0);
          readyDelivery = Number(result.remainingReady ?? Math.max(0, readyDelivery - attempted));
          if (result.blockedRevisions) {
            needsAttention += Number(result.blockedRevisions);
          }
          const secondsPerItem = publishProcessed
            ? (Date.now() - startedAt) / 1000 / publishProcessed
            : Number(latestStats.baselineSecondsPerItem || 3);
          setRunProgress({
            stage: "publish",
            completed: publishProcessed,
            target: publishTarget,
            llmProcessed,
            publishProcessed,
            continuous: runContinuously,
            phase: result.blockedRevisions && !attempted
              ? "阶段 2/2：存在需要人工确认的更正包，已安全停止"
              : readyDelivery ? "阶段 2/2：已保存发布结果，继续处理中转队列" : "阶段 2/2：中转发布完成",
            percent: publishTarget ? Math.min(100, Math.round((publishProcessed / publishTarget) * 100)) : 100,
            remaining: pendingTriage + readyDelivery,
            readyRemaining: readyDelivery,
            enteredReview,
            noValue,
            deliveryFailed,
            needsAttention,
            archived,
            etaSeconds: readyDelivery * secondsPerItem,
            secondsPerItem,
            startedAt: runStartedAt,
          });
          if (!attempted) {
            stoppedWithoutProgress = true;
            if (result.blockedRevisions) {
              deliveryFailureMessage = "存在需要人工确认的更正包";
            }
            break;
          }
        }
      }
      const latest = await refresh();
      const unresolved = latest.filter((item: Json) =>
        item.status === "pending_alignment" || item.status === "needs_triage" || item.status === "delivery_failed"
      ).length;
      if (deliveryFailureMessage) {
        notify(`中转仓库发布失败，已立即停止；剩余队列完整保留。${deliveryFailureMessage}`);
      } else if (stopRequested.current) {
        notify(`已在安全检查点停止；本次判断 ${llmProcessed} 项，发布 ${enteredReview} 项`);
      } else if (stoppedWithoutProgress) {
        notify(`流水线在无法继续推进的位置停止；本次判断 ${llmProcessed} 项，发布 ${enteredReview} 项`);
      } else {
        notify(`LLM 筛选完成：判断 ${llmProcessed} 项，${enteredReview} 项已发布到中转仓库，${noValue} 项无需长期保留${deliveryFailed ? `，${deliveryFailed} 项发布失败` : ""}`);
      }
      if (unresolved && !deliveryFailureMessage) setView("align");
    } catch (error: any) {
      setRunProgress((old: Json) => ({ ...old, phase: `已停止：${error.message}`, failed: true }));
      notify(error.message);
    } finally {
      setRunning(false);
    }
  };

  const align = async (item: Json) => {
    const studentId = alignments[item.id];
    if (!studentId || !directory?.version) return notify("请先选择学生");
    try {
      const aligned = await api(`/api/v1/triage/${encodeURIComponent(item.id)}/align`, {
        method: "POST",
        body: JSON.stringify({
          studentIds: [studentId],
          snapshotVersion: directory.version,
          rememberSource: Boolean(remember[item.id]),
          identityKind: "conversation",
        }),
      });
      if (aligned.status === "ready_delivery") {
        const delivered = await api(`/api/v1/handoff/publish/${encodeURIComponent(item.id)}`, {
          method: "POST",
          body: "{}",
        });
        notify(delivered.status === "duplicate"
          ? "姓名已确认；该证据包已存在于中转仓库"
          : "姓名已确认并发布到中转仓库");
      } else {
        notify(remember[item.id] ? "已确认姓名并记住这个私聊会话" : "当前消息段已完成姓名对齐");
      }
      refresh();
    } catch (error: any) {
      notify(error.message);
    }
  };

  const retryTriage = async (item: Json) => {
    setRetrying(item.id);
    try {
      let result = await api(`/api/v1/triage/${encodeURIComponent(item.id)}/retry`, {
        method: "POST",
        body: "{}",
      });
      if (result.status === "ready_delivery") {
        const delivered = await api(`/api/v1/handoff/publish/${encodeURIComponent(item.id)}`, {
          method: "POST",
          body: "{}",
        });
        result = { ...result, delivered };
      }
      await refresh();
      notify(result.status === "needs_triage"
        ? "模型仍无法稳定判定，项目继续安全保留"
        : result.delivered?.status === "duplicate"
          ? "重新判断完成；中转仓库中已有相同证据包"
          : result.delivered
            ? "重新判断完成，已发布到中转仓库"
            : `重新判断完成：${pipelineStatusLabels[result.status] || result.status}`);
    } catch (error: any) {
      notify(error.message);
    } finally {
      setRetrying("");
    }
  };

  const retryDelivery = async (item: Json) => {
    setRetrying(item.id);
    try {
      const delivered = await api(`/api/v1/handoff/publish/${encodeURIComponent(item.id)}`, {
        method: "POST",
        body: "{}",
      });
      await refresh();
      notify(delivered.status === "duplicate"
        ? "中转仓库已有相同证据包"
        : "已重新发布到中转仓库");
    } catch (error: any) {
      await refresh();
      notify(deliveryFailureHint(error.message, error.code));
    } finally {
      setRetrying("");
    }
  };

  const retrySelected = async () => {
    if (!selectedRetries.length) return notify("请先勾选要重新运行 LLM 入库的项目");
    const selected = items.filter((item) => selectedRetries.includes(item.id)).slice(0, 50);
    setRetryProgress({ completed: 0, total: selected.length, resolved: 0, failed: 0 });
    let resolved = 0;
    let failed = 0;
    for (let index = 0; index < selected.length; index += 1) {
      try {
        const result = await api(`/api/v1/triage/${encodeURIComponent(selected[index].id)}/retry`, {
          method: "POST",
          body: "{}",
        });
        if (result.status === "ready_delivery") {
          await api(`/api/v1/handoff/publish/${encodeURIComponent(selected[index].id)}`, {
            method: "POST",
            body: "{}",
          });
          resolved += 1;
        } else if (result.status !== "needs_triage") {
          resolved += 1;
        }
      } catch {
        failed += 1;
      }
      setRetryProgress({ completed: index + 1, total: selected.length, resolved, failed });
    }
    setSelectedRetries([]);
    await refresh();
    notify(`批量重试完成：${resolved} 项已完成判断或发布到中转仓库${failed ? `，${failed} 项调用失败` : ""}`);
  };

  const archiveEligibleRetired = async () => {
    const eligible = (retiredData.items || []).filter((item: Json) => item.eligible);
    if (!eligible.length) return notify("当前没有同时满足时间和目录条件的过去学生");
    setArchivingRetired(true);
    try {
      const result = await api("/api/v1/triage/archive-retired", {
        method: "POST",
        body: JSON.stringify({
          studentNames: eligible.map((item: Json) => item.studentName),
          thresholdMonths: archiveMonths,
        }),
      });
      await refresh();
      notify(`已归档 ${result.archivedNames} 名过去学生；历史原文仍保留`);
    } catch (error: any) {
      notify(error.message);
    } finally {
      setArchivingRetired(false);
    }
  };

  const changeArchiveMonths = async (months: number) => {
    try {
      await api("/api/v1/triage/archive-policy", {
        method: "POST",
        body: JSON.stringify({ thresholdMonths: months }),
      });
      setArchiveMonths(months);
      setPipelineStats((old: Json) => old ? { ...old, archiveThresholdMonths: months } : old);
      notify(`旧消息程序初筛阈值已改为 ${months} 个月`);
    } catch (error: any) {
      notify(error.message);
    }
  };

  const scanRoster = async () => {
    setScanningRoster(true);
    try {
      const result = await api("/api/v1/directory/refresh", {
        method: "POST",
        body: "{}",
      });
      await refresh();
      notify(`花名册扫描完成：${result.studentCount} 名在册学生，新增 ${result.newStudentCount} 名，生成 ${result.suggestionsCreated || 0} 条绑定建议${result.automaticBindingsCreated ? `，自动绑定 ${result.automaticBindingsCreated} 条` : ""}`);
    } catch (error: any) {
      notify(error.message);
    } finally {
      setScanningRoster(false);
    }
  };

  const acceptRosterSuggestion = async (suggestion: Json) => {
    try {
      await api(`/api/v1/directory/binding-suggestions/${encodeURIComponent(suggestion.id)}/accept`, {
        method: "POST",
        body: "{}",
      });
      await refresh();
      notify(`已将“${suggestion.conversationTitle}”绑定到 ${suggestion.studentName}`);
    } catch (error: any) {
      notify(error.message);
    }
  };

  const visibleItems = useMemo(() => {
    if (view === "align") {
      return items.filter((item) =>
        item.status === "pending_alignment" || item.status === "needs_triage" || item.status === "delivery_failed"
      );
    }
    if (view === "history") {
      return historyStatus ? items.filter((item) => item.status === historyStatus) : items;
    }
    return [];
  }, [items, view, historyStatus]);

  const viewTitle = view === "screen" ? "确定性初筛"
    : view === "align" ? "需要你确认"
      : view === "history" ? "全部处理记录" : "LLM 入库";
  const viewHelp = view === "align"
    ? "这里只显示无法自动完成的项目。姓名、模型或单条交付失败都在这里单独处理，不会堵住自动队列。"
      : view === "history"
        ? "历史记录用于追溯，不要求逐项操作。"
        : view === "screen"
          ? "不调用 LLM，只用当前花名册、已确认映射和消息水位建立完整待处理队列。缺漏只提示，不阻塞后续。"
          : "本地 LLM 判断反馈价值后，发布 handoff 文件供 StudentTrack 显式扫描；WCC 不调用 ST 业务接口。";
  const rosterCache = rosterStatus?.cache || directory?.cache || { state: "missing" };
  const rosterBlocksNewQueue = rosterCache.state === "missing" || rosterCache.state === "expired";

  return <>
    <PageTitle
      eyebrow="工作台"
      title="三层消息入库流水线"
      description="先一次性建立完整队列，再让 LLM 连续入库，最后只处理少量例外；每层都可单独停止和恢复。"
      action={<Pill tone={attentionCount ? "amber" : ingestionCount ? "green" : "blue"}>
        {attentionCount ? `建议先处理 ${attentionCount} 个待确认项`
          : ingestionCount ? `下一步：LLM 入库 ${ingestionCount} 项`
            : "下一步：确定性扫描"}
      </Pill>}
    />

    <section className="pipeline-actions">
      <button className={`pipeline-action ${view === "screen" ? "active" : ""}`} onClick={() => setView("screen")}>
        <span className="pipeline-action-number">01</span>
        <div className="pipeline-action-icon">⌁</div>
        <div><strong>确定性初筛</strong><p>按花名册一次性扫描归档，不调用任何模型。</p></div>
        <span className="pipeline-action-count">{screenProgress?.complete ? "完整队列已建立" : pipelineStats ? `${pipelineStats.gatePending || 0} 个可能新增` : "等待检查"}</span>
        <b>{view === "screen" ? "正在查看" : "打开"} →</b>
      </button>
      <button className={`pipeline-action ${view === "triage" ? "active" : ""}`} onClick={() => setView("triage")}>
        <span className="pipeline-action-number">02</span>
        <div className="pipeline-action-icon green">⇥</div>
        <div><strong>LLM 筛选</strong><p>判断反馈价值，并自动发布到本地中转仓库。</p></div>
        <span className="pipeline-action-count">{ingestionCount} 待筛选或发布</span>
        <b>{view === "triage" ? "正在查看" : "打开"} →</b>
      </button>
      <button className={`pipeline-action ${view === "align" ? "active" : ""}`} onClick={() => setView("align")}>
        <span className="pipeline-action-number">03</span>
        <div className="pipeline-action-icon amber">◎</div>
        <div><strong>人工处理例外</strong><p>只处理重名、无法匹配或模型未能判定的内容。</p></div>
        <span className={`pipeline-action-count ${attentionCount ? "attention" : ""}`}>{attentionCount} 待处理</span>
        <b>{view === "align" ? "正在查看" : "打开"} →</b>
      </button>
    </section>

    <section className="pipeline-workspace card">
      <div className="pipeline-workspace-head">
        <div><span className="eyebrow">{view === suggestedView ? "推荐下一步" : "独立步骤"}</span><h2>{viewTitle}</h2><p>{viewHelp}</p></div>
        <button className="text-button" onClick={() => setView(view === "history" ? suggestedView : "history")}>
          {view === "history" ? "返回推荐步骤" : "查看全部记录"}
        </button>
      </div>

      {view === "screen" && <div className="roster-gate">
        <div>
          <span className="eyebrow">Student Track 白名单</span>
          <h3>先确认本次扫描使用哪份花名册</h3>
          <p>这里只更新 StudentTrack 花名册快照，不扫描聊天消息。名单准确后，再在下方建立完整初筛队列。</p>
        </div>
        <div className="roster-gate-stats">
          <span><small>当前花名册</small><strong>{rosterStatus?.studentCount || directory?.students?.length || 0}</strong></span>
          <span><small>待确认建议</small><strong>{rosterStatus?.pendingSuggestionCount || 0}</strong></span>
          <span><small>最近扫描</small><strong>{rosterStatus?.lastSuccessfulAt ? new Date(rosterStatus.lastSuccessfulAt).toLocaleString() : "尚未扫描"}</strong></span>
        </div>
        <button className="secondary" disabled={scanningRoster || scanningQueue || running} onClick={scanRoster}>{scanningRoster ? "正在读取 ST 花名册…" : "更新花名册"}</button>
        {rosterCache.state === "stale" && <div className="inline-note warning-note">花名册快照已超过 24 小时，建议更新；已有队列仍可继续处理。</div>}
        {rosterCache.state === "expired" && <div className="inline-note warning-note">花名册快照已超过 7 天，更新前不能建立新队列；已有队列仍可筛选和发布。</div>}
        {rosterCache.state === "missing" && <div className="inline-note warning-note">尚无有效花名册快照，请先配置只读接口并更新花名册。</div>}
        {rosterStatus?.lastError && <div className="inline-note warning-note">上次手动更新失败：{rosterStatus.lastError}；最后一份有效快照未被覆盖。</div>}
        {(rosterStatus?.suggestions || []).filter((item: Json) => item.status === "pending").slice(0, 10).map((suggestion: Json) =>
          <div className="roster-suggestion" key={suggestion.id}>
            <div><strong>{suggestion.conversationTitle}</strong><p>历史归档身份与新增学生“{suggestion.studentName} · {suggestion.studentBusinessId}”精确同名</p></div>
            <button className="warning" onClick={() => acceptRosterSuggestion(suggestion)}>确认绑定</button>
          </div>
        )}
      </div>}

      {view === "screen" && <div className="triage-runner deterministic-screen-runner">
        <div className="runner-copy">
          <span className="runner-kicker">零模型调用 · 完整建队列</span>
          <h3>{scanningQueue ? "正在确定性扫描" : screenProgress?.phase || "准备建立完整初筛队列"}</h3>
          <p>系统沿消息水位逐页扫描，只保留当前花名册姓名或已确认会话映射命中的内容。扫描与 LLM 完全分离，队列会先完整建立，之后再决定何时启动入库。</p>
          <div className="button-row">
            <button className="primary" disabled={scanningQueue || running || scanningRoster || rosterBlocksNewQueue} onClick={runDeterministicScreen}>
              {screenProgress?.complete ? "再次扫描新增消息" : "开始确定性初筛"}
            </button>
            {scanningQueue && <button className="warning" onClick={() => { screenStopRequested.current = true; }}>完成当前页后停止</button>}
          </div>
        </div>
        <div className={`runner-progress ${scanningQueue ? "scanning" : ""} ${screenProgress?.failed ? "failed" : ""}`}>
          <div className="triage-stat-grid">
            <span><small>扫描页数</small><strong>{screenProgress?.page || 0}</strong></span>
            <span><small>本次入队</small><strong>{screenProgress?.queued || 0}</strong></span>
            <span><small>当前待入库</small><strong>{pipelineStats?.pendingTriage ?? "—"}</strong></span>
            <span><small>扫描范围</small><strong className="eta">{screenProgress?.scopedConversations ? `${screenProgress.scopedConversations} 个会话` : "当前花名册"}</strong></span>
          </div>
          <div className="runner-progress-top"><strong>{screenProgress?.phase || "等待启动"}</strong><span>{scanningQueue ? "扫描中" : screenProgress?.complete ? "100%" : "0%"}</span></div>
          <div className="progress large"><i style={{ width: scanningQueue ? "34%" : screenProgress?.complete ? "100%" : "0%" }} /></div>
          <div className="runner-progress-meta"><span>每页完成后保存水位，可安全停止</span><span>{screenProgress?.staleArchived ? `同步归档 ${screenProgress.staleArchived} 个失效段` : "不会调用 LLM 或写入 ST"}</span></div>
        </div>
      </div>}

      {view === "triage" && <div className="triage-runner">
        <div className="runner-copy">
          <span className="runner-kicker">{continuousRun ? "持续入库已开启" : "单批最多处理 100 个消息段"}</span>
          <h3>{running ? "正在运行 LLM 入库" : runProgress ? runProgress.phase : "准备消费已建立的初筛队列"}</h3>
          <p>本地 LLM 先判断内容是否对课后反馈有用；有用内容随后自动交给 ST 做证据化提取，并停在教师待复核池。这里不会扫描新消息，也不会生成正式学生记录。</p>
          {modelRouting?.cloudFallback && <div className="amber-banner slim">
            <span>!</span>
            <div>
              <strong>本机模型失败时可能使用云端备用模型</strong>
              <p>{modelRouting.primary?.name || "主模型"} 无法完成结构化判断时，本次消息段最多交给 {modelRouting.cloudFallback.name || "云端备用模型"} 一次；调用去向会写入安全日志。</p>
            </div>
          </div>}
          <label className={`continuous-run-option ${continuousRun ? "enabled" : ""}`}>
            <input
              type="checkbox"
              checked={continuousRun}
              disabled={running}
              onChange={(event) => setContinuousRun(event.target.checked)}
            />
            <span><strong>持续筛选与发布</strong><small>开启后连续消费完整队列，直到清空或你主动停止。</small></span>
          </label>
          <div className="button-row">
            <button className="primary" disabled={running || scanningQueue || !ingestionCount} onClick={runTriage}>
              {continuousRun ? "开始持续筛选" : hasMore || ingestionCount ? "继续下一批" : "当前没有待处理内容"}
            </button>
            {running && <button className="warning" onClick={() => { stopRequested.current = true; }}>完成当前小批后停止</button>}
          </div>
        </div>
        <div className={`runner-progress ${runProgress?.failed ? "failed" : ""}`}>
          <div className="triage-stat-grid">
            <span><small>发布到中转仓库</small><strong>{runProgress?.enteredReview ?? 0}</strong></span>
            <span><small>无需长期保留</small><strong>{runProgress?.noValue ?? 0}</strong></span>
            <span><small>剩余待处理</small><strong>{runProgress?.remaining ?? ingestionCount}</strong></span>
            <span><small>预计时间</small><strong className="eta">{formatDuration(runProgress?.etaSeconds ?? ((pipelineStats?.pendingTriage || 0) * (pipelineStats?.baselineSecondsPerItem || 3)))}</strong></span>
          </div>
          <div className="runner-progress-top"><strong>{runProgress?.phase || "等待启动"}</strong><span>{runProgress?.percent ?? 0}%</span></div>
          <div className="progress large"><i style={{ width: `${runProgress?.percent ?? 0}%` }} /></div>
          <div className="runner-progress-meta"><span>{runProgress?.stage === "publish" ? "本阶段中转发布" : "本阶段 LLM 判断"} <b>{runProgress?.completed || 0}</b> / {runProgress?.target || ingestionCount || 0} · 模型已判断 {runProgress?.llmProcessed || 0} · 已发布 {runProgress?.enteredReview || 0}</span><span>{runProgress?.deliveryFailed ? `发布失败 ${runProgress.deliveryFailed} 项` : runProgress?.needsAttention ? `待人工 ${runProgress.needsAttention} 项` : runProgress?.secondsPerItem ? `平均 ${runProgress.secondsPerItem.toFixed(1)} 秒/项` : "启动后按实测速率更新"}</span></div>
        </div>
      </div>}

      {view === "triage" && <div className="amber-banner slim">
        <span>↻</span>
        <div>
          <strong>历史反馈偏好恢复</strong>
          <p>只读预检曾被旧规则归档或被分段遗漏、且能唯一匹配当前学生的“老师明确提问 → 家长直接回复”证据对。确认后会重新调用筛选模型并发布中转包；关键词证据门禁会排除收悉、复制模板和转谈其他事项，Student Track 仍只生成待教师复核候选，不会直接改写反馈偏好。</p>
          <div className="button-row">
            <button className="secondary" disabled={running || recoveringPreferences} onClick={previewPreferenceRecovery}>只读预检历史回复</button>
            {preferenceRecovery && <span className="inline-note">归档池 {preferenceRecovery.archived || 0} 项 · 直接回复 {preferenceRecovery.directEligible || 0} 项 · 问答证据对 {preferenceRecovery.questionAnswerEligible || 0} 项 · 可安全重筛 {preferenceRecovery.eligible || 0} 项</span>}
          </div>
          {Boolean(preferenceRecovery?.eligible) && <div className="button-row">
            <input
              aria-label="历史反馈偏好恢复确认词"
              value={preferenceRecoveryConfirmation}
              onChange={(event) => setPreferenceRecoveryConfirmation(event.target.value)}
              placeholder="输入 REPROCESS_EXPLICIT_PREFERENCES"
            />
            <button
              className="warning"
              disabled={running || recoveringPreferences || preferenceRecoveryConfirmation !== "REPROCESS_EXPLICIT_PREFERENCES"}
              onClick={recoverPreferenceReplies}
            >
              {recoveringPreferences ? "正在重筛与发布…" : "确认重筛最多 25 项"}
            </button>
          </div>}
        </div>
      </div>}

      {view === "align" && visibleItems.some((item) => item.status === "needs_triage") && <div className="queue-toolbar">
        <label><input type="checkbox" checked={selectedRetries.length > 0 && selectedRetries.length === Math.min(50, visibleItems.filter((item) => item.status === "needs_triage").length)} onChange={() => setSelectedRetries(selectedRetries.length ? [] : visibleItems.filter((item) => item.status === "needs_triage").slice(0, 50).map((item) => item.id))} />已选 {selectedRetries.length} / 50 个待重试项</label>
        <div className="queue-toolbar-actions">
          {retryProgress && <span>重试 {retryProgress.completed}/{retryProgress.total} · 已重新分类 {retryProgress.resolved}{retryProgress.failed ? ` · 调用失败 ${retryProgress.failed}` : ""}</span>}
          <button className="warning" disabled={!selectedRetries.length || Boolean(retryProgress && retryProgress.completed < retryProgress.total)} onClick={retrySelected}>批量重新运行入库</button>
        </div>
      </div>}

      {view === "align" && <div className="retired-policy">
        <div>
          <span className="eyebrow">过去学生清理</span>
          <h3>归档已停止追踪的学生</h3>
          <p>只处理“最后一次相关对话早于阈值”且“姓名不在当前 Student Track 目录”的身份。历史消息保留，之后同名内容自动归档。</p>
        </div>
        <label>程序初筛与停止追踪阈值<select value={archiveMonths} onChange={(event) => changeArchiveMonths(Number(event.target.value))}><option value={6}>6 个月未联系</option><option value={3}>3 个月未联系</option></select></label>
        <div className="retired-policy-stats">
          <span><strong>{(retiredData.items || []).filter((item: Json) => item.eligible).length}</strong> 符合条件</span>
          <span><strong>{(retiredData.archived || []).length}</strong> 已停止追踪</span>
        </div>
        <button className="warning" disabled={archivingRetired || !(retiredData.items || []).some((item: Json) => item.eligible)} onClick={archiveEligibleRetired}>{archivingRetired ? "正在归档…" : "统一归档符合条件的学生"}</button>
        {(retiredData.items || []).some((item: Json) => item.eligible) && <div className="retired-preview">将归档：{(retiredData.items || []).filter((item: Json) => item.eligible).slice(0, 16).map((item: Json) => `${item.studentName}（最后 ${new Date(item.lastMessageAt).toLocaleDateString()}）`).join("、")}{(retiredData.items || []).filter((item: Json) => item.eligible).length > 16 ? "…" : ""}</div>}
      </div>}

      {view === "history" && <div className="queue-toolbar">
        <label>状态<select value={historyStatus} onChange={(event) => setHistoryStatus(event.target.value)}><option value="">全部记录</option>{Object.entries(pipelineStatusLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
        <span>{visibleItems.length} 个消息段</span>
      </div>}

      {(view === "align" || view === "history") && <div className="pipeline-queue">
        {visibleItems.map((item) => {
          const retrySelected = selectedRetries.includes(item.id);
          const reasons = readableReasons(item);
          return <article className={`pipeline-item ${retrySelected ? "selected" : ""}`} key={item.id}>
            {view === "align" && item.status === "needs_triage" && <input type="checkbox" checked={retrySelected} onChange={() => setSelectedRetries((old) => old.includes(item.id) ? old.filter((id) => id !== item.id) : old.length < 50 ? [...old, item.id] : old)} />}
            <div className="pipeline-item-main">
              <div className="review-meta">
                <Pill tone={item.status === "ready_delivery" ? "green" : item.status === "pending_alignment" || item.status === "needs_triage" || item.status === "delivery_failed" ? "amber" : "blue"}>{pipelineStatusLabels[item.status] || item.status}</Pill>
                <strong>{item.conversationTitle || "未命名会话"}</strong>
                <span>{item.messageIds.length} 条消息</span>
                <span>{item.semesterId ? "已建议学期" : "课次与学期由 ST 复核"}</span>
              </div>
              <p className="pipeline-item-reason">{reasons.join(" · ") || "没有附加判断依据"}</p>
              <div className="review-meta">{item.students?.map((student: Json) => <Pill tone="green" key={student.id}>{student.name} · {student.studentId}</Pill>)}</div>
              {item.unmatchedStudentNames?.length > 0 && <div className="review-meta unmatched-names"><span>未入库姓名</span>{item.unmatchedStudentNames.map((name: string) => <Pill tone="amber" key={name}>{name}</Pill>)}</div>}
              {item.status === "pending_alignment" && <div className="pipeline-align">
                <select value={alignments[item.id] || ""} onChange={(event) => setAlignments({ ...alignments, [item.id]: event.target.value })}>
                  <option value="">选择唯一学生…</option>
                  {directory?.students?.map((student: Json) => <option key={student.id} value={student.id}>{student.name} · {student.studentId}</option>)}
                </select>
                <label><input type="checkbox" checked={Boolean(remember[item.id])} onChange={(event) => setRemember({ ...remember, [item.id]: event.target.checked })} />记住这个私聊会话</label>
                <button className="secondary" onClick={() => align(item)}>确认姓名</button>
              </div>}
              {item.status === "needs_triage" && <div className="retry-row">
                <div className="inline-note">模型未能稳定判定，这项已安全保留且不会交付。可以只重试这一项，不影响其他结果。</div>
                <button className="warning" disabled={retrying === item.id} onClick={() => retryTriage(item)}>{retrying === item.id ? "重新判断并入库中…" : "重新运行这一项"}</button>
              </div>}
              {item.status === "delivery_failed" && <div className="retry-row">
                <div className="inline-note">
                  {deliveryFailureHint("", item.delivery?.errorCode)}
                  {item.delivery?.attemptCount ? ` · 已尝试 ${item.delivery.attemptCount} 次` : ""}
                </div>
                <button className="warning" disabled={retrying === item.id} onClick={() => retryDelivery(item)}>
                  {retrying === item.id ? "重新入库中…" : "仅重试这一项"}
                </button>
              </div>}
            </div>
          </article>;
        })}
        {!visibleItems.length && <Empty
          title={view === "align" ? "没有需要人工确认的项目" : "没有符合条件的记录"}
          body={view === "align" ? "姓名明确且模型可判定的消息会自动进入本地中转仓库。" : "尝试切换状态筛选。"}
        />}
      </div>}
    </section>
  </>;
}

function Summaries({ notify }: { notify: (x: string) => void }) {
  const [targets,setTargets]=useState<Json[]>([]); const [settings,setSettings]=useState<Json>({}); const [selected,setSelected]=useState<string[]>([]); const [query,setQuery]=useState(''); const [scope,setScope]=useState('feedback_only'); const [fromDate,setFromDate]=useState(''); const [toDate,setToDate]=useState(''); const [force,setForce]=useState(false); const [ack,setAck]=useState(false); const [plan,setPlan]=useState<Json|null>(null); const [task,setTask]=useState<Json|null>(null); const [scopeOptions,setScopeOptions]=useState<Json[]>([]);
  const refresh=()=>Promise.all([api(`/api/v1/summaries/targets?limit=500&scope=${encodeURIComponent(scope)}`),api('/api/v1/settings'),api('/api/v1/overview')]).then(([t,s,o])=>{setTargets(t.items||t);setScopeOptions(t.validScopes||[]);setSettings({...s.model,keychainConfigured:s.keychainConfigured,authenticationRequired:s.modelAuthenticationRequired});const running=(o.tasks||[]).find((x:Json)=>x.command==='summarize-batch'&&x.status==='running');if(running)setTask(running)});
  useEffect(()=>{refresh();const source=new EventSource('/api/v1/events');source.addEventListener('task',(event)=>{const next=JSON.parse((event as MessageEvent).data);if(next.command==='summarize-batch'){setTask(next);if(next.status!=='running')refresh()}});return()=>source.close()},[scope]);
  const filtered=targets.filter(item=>{const hay=`${item.conversationTitle} ${item.subtitle||''}`.toLowerCase();const day=(item.lastMessageAt||'').slice(0,10);return hay.includes(query.toLowerCase())&&(scope==='all'||item.newMessageCount>0||item.inScope)&&(!fromDate||day>=fromDate)&&(!toDate||day<=toDate)});
  const visibleTargets=filtered.slice(0,100);
  const toggle=(id:string)=>setSelected(old=>old.includes(id)?old.filter(x=>x!==id):old.length>=50?(notify('每批最多 50 个会话'),old):[...old,id]);
  const selectVisible=()=>setSelected(filtered.slice(0,50).map(x=>x.conversationId));
  const preview=async()=>{if(!selected.length)return notify('请先选择会话');try{setPlan(await api('/api/v1/summaries/plan',{method:'POST',body:JSON.stringify({conversationIds:selected,force,startDate:fromDate})}))}catch(e:any){notify(e.message)}};
  const start=async()=>{if(!selected.length)return notify('请先选择会话');if(!settings.cloudModelEnabled)return notify('请先在设置中启用模型');if(settings.authenticationRequired&&!settings.keychainConfigured)return notify('远端模型需要先配置 Keychain 密钥');if(!ack)return notify('请确认本批消息正文的数据边界');try{const next=await api('/api/v1/summaries/batch',{method:'POST',body:JSON.stringify({conversationIds:selected,force,startDate:fromDate,acknowledgeExternalData:ack})});setTask(next);notify(`已启动 ${selected.length} 个会话的增量摘要`)}catch(e:any){notify(e.message)}};
  const retryFailures=()=>{const ids=(task?.failures||[]).map((x:Json)=>x.conversationId).slice(0,50);setSelected(ids);setPlan(null);notify(`已重新选择 ${ids.length} 个失败会话`)};
  const selectedMessages=targets.filter(x=>selected.includes(x.conversationId)).reduce((sum,x)=>sum+(x.newMessageCount||0),0);
  const scopeLabels: Record<string, string> = { feedback_only: "仅反馈相关", important: "全部重要内容", all: "完整会话" };
  return <><PageTitle eyebrow="附加工具 · 不进入交付契约" title="批量增量摘要" description="可选地按会话水位摘要新增消息；它不参与候选消息包筛选，也不承担 StudentTrack 业务提取。" action={<div className="button-row"><button className="secondary" onClick={preview}>影响预览</button><button className="warning" disabled={task?.status==='running'} onClick={start}>{task?.status==='running'?'摘要运行中…':'启动所选摘要'}</button></div>} />
    <div className="amber-banner"><span>!</span><div><strong>批量模型调用</strong><p>正文只在你启动后发送到已配置服务。失败策略为继续处理其余会话；每批最多 50 个会话，可单独重试失败项。</p></div></div>
    <div className="summary-layout"><section className="card summary-picker"><div className="summary-filters"><div className="search"><span>⌕</span><input placeholder="搜索会话" value={query} onChange={e=>setQuery(e.target.value)}/></div><label className="inline-scope">有效消息池<select value={scope} onChange={e=>setScope(e.target.value)}>{(scopeOptions.length?scopeOptions:['feedback_only','important','all']).map((option:any)=><option key={option} value={option}>{scopeLabels[option] || option}</option>)}</select></label><input type="date" value={fromDate} onChange={e=>{setFromDate(e.target.value);setPlan(null)}} title="首次摘要起始日期；同时过滤会话"/><input type="date" value={toDate} onChange={e=>setToDate(e.target.value)} title="会话筛选结束日期"/></div><div className="batch-bar"><label><input type="checkbox" checked={filtered.length>0&&selected.length===Math.min(filtered.length,50)} onChange={()=>selected.length?setSelected([]):selectVisible()}/> 已选 {selected.length} / 50</label><span>显示 {visibleTargets.length} / {filtered.length} 个结果 · {selectedMessages} 条待处理消息 · 数据范围 {scopeLabels[scope] || scope}</span></div><div className="summary-targets">{visibleTargets.map(item=><label className={`summary-target ${selected.includes(item.conversationId)?'selected':''}`} key={item.conversationId}><input type="checkbox" checked={selected.includes(item.conversationId)} onChange={()=>toggle(item.conversationId)}/><div><strong>{item.conversationTitle||'未命名会话'}</strong><p>{item.summary?.summary||item.subtitle||'尚无摘要'}</p><small>{item.messageCount} 条归档消息 · 水位 {item.watermarkSequence} · {item.lastMessageAt||'时间未知'}{item.decision?` · ${item.decision}`:''}</small></div><Pill tone={item.newMessageCount?'amber':'green'}>{item.newMessageCount?`${item.newMessageCount} 条新增`:'已追平'}</Pill></label>)}{!filtered.length&&<Empty title="没有符合条件的会话" body={`当前数据范围为「${scopeLabels[scope] || scope}」，调整范围或日期筛选条件。`}/>}</div></section>
      <aside className="card summary-impact"><div className="card-head"><div><span className="eyebrow">调用影响</span><h2>本批计划</h2></div><Pill tone={settings.cloudModelEnabled?'amber':'neutral'}>{settings.cloudModelEnabled?'模型已启用':'模型关闭'}</Pill></div>{plan?<><div className="contract-stats"><span><strong>{plan.conversationCount}</strong> 会话</span><span><strong>{plan.items.reduce((n:number,x:Json)=>n+x.pendingMessageCount,0)}</strong> 消息</span><span><strong>{plan.estimatedModelCalls}</strong> 预计调用</span></div><div className="plan-items">{plan.items.map((x:Json)=><div key={x.conversationId}><span>{x.conversationTitle}</span><strong>{x.pendingMessageCount} 条 · {x.estimatedModelCalls} 次{x.invalidationReason?' · 重建':''}</strong></div>)}</div></>:<Empty title="尚未预览" body="先选择会话，再检查消息数量、重建状态和预计模型调用量。"/>}<label className="check-row"><input type="checkbox" checked={force} onChange={e=>{setForce(e.target.checked);setPlan(null)}}/><div><strong>强制从头重建</strong><p>忽略当前水位并创建新摘要版本；高影响操作。</p></div></label><label className="check-row"><input type="checkbox" checked={ack} onChange={e=>setAck(e.target.checked)}/><div><strong>确认外部数据边界</strong><p>本批所选消息正文可能发送到已配置的模型服务。</p></div></label>{task&&<div className="summary-task"><div><strong>{task.phase}</strong><span>{task.progress}%</span></div><div className="progress"><i style={{width:`${task.progress}%`}}/></div><p>完成 {task.completedCount||0} · 失败 {task.failedCount||0} · 其余继续</p>{task.failures?.length>0&&<button className="warning full" onClick={retryFailures}>重新选择失败项</button>}</div>}</aside></div>
  </>;
}

function Reports({notify}:{notify:(x:string)=>void}) {
  const today=new Date().toLocaleDateString('sv-SE'); const [periodType,setPeriodType]=useState('daily'); const [anchorDate,setAnchorDate]=useState(today); const [items,setItems]=useState<Json[]>([]); const [selected,setSelected]=useState<Json|null>(null); const [scope,setScope]=useState('feedback_only'); const [scopeOptions,setScopeOptions]=useState<Json[]>([]);
  const refresh=()=>api('/api/v1/reports').then((data)=>{setItems(data);setSelected((old:Json|null)=>old?data.find((x:Json)=>x.id===old.id)||data[0]||null:data[0]||null)});useEffect(()=>{refresh()},[]);
  const generate=async()=>{try{const report=await api(`/api/v1/reports?scope=${encodeURIComponent(scope)}`,{method:'POST',body:JSON.stringify({periodType,anchorDate})});setSelected(report);await refresh();notify(`${periodType==='daily'?'日报':'周报'}已生成，未发生额外模型调用`)}catch(e:any){notify(e.message)}};
  const exportReport=async()=>{if(!selected)return;try{const result=await api(`/api/v1/reports/${encodeURIComponent(selected.id)}/export`,{method:'POST',body:'{}'});notify(`已导出：${result.markdownPath}`)}catch(e:any){notify(e.message)}};
  const scopeLabels: Record<string, string> = { feedback_only: "仅反馈相关", important: "全部重要内容", all: "完整会话" };
  return <><PageTitle eyebrow="附加工具 · 确定性聚合" title="日报与周报" description="从可选增量摘要聚合，不额外调用模型，也不进入候选消息包或 StudentTrack 业务链。" action={<button className="primary" onClick={generate}>生成报表</button>}/><div className="report-controls card"><label>周期<select value={periodType} onChange={e=>setPeriodType(e.target.value)}><option value="daily">日报</option><option value="weekly">周报（周一开始）</option></select></label><label>锚点日期<input type="date" value={anchorDate} onChange={e=>setAnchorDate(e.target.value)}/></label><label>有效消息池<select value={scope} onChange={e=>setScope(e.target.value)}>{(scopeOptions.length?scopeOptions:['feedback_only','important','all']).map((option:any)=><option key={option} value={option}>{scopeLabels[option] || option}</option>)}</select></label><div><strong>数据口径</strong><p>只纳入消息时间落在周期内、且属于「{scopeLabels[scope] || scope}」的增量摘要版本。</p></div></div><div className="report-layout"><section className="card report-list"><div className="card-head"><div><span className="eyebrow">历史报表</span><h2>{items.length} 份</h2></div></div>{items.map(item=><button className={selected?.id===item.id?'selected':''} key={item.id} onClick={()=>setSelected(item)}><div><strong>{item.title}</strong><small>{item.summaryIds.length} 个摘要版本 · {item.scope ? scopeLabels[item.scope] || item.scope : '反馈相关'} · {new Date(item.createdAt).toLocaleString()}</small></div><Pill tone="blue">{item.periodType==='daily'?'日报':'周报'}</Pill></button>)}{!items.length&&<Empty title="还没有报表" body="先完成至少一轮增量摘要，再生成日报或周报。"/>}</section><section className="card report-preview"><div className="card-head"><div><span className="eyebrow">Markdown 预览</span><h2>{selected?.title||'选择报表'}</h2></div><button className="secondary" disabled={!selected} onClick={exportReport}>导出 Markdown + JSON</button></div>{selected?<pre>{selected.contentMarkdown}</pre>:<Empty title="没有可预览内容" body="左侧选择或生成一份报表。"/>}</section></div></>;
}

function ExceptionsPage({ notify }: { notify: (x: string) => void }) {
  const [data, setData] = useState<Json | null>(null);
  const [activeCategory, setActiveCategory] = useState<string>("needs_human");
  const [activeScope, setActiveScope] = useState<string>("active");
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const [busy, setBusy] = useState<string>("");

  const refresh = (category = activeCategory, scope = activeScope) => {
    return api(`/api/v1/exceptions?category=${encodeURIComponent(category)}&scope=${encodeURIComponent(scope)}&limit=200`)
      .then(setData)
      .catch((error) => notify(error.message));
  };
  useEffect(() => { refresh(activeCategory, activeScope); }, [activeCategory, activeScope]);

  const counts = data?.counts || {};
  const items = data?.items || [];
  const labels = data?.labels || {};
  const filtered = items.filter((item: Json) => {
    const hay = `${item.title || ""} ${item.conversationId || ""} ${(item.students || []).map((s: Json) => s.name).join(" ")}`.toLowerCase();
    return hay.includes(query.toLowerCase());
  });

  const toggle = (id: string) => setSelected((old) => old.includes(id) ? old.filter((x) => x !== id) : old.length < 200 ? [...old, id] : (notify("单批最多 200 项"), old));
  const selectVisible = () => setSelected(filtered.slice(0, 200).map((x: Json) => x.id));
  const clearSelection = () => setSelected([]);

  const call = (path: string, ids: string[], body: Json = {}) => {
    const target = ids.length === 1 ? `/api/v1/exceptions/${encodeURIComponent(ids[0])}/${path}` : `/api/v1/exceptions/${path}`;
    const method = ids.length === 1 ? "POST" : "POST";
    const payload = ids.length === 1 ? body : { ...body, segmentIds: ids };
    return api(target, { method, body: JSON.stringify(payload) });
  };

  const runAction = async (action: string) => {
    if (!selected.length) return notify("请先勾选要处理的项目");
    setBusy(action);
    try {
      await call(action, selected);
      notify(`已对 ${selected.length} 项执行「${action}」`);
      setSelected([]);
      await refresh();
    } catch (error: any) {
      notify(error.message);
    } finally {
      setBusy("");
    }
  };

  const runOne = async (id: string, action: string) => {
    setBusy(`${action}:${id}`);
    try {
      await call(action, [id]);
      await refresh();
    } catch (error: any) {
      notify(error.message);
    } finally {
      setBusy("");
    }
  };

  const categoryKeys: string[] = ["needs_human", "retryable", "trash", "system_blocking"];
  const scopeLabels: Record<string, string> = { active: "处理中", trashed: "已归档", deferred: "已暂缓", all: "全部" };
  const isTrashScope = activeScope === "trashed";
  const isDeferredScope = activeScope === "deferred";

  return <>
    <PageTitle
      eyebrow="v0.3.0 异常处理"
      title="异常中心"
      description="把确定性初筛、LLM 筛选和中转发布三类失败统一成四个分类。所有动作都可撤销；归档不会删除原始消息。"
    />
    <div className="exception-toolbar card">
      <div className="exception-categories">
        {categoryKeys.map((key) => (
          <button
            key={key}
            className={`exception-category ${activeCategory === key ? "active" : ""} ${key}`}
            onClick={() => { setActiveCategory(key); setSelected([]); }}
          >
            <span className="exception-category-count">{counts[key] || 0}</span>
            <strong>{labels[key] || key}</strong>
            <small>{data && activeCategory === key ? "当前分类" : "切换查看"}</small>
          </button>
        ))}
      </div>
      <div className="exception-toolbar-row">
        <div className="search"><span>⌕</span><input placeholder="搜索会话、学生或 conversation id" value={query} onChange={(event) => setQuery(event.target.value)} /></div>
        <label className="inline-scope">可见范围
          <select value={activeScope} onChange={(event) => { setActiveScope(event.target.value); setSelected([]); }}>
            {Object.entries(scopeLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
        </label>
        <div className="exception-actions">
          {activeCategory === "needs_human" && <>
            <button className="secondary" disabled={!selected.length || !!busy} onClick={() => runAction("defer")}>暂缓所选</button>
            <button className="warning" disabled={!selected.length || !!busy} onClick={() => runAction("trash")}>归档到垃圾桶</button>
          </>}
          {activeCategory === "retryable" && <>
            <button className="secondary" disabled={!selected.length || !!busy} onClick={() => runAction("defer")}>暂缓所选</button>
            <button className="warning" disabled={!selected.length || !!busy} onClick={() => runAction("trash")}>归档到垃圾桶</button>
          </>}
          {activeCategory === "trash" && <>
            <button className="primary" disabled={!selected.length || !!busy} onClick={() => runAction("restore")}>撤销归档</button>
          </>}
          {activeCategory === "system_blocking" && <>
            <button className="secondary" disabled={!selected.length || !!busy} onClick={() => runAction("defer")}>暂缓所选</button>
          </>}
          {isDeferredScope && <button className="primary" disabled={!selected.length || !!busy} onClick={() => runAction("resume")}>恢复所选</button>}
          {isTrashScope && <button className="primary" disabled={!selected.length || !!busy} onClick={() => runAction("restore")}>恢复所选</button>}
        </div>
      </div>
    </div>
    <div className="batch-bar">
      <label>
        <input
          type="checkbox"
          checked={filtered.length > 0 && selected.length === Math.min(200, filtered.length)}
          onChange={() => selected.length ? clearSelection() : selectVisible()}
        />
        已选 {selected.length} / {Math.min(200, filtered.length)}
      </label>
      <span>共 {data?.total ?? 0} 项 · 数据范围 {scopeLabels[activeScope] || activeScope}{busy ? ` · 正在执行 ${busy.split(":")[0]} …` : ""}</span>
    </div>
    {filtered.length ? <div className="exception-list">{filtered.map((item: Json) => {
      const isDeferred = Boolean(item.deferredAt);
      const isTrashed = Boolean(item.trashedAt);
      return <article className={`exception-item ${selected.includes(item.id) ? "selected" : ""} ${item.category}`} key={item.id}>
        <input type="checkbox" checked={selected.includes(item.id)} onChange={() => toggle(item.id)} />
        <div className="exception-item-main">
          <div className="exception-item-head">
            <Pill tone={item.category === "needs_human" ? "amber" : item.category === "retryable" ? "blue" : item.category === "trash" ? "neutral" : "amber"}>
              {labels[item.category] || item.category}
            </Pill>
            <strong>{item.title || "未命名会话"}</strong>
            <span>·</span>
            <span>{item.stage || "人工处理例外"}</span>
            {isTrashed && <Pill tone="neutral">已归档 {item.trashedAt ? new Date(item.trashedAt).toLocaleString() : ""}</Pill>}
            {isDeferred && <Pill tone="amber">已暂缓 {item.deferredAt ? new Date(item.deferredAt).toLocaleString() : ""}</Pill>}
            <span className="exception-item-error">{item.errorCode || ""}</span>
          </div>
          <p className="exception-item-action">{item.recommendedAction}</p>
          <div className="exception-item-meta">
            <span>{(item.students || []).map((s: Json) => s.name).join("、") || "无关联学生"}</span>
            {(item.unmatchedStudentNames || []).map((name: string) => <Pill tone="amber" key={name}>未入库：{name}</Pill>)}
            <span>{item.messageCount || 0} 条消息</span>
            <small>更新 {item.updatedAt ? new Date(item.updatedAt).toLocaleString() : "—"}</small>
          </div>
          {(item.reasonCodes || []).length > 0 && <div className="exception-item-reasons">{(item.reasonCodes || []).slice(0, 4).map((code: string) => <Pill key={code}>{code}</Pill>)}</div>}
        </div>
        <div className="exception-item-actions">
          {!isTrashed && <button className="secondary" disabled={!!busy} onClick={() => runOne(item.id, isDeferred ? "resume" : "defer")}>{isDeferred ? "恢复" : "暂缓"}</button>}
          {!isTrashed && <button className="warning" disabled={!!busy} onClick={() => runOne(item.id, "trash")}>归档到垃圾桶</button>}
          {isTrashed && <button className="primary" disabled={!!busy} onClick={() => runOne(item.id, "restore")}>撤销归档</button>}
        </div>
      </article>;
    })}</div> : <Empty title="当前没有需要处理的项目" body={activeCategory === "needs_human" ? "所有需要人工确认的内容都已处理完成。" : activeCategory === "retryable" ? "没有暂时性失败；可稍后再看。" : activeCategory === "trash" ? "垃圾桶是空的。" : "系统运行正常，没有阻塞性故障。"} />}
  </>;
}

function ToolsDiagnostics({ notify, onNavigate, onPipelineActivity }: { notify: (x: string) => void; onNavigate: (page: string) => void; onPipelineActivity: (activity: Json | null) => void }) {
  const [view, setView] = useState<"overview" | "packages" | "pipeline">("pipeline");
  return <>
    <PageTitle eyebrow={view === "pipeline" ? "核心工作流" : "高级诊断"} title={view === "pipeline" ? "处理流水线" : "候选消息包与诊断"} description={view === "pipeline" ? "按花名册建立初筛队列，再用 LLM 判断反馈价值并发布到 Student Track 本地中转仓库。" : "候选消息包与运行概览只用于排查；日常处理请回到处理流水线。"} />
    <div className="tools-tabs card">
      <button className={`tools-tab ${view === "pipeline" ? "active" : ""}`} onClick={() => setView("pipeline")}>
        <strong>处理流水线</strong><small>日常主工作流</small>
      </button>
      <button className={`tools-tab ${view === "packages" ? "active" : ""}`} onClick={() => setView("packages")}>
        <strong>候选消息包</strong><small>等待花名册门控的原始消息段</small>
      </button>
      <button className={`tools-tab ${view === "overview" ? "active" : ""}`} onClick={() => setView("overview")}>
        <strong>运行概览</strong><small>仅排查时查看</small>
      </button>
    </div>
    {view === "overview" && <div className="tools-overview card">
      <div className="card-head"><div><span className="eyebrow">何时来这</span><h2>大多数工作流不需要进入这里</h2></div></div>
      <ul>
        <li><b>遇到需要逐条排查的失败：</b>先到「异常中心」批量暂缓或归档；只有当某条特别卡住需要查看完整流水线状态时再打开「处理流水线」。</li>
        <li><b>想看原始消息段：</b>使用「候选消息包」按会话和上海时区浏览；这里只做确定性清洗，不进入下游交付。</li>
        <li><b>回到主工作流：</b>打开左侧「处理流水线」继续初筛、LLM 筛选与本地交付。</li>
      </ul>
      <div className="tools-overview-actions">
        <button className="secondary" onClick={() => onNavigate("exceptions")}>打开异常中心 →</button>
        <button className="secondary" onClick={() => setView("packages")}>查看候选消息包 →</button>
        <button className="secondary" onClick={() => setView("pipeline")}>查看处理流水线 →</button>
      </div>
    </div>}
    {view === "packages" && <div className="card"><MessagePackages /></div>}
    {view === "pipeline" && <div className="card pipeline-card-host"><Pipeline notify={notify} onActivityChange={onPipelineActivity} /></div>}
  </>;
}

function Settings({ notify, onNavigate }: { notify: (x: string) => void; onNavigate: (page: string) => void }) {
  const [data,setData]=useState<Json|null>(null); const [apiKey,setApiKey]=useState(''); const [profileKey,setProfileKey]=useState(''); const [integrationToken,setIntegrationToken]=useState(''); const [deleteConfirmation,setDeleteConfirmation]=useState(''); const [draftAcknowledged,setDraftAcknowledged]=useState(false); const [profile,setProfile]=useState<Json>({id:'triage-local',name:'轻量初筛',baseUrl:'http://127.0.0.1:1234/v1',model:'',location:'local',enabled:true,timeoutSeconds:60,reasoningEffort:'none'}); useEffect(()=>{api('/api/v1/settings').then(setData)},[]); if(!data)return<Loading/>; const model=data.model; const privacy=data.privacy; const policy=data.conversationPolicy; const studentTrack=data.studentTrack; const rosterPolicy=data.rosterPolicy; const operations=data.operations||{};
  const change=(group:string,key:string,value:any)=>setData({...data,[group]:{...data[group],[key]:value}}); const save=async()=>{try{await api('/api/v1/settings',{method:'POST',body:JSON.stringify({...model,...privacy})});if(apiKey){await api('/api/v1/settings/model-key',{method:'POST',body:JSON.stringify({apiKey})});setApiKey('');setData({...data,keychainConfigured:true})}notify('设置已保存在 WCC 本机数据库')}catch(e:any){notify(e.message)}};
  const exportPrivate=async()=>{try{const result=await api('/api/v1/privacy/export',{method:'POST',body:'{}'});notify(`WCC 数据已导出：${result.path}`)}catch(e:any){notify(e.message)}};
  const deletePrivate=async()=>{try{const result=await api('/api/v1/privacy/data',{method:'DELETE',body:JSON.stringify({confirmation:deleteConfirmation})});setDeleteConfirmation('');notify(`已删除 ${result.deleted.candidates} 条候选、${result.deleted.summaries} 个摘要版本和 ${result.deleted.reports} 份报表；归档和 Student Track 未变更`)}catch(e:any){notify(e.message)}};
  const saveProfile=async()=>{try{const saved=await api('/api/v1/settings/model-profiles',{method:'POST',body:JSON.stringify({...profile,apiKey:profileKey})});const profiles=[...(data.modelProfiles||[]).filter((x:Json)=>x.id!==saved.id),saved];await api('/api/v1/settings/model-assignments',{method:'POST',body:JSON.stringify({...(data.modelAssignments||{}),triageProfileId:saved.id})});setData({...data,modelProfiles:profiles,modelAssignments:{...(data.modelAssignments||{}),triageProfileId:saved.id}});setProfileKey('');notify('初筛模型配置已保存；本机服务可以不填 API 密钥')}catch(e:any){notify(e.message)}};
  const savePolicy=async()=>{try{const saved=await api('/api/v1/settings/conversation-policy',{method:'POST',body:JSON.stringify(policy)});setData({...data,conversationPolicy:{enabled:saved.enabled,mode:saved.mode,allowConversationIds:saved.allow_conversation_ids,denyConversationIds:saved.deny_conversation_ids,includeTitlePatterns:saved.include_title_patterns,excludeTitlePatterns:saved.exclude_title_patterns,excludeSubtitlePatterns:saved.exclude_subtitle_patterns}});notify('会话范围将在下次扫描前生效')}catch(e:any){notify(e.message)}};
  const saveStudentTrack=async()=>{try{const saved=await api('/api/v1/settings/student-track',{method:'POST',body:JSON.stringify({...studentTrack,token:integrationToken})});setData({...data,studentTrack:saved});setIntegrationToken('');notify('StudentTrack 只读花名册接口已配置')}catch(e:any){notify(e.message)}};
  const saveRosterPolicy=async()=>{try{const saved=await api('/api/v1/settings/roster-policy',{method:'POST',body:JSON.stringify(rosterPolicy)});setData({...data,rosterPolicy:saved});notify('花名册白名单策略已保存')}catch(e:any){notify(e.message)}};
  const saveOperations=async(enabled:boolean)=>{if(enabled&&!operations.draftAuthorizedAt&&!draftAcknowledged)return notify('请先确认草稿操作边界');try{const saved=await api('/api/v1/settings/operations',{method:'POST',body:JSON.stringify({enabled,acknowledgeNoSendBoundary:draftAcknowledged})});setData({...data,operations:saved});setDraftAcknowledged(false);notify(enabled?'草稿操作已授权；以后填入草稿不再逐次确认':'草稿操作已停用')}catch(e:any){notify(e.message)}};
  const lines=(value:string[])=>value.join('\n'); const parseLines=(value:string)=>value.split('\n').map(x=>x.trim()).filter(Boolean);
  return <><PageTitle eyebrow="本机配置" title="设置与隐私" description="WCC 独立管理路径、保留策略与模型边界；密钥不进入配置导出。" action={<div className="button-row"><button className="secondary" onClick={() => onNavigate("tools")}>打开高级诊断</button><button className="primary" onClick={save}>保存设置</button></div>} />
    <div className="settings-grid"><section className="card settings-card"><div className="card-head"><div><span className="eyebrow">附加工具模型</span><h2>OpenAI-compatible</h2></div><label className="switch"><input type="checkbox" checked={model.cloudModelEnabled} onChange={e=>change('model','cloudModelEnabled',e.target.checked)}/><i/></label></div>{model.cloudModelEnabled&&<div className="amber-banner slim"><span>!</span><div><strong>数据可能离开本机</strong><p>摘要所选消息正文可能发送到配置的模型服务；核心候选消息包生成不依赖该模型。</p></div></div>}<label>服务地址<input value={model.baseUrl} onChange={e=>change('model','baseUrl',e.target.value)} placeholder="https://example.com/v1" /></label><label>模型名称<input value={model.model} onChange={e=>change('model','model',e.target.value)} placeholder="保持空白则不启用" /></label><label>推理模式<select value={model.reasoningEffort||'none'} onChange={e=>change('model','reasoningEffort',e.target.value)}><option value="none">关闭（初筛推荐）</option><option value="auto">由模型决定</option><option value="low">低</option><option value="medium">中</option><option value="high">高</option></select></label><label>API 密钥<input type="password" autoComplete="new-password" value={apiKey} onChange={e=>setApiKey(e.target.value)} placeholder={data.keychainConfigured?'已存入 Keychain；留空保持不变':'本机无鉴权服务可留空'} /></label><div className="keychain-row"><div><strong>macOS Keychain</strong><p>远端模型必须配置密钥；本机回环地址允许无密钥</p></div><Pill tone={data.keychainConfigured?'green':'neutral'}>{data.keychainConfigured?'已配置':'本机免密'}</Pill></div></section>
      <section className="card settings-card"><div className="card-head"><div><span className="eyebrow">主链模型</span><h2>多个 LLM 配置</h2></div><Pill tone="blue">{data.modelProfiles?.length||0} 个</Pill></div><label>配置 ID<input value={profile.id} onChange={e=>setProfile({...profile,id:e.target.value})}/></label><label>显示名称<input value={profile.name} onChange={e=>setProfile({...profile,name:e.target.value})}/></label><label>服务地址<input value={profile.baseUrl} onChange={e=>setProfile({...profile,baseUrl:e.target.value})}/></label><label>模型名称<input value={profile.model} onChange={e=>setProfile({...profile,model:e.target.value})}/></label><label>运行位置<select value={profile.location} onChange={e=>setProfile({...profile,location:e.target.value})}><option value="local">本机模型</option><option value="cloud">云端模型</option></select></label><label>推理模式<select value={profile.reasoningEffort||'none'} onChange={e=>setProfile({...profile,reasoningEffort:e.target.value})}><option value="none">关闭（初筛推荐）</option><option value="auto">由模型决定</option><option value="low">低</option><option value="medium">中</option><option value="high">高</option></select></label><label>独立 API 密钥<input type="password" value={profileKey} onChange={e=>setProfileKey(e.target.value)} placeholder={profile.location==='local'?'本机无鉴权服务可留空':'仅进入该配置的 Keychain 项'}/></label><button className="primary" onClick={saveProfile}>保存并设为初筛模型</button>{(data.modelProfiles||[]).map((item:Json)=><div className="keychain-row" key={item.id}><div><strong>{item.name}</strong><p>{item.model} · {item.location==='local'?'本机':'云端'} · 推理{item.reasoningEffort==='none'?'关闭':item.reasoningEffort||'自动'}</p></div><Pill tone={data.modelAssignments?.triageProfileId===item.id?'green':'neutral'}>{data.modelAssignments?.triageProfileId===item.id?'初筛使用':'已保存'}</Pill></div>)}</section>
      <section className="card settings-card"><div className="card-head"><div><span className="eyebrow">扫描提速</span><h2>会话黑白名单</h2></div><button className="secondary" onClick={savePolicy}>保存范围</button></div><label className="check-row"><input type="checkbox" checked={policy.enabled} onChange={e=>setData({...data,conversationPolicy:{...policy,enabled:e.target.checked}})}/><div><strong>启用会话范围控制</strong><p>在打开会话和滚动消息前过滤。</p></div></label><label>模式<select value={policy.mode} onChange={e=>setData({...data,conversationPolicy:{...policy,mode:e.target.value}})}><option value="all_except_denylist">全部采集，排除黑名单</option><option value="allowlist_only">仅采集白名单</option></select></label><label>白名单会话 ID（每行一个）<textarea rows={4} value={lines(policy.allowConversationIds)} onChange={e=>setData({...data,conversationPolicy:{...policy,allowConversationIds:parseLines(e.target.value)}})}/></label><label>黑名单会话 ID（每行一个）<textarea rows={4} value={lines(policy.denyConversationIds)} onChange={e=>setData({...data,conversationPolicy:{...policy,denyConversationIds:parseLines(e.target.value)}})}/></label><label>标题排除正则（每行一个）<textarea rows={3} value={lines(policy.excludeTitlePatterns)} onChange={e=>setData({...data,conversationPolicy:{...policy,excludeTitlePatterns:parseLines(e.target.value)}})}/></label></section>
      <section className="card settings-card"><div className="card-head"><div><span className="eyebrow">唯一在线耦合</span><h2>ST 只读花名册 API</h2></div><Pill tone={studentTrack.enabled&&studentTrack.tokenConfigured?'green':'neutral'}>{studentTrack.enabled&&studentTrack.tokenConfigured?'已配置':'未配置'}</Pill></div><label className="check-row"><input type="checkbox" checked={studentTrack.enabled} onChange={e=>setData({...data,studentTrack:{...studentTrack,enabled:e.target.checked}})}/><div><strong>允许手动更新花名册</strong><p>只有点击“更新花名册”时访问 ST；业务交付始终只走 handoff 文件。</p></div></label><label>本机地址<input value={studentTrack.baseUrl} onChange={e=>setData({...data,studentTrack:{...studentTrack,baseUrl:e.target.value}})}/></label><label>只读目录 Token<input type="password" value={integrationToken} onChange={e=>setIntegrationToken(e.target.value)} placeholder={studentTrack.tokenConfigured?'已存入 Keychain；留空保持':'与 ST 的 WECOMCATCH_API_TOKEN 一致'}/></label><button className="primary" onClick={saveStudentTrack}>保存只读花名册接口</button></section>
      <section className="card settings-card"><div className="card-head"><div><span className="eyebrow">处理范围</span><h2>ST 花名册白名单</h2></div><button className="secondary" onClick={saveRosterPolicy}>保存策略</button></div><label className="check-row"><input type="checkbox" checked={rosterPolicy.enabled} onChange={e=>setData({...data,rosterPolicy:{...rosterPolicy,enabled:e.target.checked}})}/><div><strong>启用花名册门控</strong><p>快照超过 24 小时提示更新；超过 7 天仅阻止建立新队列，已有队列不受影响。</p></div></label><label>历史身份重新出现时<select value={rosterPolicy.bindingMode} onChange={e=>setData({...data,rosterPolicy:{...rosterPolicy,bindingMode:e.target.value}})}><option value="suggest">生成建议，人工确认（推荐）</option><option value="auto_exact">唯一姓名且会话标题精确命中时自动绑定</option></select><small>重名永远不会自动绑定；自动绑定只写 WCC 本地映射。</small></label></section>
      <section className="card settings-card"><div className="card-head"><div><span className="eyebrow">企微操作 · 第一阶段</span><h2>草稿填入授权</h2></div><Pill tone={operations.draftInsertionEnabled?'amber':'neutral'}>{operations.draftInsertionEnabled?'已启用':'未启用'}</Pill></div><div className="amber-banner slim"><span>!</span><div><strong>一次授权，之后不逐次确认</strong><p>WCG 可以切换到已校验会话并写入空白输入框；不会点击发送、模拟回车或覆盖已有草稿。</p></div></div>{!operations.draftAuthorizedAt&&<label className="check-row"><input type="checkbox" checked={draftAcknowledged} onChange={e=>setDraftAcknowledged(e.target.checked)}/><div><strong>我确认启用 draft-fill-v1</strong><p>这次授权只覆盖草稿填入；未来发送、回复或批量操作必须另行授权。</p></div></label>}<button className={operations.draftInsertionEnabled?'secondary':'warning'} onClick={()=>saveOperations(!operations.draftInsertionEnabled)}>{operations.draftInsertionEnabled?'停用草稿操作':operations.draftAuthorizedAt?'重新启用草稿操作':'确认并启用草稿操作'}</button></section>
      <section className="card settings-card"><div className="card-head"><div><span className="eyebrow">隐私</span><h2>保留与提示</h2></div><button className="secondary" onClick={exportPrivate}>导出 WCC 数据</button></div><label>附加摘要数据保留天数<input type="number" min="1" max="3650" value={privacy.retentionDays} onChange={e=>change('privacy','retentionDays',Number(e.target.value))}/><small>保存时清理旧摘要版本和报表；每个会话的最新摘要水位会保留。</small></label><label className="check-row"><input type="checkbox" checked={privacy.noticeRead} onChange={e=>change('privacy','noticeRead',e.target.checked)}/><div><strong>我已阅读使用须知</strong><p>这是风险提示记录，不代表获得平台授权或数据处理同意。</p></div></label><div className="path-box"><span>归档数据库</span><code>{data.paths.archiveDatabase}</code></div><div className="delete-zone"><div><strong>删除附加工具数据</strong><p>输入 DELETE 后清理摘要、报表及过渡期兼容数据；保留原始消息归档和设置。</p></div><input value={deleteConfirmation} onChange={e=>setDeleteConfirmation(e.target.value)} placeholder="DELETE"/><button className="warning" disabled={deleteConfirmation!=='DELETE'} onClick={deletePrivate}>删除附加数据</button></div></section>
    </div>
  </>;
}

function About() { return <><PageTitle eyebrow="独立第三方工具" title="关于 WeComCatch" description="一个私有、本机运行的企业微信消息采集、整理与受控操作工具。" />
  <div className="about-hero card"><BrandMark/><div><h2>WeComCatch</h2><p>非腾讯或企业微信官方产品，不使用官方 Logo，也不暗示任何授权关系。</p></div><Pill tone="blue">Private · Local-first</Pill></div>
  <div className="about-grid"><section className="card"><h2>使用边界</h2><ul><li>一次授权后可填入草稿，但不会自动发送消息。</li><li>企微窗口控制一次只允许一个 WCC 实例。</li><li>草稿操作拒绝同名目标和已有输入框内容。</li><li>摘要、日报和周报是可选附加工具，不进入业务交付契约。</li></ul></section><section className="card"><h2>下游职责</h2><ul><li>StudentTrack 负责沟通事实和业务字段提取。</li><li>StudentTrack 负责证据校验、课次选择与教师复核。</li><li>StudentTrack 负责沟通记录、画像、VPS 证据与 AI 反馈。</li><li>WCC 不写入 StudentTrack 数据库。</li></ul></section></div>
  <div className="amber-banner"><span>!</span><div><strong>第三方工具须知</strong><p>使用者应自行确认平台协议、组织授权和个人信息处理依据。“已阅读”仅记录提示状态。</p></div></div>
  </>; }

export default App;
