import { useEffect, useMemo, useState } from "react";

type Json = Record<string, any>;
type Page = "overview" | "sync" | "conversations" | "mappings" | "extract" | "review" | "export" | "settings" | "about";

const nav: Array<{ id: Page; label: string; glyph: string; group?: string }> = [
  { id: "overview", label: "概览", glyph: "◇" },
  { id: "sync", label: "同步与日志", glyph: "↻", group: "工作流" },
  { id: "conversations", label: "会话", glyph: "▱" },
  { id: "mappings", label: "联系人映射", glyph: "⌁" },
  { id: "extract", label: "模型提取", glyph: "✦" },
  { id: "review", label: "批量复核", glyph: "✓" },
  { id: "export", label: "Student Track 导出", glyph: "⇥" },
  { id: "settings", label: "设置与隐私", glyph: "⚙", group: "系统" },
  { id: "about", label: "关于与使用须知", glyph: "i" },
];

let csrf = "";
async function api(path: string, options: RequestInit = {}) {
  const headers = new Headers(options.headers);
  if (options.body) headers.set("Content-Type", "application/json");
  if ((options.method ?? "GET") !== "GET") headers.set("X-CSRF-Token", csrf);
  const response = await fetch(path, { ...options, headers });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || `请求失败（${response.status}）`);
  return data;
}

function App() {
  const [page, setPage] = useState<Page>((location.hash.slice(1) as Page) || "overview");
  const [ready, setReady] = useState(false);
  const [dark, setDark] = useState(() => localStorage.getItem("wcc-theme") === "dark" || (!localStorage.getItem("wcc-theme") && matchMedia("(prefers-color-scheme: dark)").matches));
  const [toast, setToast] = useState("");

  useEffect(() => {
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    localStorage.setItem("wcc-theme", dark ? "dark" : "light");
  }, [dark]);
  useEffect(() => {
    api("/api/v1/security/csrf").then((data) => { csrf = data.token; setReady(true); }).catch((error) => setToast(error.message));
  }, []);
  useEffect(() => { location.hash = page; }, [page]);

  const notify = (message: string) => { setToast(message); window.setTimeout(() => setToast(""), 3600); };
  const content = !ready ? <Loading /> : page === "overview" ? <Overview onNavigate={setPage} />
    : page === "sync" ? <SyncPage notify={notify} />
    : page === "conversations" ? <Conversations />
    : page === "mappings" ? <Mappings notify={notify} />
    : page === "extract" ? <Extract notify={notify} />
    : page === "review" ? <Review notify={notify} />
    : page === "export" ? <ExportPage notify={notify} />
    : page === "settings" ? <Settings notify={notify} />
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
      <div className="sidebar-foot"><span className="status-dot" />仅本机 · 不发送消息</div>
    </aside>
    <main className="main">
      <header className="topbar"><div className="crumb">WeComCatch <span>/</span> {nav.find((item) => item.id === page)?.label}</div>
        <button className="icon-button" aria-label="切换主题" onClick={() => setDark(!dark)}>{dark ? "☀" : "◐"}</button>
      </header>
      <div className="page">{content}</div>
    </main>
    {toast && <div className="toast">{toast}</div>}
  </div>;
}

function BrandMark() { return <div className="brand-mark"><i /><i /><i /></div>; }
function Loading() { return <div className="loading"><span className="spinner" />正在建立本机安全会话…</div>; }
function Empty({ title, body }: { title: string; body: string }) { return <div className="empty"><div className="empty-icon">◇</div><strong>{title}</strong><p>{body}</p></div>; }
function PageTitle({ eyebrow, title, description, action }: { eyebrow?: string; title: string; description: string; action?: React.ReactNode }) { return <div className="page-heading"><div><span className="eyebrow">{eyebrow}</span><h1>{title}</h1><p>{description}</p></div>{action}</div>; }
function Pill({ children, tone = "neutral" }: { children: React.ReactNode; tone?: string }) { return <span className={`pill ${tone}`}>{children}</span>; }

function Overview({ onNavigate }: { onNavigate: (page: Page) => void }) {
  const [data, setData] = useState<Json | null>(null);
  useEffect(() => { api("/api/v1/overview").then(setData); }, []);
  if (!data) return <Loading />;
  const conversations = data.archive?.conversations ?? {};
  const candidate = data.candidates ?? {};
  const latestTask = data.tasks?.[0];
  return <>
    <PageTitle eyebrow="本机工作台" title="今天的归档进度" description="从企微证据到经人工确认的 Student Track 候选记录。" action={<button className="primary" onClick={() => onNavigate("sync")}>开始同步 <span>→</span></button>} />
    <section className="metric-grid">
      <Metric label="已归档会话" value={conversations.complete ?? 0} detail={`${data.archive.messages ?? 0} 条消息证据`} accent="blue" />
      <Metric label="待处理" value={(candidate.pending_mapping ?? 0) + (candidate.pending_review ?? 0)} detail={`${candidate.pending_mapping ?? 0} 项等待映射`} accent="amber" />
      <Metric label="已确认候选" value={candidate.confirmed ?? 0} detail="可生成兼容 JSON" accent="green" />
      <Metric label="归档水位" value={conversations.pending ? `${conversations.pending} 待归档` : "已追平"} detail="以消息回执判断增量" accent="violet" compact />
    </section>
    <section className="split-grid">
      <div className="card workflow-card"><div className="card-head"><div><span className="eyebrow">推荐下一步</span><h2>渐进工作流</h2></div><Pill tone="green">安全边界已启用</Pill></div>
        <div className="flow-steps">
          {[['01','同步消息','读取企微窗口并保存本机证据', conversations.pending ? 'current' : 'done'], ['02','确认映射','会话与学生必须人工绑定', candidate.pending_mapping ? 'current' : ''], ['03','复核候选','模型只提出候选，不自动确认', candidate.pending_review ? 'current' : ''], ['04','交付 JSON','由 Student Track 最终校验与写入', candidate.confirmed ? 'current' : '']].map(([n,t,b,s]) => <button key={n} className={`flow-step ${s}`} onClick={() => onNavigate(n === '01' ? 'sync' : n === '02' ? 'mappings' : n === '03' ? 'review' : 'export')}><span>{s === 'done' ? '✓' : n}</span><div><strong>{t}</strong><small>{b}</small></div><b>›</b></button>)}
        </div>
      </div>
      <div className="card"><div className="card-head"><div><span className="eyebrow">最近任务</span><h2>运行记录</h2></div></div>
        {latestTask ? <div className="task-summary"><div className="task-orb">↻</div><div><strong>{latestTask.command}</strong><p>{latestTask.phase} · {latestTask.progress}%</p></div><Pill tone={latestTask.status === 'failed' ? 'amber' : 'blue'}>{latestTask.status}</Pill></div> : <Empty title="还没有 GUI 任务" body="首次同步后，这里会显示阶段与检查点。" />}
        <div className="safety-note"><span>⌁</span><div><strong>数据边界</strong><p>云端模型当前{data.cloudModelEnabled ? '已启用，请核对外部数据范围' : '关闭；不会发生模型网络调用'}。</p></div></div>
      </div>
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

function Conversations() {
  const [items, setItems] = useState<Json[]>([]); const [selected, setSelected] = useState<Json | null>(null); const [messages, setMessages] = useState<Json[]>([]); const [query, setQuery] = useState("");
  useEffect(() => { api("/api/v1/conversations?limit=250").then(setItems); }, []);
  const open = async (item: Json) => { setSelected(item); setMessages(await api(`/api/v1/conversations/${encodeURIComponent(item.id)}/messages?limit=300`)); };
  const filtered = items.filter((item) => `${item.title} ${item.subtitle}`.toLowerCase().includes(query.toLowerCase()));
  return <><PageTitle eyebrow="证据库" title="已归档会话" description="浏览本机保存的会话与消息证据；正文不会进入运行日志。" />
    <div className="master-detail card"><div className="master"><div className="search"><span>⌕</span><input placeholder="搜索会话标题" value={query} onChange={(e) => setQuery(e.target.value)} /></div><div className="conversation-list">{filtered.map((item) => <button key={item.id} className={selected?.id === item.id ? 'selected' : ''} onClick={() => open(item)}><div className="avatar">{(item.title || '?').slice(0,1)}</div><div><strong>{item.title || '未命名会话'}</strong><small>{item.subtitle || `${item.message_count ?? 0} 条消息`}</small></div><time>{item.archive_status}</time></button>)}</div></div>
      <div className="detail">{selected ? <><div className="detail-head"><div><h2>{selected.title}</h2><p>{messages.length} 条可见证据 · <Pill tone="green">本机归档</Pill></p></div></div><div className="message-stream">{messages.map((message) => <div className={`message ${message.direction || 'unknown'}`} key={message.id}><div className="message-meta"><span>{message.sender || (message.direction === 'outbound' ? '我方' : '对方')}</span><time>{message.sent_at || message.time_context || '时间未解析'}</time></div><p>{message.content}</p><small>证据 ID · {message.id}</small></div>)}</div></> : <Empty title="选择一个会话" body="右侧会显示消息证据、时间和稳定消息 ID。" />}</div>
    </div></>;
}

function Mappings({ notify }: { notify: (x: string) => void }) {
  const [directory, setDirectory] = useState<Json | null>(null); const [conversations, setConversations] = useState<Json[]>([]); const [mappings, setMappings] = useState<Json[]>([]); const [conversationId, setConversationId] = useState(""); const [studentId, setStudentId] = useState(""); const [classId, setClassId] = useState(""); const [semesterId, setSemesterId] = useState("");
  const refresh = () => Promise.all([api('/api/v1/conversations?limit=250'), api('/api/v1/mappings')]).then(([c,m]) => { setConversations(c); setMappings(m); });
  useEffect(() => { refresh(); api('/api/v1/directory').then(setDirectory).catch((e) => notify(e.message)); }, []);
  const snapshot = async () => { try { const data = await api('/api/v1/directory/snapshots', { method:'POST', body: JSON.stringify({ classId, semesterId }) }); setDirectory(data.directory); notify(`已保存目录快照 ${data.version}`); } catch(e:any) { notify(e.message); } };
  const bind = async () => { const conversation = conversations.find((item) => item.id === conversationId); if (!conversation || !studentId || !directory?.version) return notify('请选择会话、学生并保存当前目录快照'); try { await api('/api/v1/mappings', { method:'POST', body: JSON.stringify({ conversationId, conversationTitle: conversation.title, studentId, snapshotVersion: directory.version }) }); notify('人工映射已确认'); refresh(); } catch(e:any) { notify(e.message); } };
  return <><PageTitle eyebrow="人工确认" title="联系人映射" description="自动建议只缩小范围；会话与学生的关系必须由你确认。" action={<button className="secondary" onClick={snapshot}>保存范围快照</button>} />
    <div className="card form-card"><div className="scope-row"><label>学期<select value={semesterId} onChange={(e) => setSemesterId(e.target.value)}><option value="">全部学期</option>{directory?.semesters?.map((s:Json) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label><label>班级<select value={classId} onChange={(e) => setClassId(e.target.value)}><option value="">全部班级</option>{directory?.classes?.map((c:Json) => <option key={c.id} value={c.id}>{c.name || c.code}</option>)}</select></label><div className="snapshot-label"><span>目录快照</span><code>{directory?.version || '尚未载入'}</code></div></div>
      <div className="mapping-builder"><label>企微会话<select value={conversationId} onChange={(e) => setConversationId(e.target.value)}><option value="">选择会话…</option>{conversations.map((c) => <option key={c.id} value={c.id}>{c.title}</option>)}</select></label><span className="mapping-arrow">→</span><label>Student Track 学生<select value={studentId} onChange={(e) => setStudentId(e.target.value)}><option value="">选择学生…</option>{directory?.students?.map((s:Json) => <option key={s.id} value={s.id}>{s.name} · {s.studentId}</option>)}</select></label><button className="primary" onClick={bind}>确认绑定</button></div>
    </div>
    <div className="card table-card"><div className="card-head"><div><span className="eyebrow">已确认关系</span><h2>{mappings.length} 个联系人映射</h2></div></div><div className="data-table-wrap"><table><thead><tr><th>会话</th><th>学生</th><th>学号</th><th>快照</th><th>状态</th><th>确认时间</th></tr></thead><tbody>{mappings.map((m) => <tr key={m.conversationId}><td><strong>{m.conversationTitle}</strong></td><td>{m.studentName}</td><td><code>{m.studentBusinessId}</code></td><td><code>{m.snapshotVersion.slice(0,10)}</code></td><td><Pill tone={m.status === 'valid' ? 'green' : 'amber'}>{m.status === 'valid' ? '有效' : '需重新确认'}</Pill></td><td>{new Date(m.confirmedAt).toLocaleString()}</td></tr>)}</tbody></table></div></div>
  </>;
}

function Extract({ notify }: { notify: (x: string) => void }) {
  const [conversations,setConversations]=useState<Json[]>([]); const [mappings,setMappings]=useState<Json[]>([]); const [modelSettings,setModelSettings]=useState<Json>({cloudModelEnabled:false}); const [conversationId,setConversationId]=useState(''); const [messages,setMessages]=useState<Json[]>([]); const [selected,setSelected]=useState<string[]>([]); const [summary,setSummary]=useState(''); const [sessionCode,setSessionCode]=useState(''); const [directory,setDirectory]=useState<Json|null>(null); const [runningModel,setRunningModel]=useState(false);
  useEffect(()=>{ Promise.all([api('/api/v1/conversations?limit=250'),api('/api/v1/mappings'),api('/api/v1/settings')]).then(([c,m,s])=>{setConversations(c);setMappings(m);setModelSettings({...s.model,keychainConfigured:s.keychainConfigured});}); },[]);
  const choose=async(id:string)=>{ setConversationId(id); setSelected([]); setMessages(id ? await api(`/api/v1/conversations/${encodeURIComponent(id)}/messages?limit=200`) : []); const mapping=mappings.find(x=>x.conversationId===id); if(mapping) { const snap=await api(`/api/v1/directory?classId=`); setDirectory(snap); } };
  const mapping=mappings.find(x=>x.conversationId===conversationId && x.status==='valid'); const conversation=conversations.find(x=>x.id===conversationId);
  const create=async()=>{ if(!mapping) return notify('请先完成人工联系人映射'); if(!conversation) return notify('请选择会话'); if(!selected.length||!summary.trim()||!sessionCode) return notify('请选择证据、课次并填写事实摘要'); const evidence=messages.filter(m=>selected.includes(m.id)).map(m=>({messageId:m.id,quote:m.content.slice(0,160)})); try{await api('/api/v1/candidates',{method:'POST',body:JSON.stringify({conversationId,conversationTitle:conversation.title,studentId:mapping.studentId,studentBusinessId:mapping.studentBusinessId,studentName:mapping.studentName,sessionCode,occurredAt:messages.find(m=>m.id===selected.at(-1))?.sent_at,summary,evidence,sourceMessageIds:selected,confidence:'high',snapshotVersion:mapping.snapshotVersion,modelProvider:'deterministic',modelName:'evidence-composer',modelVersion:'local',extractionVersion:'1'})}); setSummary('');setSelected([]);notify('候选已进入待复核队列');}catch(e:any){notify(e.message)}};
  const runModel=async()=>{ if(!mapping)return notify('请先完成人工联系人映射');if(!selected.length||!sessionCode)return notify('请选择证据和课次');setRunningModel(true);try{await api('/api/v1/extractions/openai-compatible',{method:'POST',body:JSON.stringify({conversationId,messageIds:selected,sessionCode,acknowledgeExternalData:true})});setSelected([]);notify('模型候选已通过证据检查并进入复核队列')}catch(e:any){notify(e.message)}finally{setRunningModel(false)}};
  return <><PageTitle eyebrow="候选生成" title="模型提取" description="确定性证据编排默认可用；已配置的云端模型仅在你显式启动时调用。" />
    <div className="amber-banner slim"><span>i</span><div><strong>证据优先</strong><p>摘要必须能由所选消息直接支持。启用云端模型前，请先在设置中阅读数据边界。</p></div></div>
    <div className="extract-grid"><div className="card"><div className="card-head"><div><span className="eyebrow">1 · 范围</span><h2>选择会话与证据</h2></div>{mapping ? <Pill tone="green">已映射 {mapping.studentName}</Pill> : <Pill tone="amber">待映射</Pill>}</div><label>会话<select value={conversationId} onChange={(e)=>choose(e.target.value)}><option value="">选择已归档会话…</option>{conversations.map(c=><option value={c.id} key={c.id}>{c.title}</option>)}</select></label><div className="evidence-picker">{messages.map(m=><label className={selected.includes(m.id)?'checked':''} key={m.id}><input type="checkbox" checked={selected.includes(m.id)} onChange={()=>setSelected(old=>old.includes(m.id)?old.filter(x=>x!==m.id):[...old,m.id])}/><div><span>{m.sender||'未知'} · {m.sent_at||m.time_context||'时间未知'}</span><p>{m.content}</p></div></label>)}</div></div>
      <div className="card candidate-composer"><div className="card-head"><div><span className="eyebrow">2 · 候选</span><h2>编排事实摘要</h2></div><Pill tone="blue">{selected.length} 条证据</Pill></div><label>课次代码<input value={sessionCode} onChange={(e)=>setSessionCode(e.target.value)} placeholder="例如 2026-S1-C01-08" list="session-codes" /></label><datalist id="session-codes">{directory?.sessions?.map((s:Json)=><option key={s.id} value={s.code}>{s.date}</option>)}</datalist><label>事实摘要<textarea rows={9} value={summary} onChange={(e)=>setSummary(e.target.value)} placeholder="只写证据中明确出现的事实，不推断学生身份或未表达的意图。" /></label><div className="impact-box"><span>✦</span><p>{modelSettings.cloudModelEnabled?'手动候选不调用网络；模型按钮会将所选正文发送到已配置服务。':'云端模型已关闭；下方只能创建本机手动候选。'}</p></div><div className="button-stack"><button className="primary full" onClick={create}>生成手动候选</button><button className="warning full" disabled={!modelSettings.cloudModelEnabled||!modelSettings.keychainConfigured||runningModel} onClick={runModel}>{runningModel?'模型提取与证据校验中…':'使用已配置模型'}</button></div></div></div>
  </>;
}

function Review({ notify }: { notify:(x:string)=>void }) {
  const [items,setItems]=useState<Json[]>([]); const [selected,setSelected]=useState<string[]>([]); const refresh=()=>api('/api/v1/candidates').then(setItems); useEffect(()=>{refresh()},[]);
  const batch=async(action:string)=>{if(!selected.length)return notify('请先选择候选');if(selected.length>50)return notify('每批最多 50 项');try{await api('/api/v1/candidates/batch',{method:'POST',body:JSON.stringify({candidateIds:selected,action})});notify(`已处理 ${selected.length} 项`);setSelected([]);refresh()}catch(e:any){notify(e.message)}};
  return <><PageTitle eyebrow="人工闸门" title="批量复核" description="确认、忽略或退回候选；每批最多 50 项。" action={<div className="button-row"><button className="secondary" onClick={()=>batch('requeue')}>退回队列</button><button className="warning" onClick={()=>batch('ignore')}>忽略</button><button className="primary" onClick={()=>batch('confirm')}>确认所选</button></div>} />
    <div className="batch-bar"><label><input type="checkbox" checked={items.length>0&&selected.length===items.length} onChange={()=>setSelected(selected.length===items.length?[]:items.slice(0,50).map(x=>x.id))}/> 已选 {selected.length} / {items.length}</label><span>涉及 {new Set(items.filter(x=>selected.includes(x.id)).map(x=>x.studentId)).size} 名学生 · 操作失败时整批停止</span></div>
    <div className="review-list">{items.length?items.map(item=><article className={`card review-card ${selected.includes(item.id)?'selected':''}`} key={item.id}><input type="checkbox" checked={selected.includes(item.id)} onChange={()=>setSelected(old=>old.includes(item.id)?old.filter(x=>x!==item.id):[...old,item.id])}/><div className="review-main"><div className="review-meta"><Pill tone={item.status==='confirmed'?'green':item.status==='ignored'?'neutral':item.status==='pending_mapping'?'amber':'blue'}>{item.status}</Pill><span>{item.conversationTitle}</span><span>→</span><strong>{item.studentName||'未映射'}</strong><span>{item.sessionCode||'未选课次'}</span></div><p className="review-summary">{item.summary}</p><details><summary>{item.evidence.length} 条证据 · {item.modelName} / {item.modelVersion}</summary>{item.evidence.map((e:Json)=><blockquote key={e.messageId}><code>{e.messageId}</code>{e.quote}</blockquote>)}</details></div><Pill tone="neutral">{item.confidence}</Pill></article>):<Empty title="复核队列为空" body="在模型提取页创建候选后，它们会出现在这里。" />}</div>
  </>;
}

function ExportPage({notify}:{notify:(x:string)=>void}) {
  const [items,setItems]=useState<Json[]>([]); const [preview,setPreview]=useState<Json|null>(null); const [selected,setSelected]=useState<string[]>([]); useEffect(()=>{api('/api/v1/candidates?status=confirmed').then(setItems)},[]);
  const run=async(exporting=false)=>{try{const data=await api(exporting?'/api/v1/student-track/export':'/api/v1/student-track/export/preview',{method:'POST',body:JSON.stringify({candidateIds:selected.length?selected:items.map(x=>x.id)})});if(exporting){notify(`JSON 已生成：${data.path}`);setItems([]);setPreview(null)}else setPreview(data)}catch(e:any){notify(e.message)}};
  return <><PageTitle eyebrow="长期保底格式" title="Student Track 导出" description="预览并生成当前 /api/wecom/import 接受的 candidateOnly JSON。" action={<button className="primary" onClick={()=>run(true)} disabled={!items.length}>生成兼容 JSON</button>} />
    <div className="split-grid export-grid"><div className="card"><div className="card-head"><div><span className="eyebrow">已确认候选</span><h2>{items.length} 项可交付</h2></div><button className="secondary" onClick={()=>run(false)} disabled={!items.length}>契约预检</button></div>{items.map(item=><label className="export-item" key={item.id}><input type="checkbox" checked={selected.includes(item.id)} onChange={()=>setSelected(old=>old.includes(item.id)?old.filter(x=>x!==item.id):[...old,item.id])}/><div><strong>{item.studentName} · {item.sessionCode}</strong><p>{item.summary}</p><small>{item.sourceMessageIds.length} 个来源消息 ID</small></div></label>)}{!items.length&&<Empty title="没有已确认候选" body="先在批量复核中确认候选。" />}</div><div className="card contract-card"><div className="card-head"><div><span className="eyebrow">契约检查</span><h2>交付预览</h2></div>{preview&&<Pill tone={preview.valid?'green':'amber'}>{preview.valid?'可导出':'需要修正'}</Pill>}</div>{preview?<><div className="contract-stats"><span><strong>{preview.candidateCount}</strong> 候选</span><span><strong>{preview.errors.length}</strong> 问题</span><span><strong>v1</strong> 适配器</span></div>{preview.errors.map((e:Json)=><div className="validation-error" key={`${e.candidateId}-${e.code}`}>{e.candidateId}<strong>{e.code}</strong></div>)}<pre>{JSON.stringify(preview.payload,null,2).slice(0,5000)}</pre></>:<Empty title="尚未预检" body="检查缺失映射、重复消息、空摘要和非法课次。" />}</div></div>
  </>;
}

function Settings({notify}:{notify:(x:string)=>void}) {
  const [data,setData]=useState<Json|null>(null); const [apiKey,setApiKey]=useState(''); const [deleteConfirmation,setDeleteConfirmation]=useState(''); useEffect(()=>{api('/api/v1/settings').then(setData)},[]); if(!data)return<Loading/>; const model=data.model; const privacy=data.privacy;
  const change=(group:string,key:string,value:any)=>setData({...data,[group]:{...data[group],[key]:value}}); const save=async()=>{try{const result=await api('/api/v1/settings',{method:'POST',body:JSON.stringify({...model,...privacy})});if(apiKey){await api('/api/v1/settings/model-key',{method:'POST',body:JSON.stringify({apiKey})});setApiKey('');setData({...data,keychainConfigured:true})}notify(result.purged?`设置已保存，并清理 ${result.purged} 条过期终态候选`:'设置已保存在 WCC 本机数据库')}catch(e:any){notify(e.message)}};
  const exportPrivate=async()=>{try{const result=await api('/api/v1/privacy/export',{method:'POST',body:'{}'});notify(`WCC 数据已导出：${result.path}`)}catch(e:any){notify(e.message)}};
  const deletePrivate=async()=>{try{const result=await api('/api/v1/privacy/data',{method:'DELETE',body:JSON.stringify({confirmation:deleteConfirmation})});setDeleteConfirmation('');notify(`已删除 ${result.deleted.candidates} 条候选；归档和 Student Track 未变更`)}catch(e:any){notify(e.message)}};
  return <><PageTitle eyebrow="本机配置" title="设置与隐私" description="WCC 独立管理路径、保留策略与模型边界；密钥不进入配置导出。" action={<button className="primary" onClick={save}>保存设置</button>} />
    <div className="settings-grid"><section className="card settings-card"><div className="card-head"><div><span className="eyebrow">模型</span><h2>OpenAI-compatible</h2></div><label className="switch"><input type="checkbox" checked={model.cloudModelEnabled} onChange={e=>change('model','cloudModelEnabled',e.target.checked)}/><i/></label></div>{model.cloudModelEnabled&&<div className="amber-banner slim"><span>!</span><div><strong>数据可能离开本机</strong><p>所选消息正文和证据可能发送到配置的模型服务。请先确认组织授权和数据处理边界。</p></div></div>}<label>服务地址<input value={model.baseUrl} onChange={e=>change('model','baseUrl',e.target.value)} placeholder="https://example.com/v1" /></label><label>模型名称<input value={model.model} onChange={e=>change('model','model',e.target.value)} placeholder="保持空白则不启用" /></label><label>API 密钥<input type="password" autoComplete="new-password" value={apiKey} onChange={e=>setApiKey(e.target.value)} placeholder={data.keychainConfigured?'已存入 Keychain；留空保持不变':'仅写入 macOS Keychain'} /></label><div className="keychain-row"><div><strong>macOS Keychain</strong><p>密钥不会写入 WCC 数据库、日志或配置导出</p></div><Pill tone={data.keychainConfigured?'green':'neutral'}>{data.keychainConfigured?'已配置':'未配置'}</Pill></div></section>
      <section className="card settings-card"><div className="card-head"><div><span className="eyebrow">隐私</span><h2>保留与提示</h2></div><button className="secondary" onClick={exportPrivate}>导出 WCC 数据</button></div><label>候选与证据保留天数<input type="number" min="1" max="3650" value={privacy.retentionDays} onChange={e=>change('privacy','retentionDays',Number(e.target.value))}/><small>保存时仅清理超期的“已导出/已忽略”候选，不删除待复核内容。</small></label><label className="check-row"><input type="checkbox" checked={privacy.noticeRead} onChange={e=>change('privacy','noticeRead',e.target.checked)}/><div><strong>我已阅读使用须知</strong><p>这是风险提示记录，不代表获得平台授权或数据处理同意。</p></div></label><div className="path-box"><span>归档数据库</span><code>{data.paths.archiveDatabase}</code><span>Student Track 只读源</span><code>{data.paths.studentTrackDatabase}</code></div><div className="delete-zone"><div><strong>删除 WCC 复核数据</strong><p>输入 DELETE 后删除候选、映射与目录快照；保留消息归档和 Student Track。</p></div><input value={deleteConfirmation} onChange={e=>setDeleteConfirmation(e.target.value)} placeholder="DELETE"/><button className="warning" disabled={deleteConfirmation!=='DELETE'} onClick={deletePrivate}>删除复核数据</button></div></section>
    </div>
  </>;
}

function About() { return <><PageTitle eyebrow="独立第三方工具" title="关于 WeComCatch" description="一个私有、本机运行的企微证据归档与人工复核工具。" />
  <div className="about-hero card"><BrandMark/><div><h2>WeComCatch</h2><p>非腾讯或企业微信官方产品，不使用官方 Logo，也不暗示任何授权关系。</p></div><Pill tone="blue">Private · Local-first</Pill></div>
  <div className="about-grid"><section className="card"><h2>使用边界</h2><ul><li>不提供自动发送消息或任何对外通讯能力。</li><li>企微窗口控制一次只允许一个 WCC 实例。</li><li>模型只生成候选，不确认学生身份，不写 Student Track。</li><li>Student Track SQLite 仅按最小目录字段只读访问。</li></ul></section><section className="card"><h2>公开发布前</h2><ul><li>完成源码、依赖和许可证审查。</li><li>完成商标、平台协议和隐私评估。</li><li>删除真实运行数据、诊断与本机配置。</li><li>当前不声明新的开源许可证。</li></ul></section></div>
  <div className="amber-banner"><span>!</span><div><strong>第三方工具须知</strong><p>使用者应自行确认平台协议、组织授权和个人信息处理依据。“已阅读”仅记录提示状态。</p></div></div>
  </>; }

export default App;
