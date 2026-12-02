# Operations

## Normal run

1. Keep WeCom open, logged in, and the Mac unlocked. Do not resize, minimize,
   or change the sidebar width during scanning or archival.
   WCG temporarily normalizes the main window to the configured size and
   restores the original size after the scan or archive batch.
2. Run `make doctor`.
3. Run `make sync` once. This performs the complete sidebar scan and starts only
   the new, timestamp-advanced, or previously unfinished targets.
4. Poll `make sync-status` at the returned interval. Never launch a second sync
   while the decision is `continue_waiting_and_poll`.
5. Run `make export` after `run_export_next`.

The same bounded checks are available in **设置与隐私 → 系统检查**. The GUI
shows each problem, its cause and a recommended next action. Running Doctor
does not scan chat content, call a model, publish handoff data or send a message.
An uninitialized exchange directory is a warning until the first explicit
handoff publish; missing Accessibility permission, WeCom, protocol snapshots or
readable data directories are blockers.

### Sidebar scan modes

The SwiftUI sync page offers **快速增量** and **完整概览**. The quick mode
reads prefixes of 50, 100, 150 and 200 rows and stops at a stable tail of 25
rows. It updates only rows observed in the final prefix; it never treats the
unobserved remainder as missing. If the 200-row limit is reached, the task
finishes with a visible recommendation to run a full scan.

The full mode keeps the existing guarded all-sidebar traversal and coverage
checks. A raw observation ratio of at least 90% is enough for the baseline;
the UI shows the observed/total ratio rather than claiming a literal 100%.
It is mandatory for the first database baseline. Later full
recommendations are advisory and can be overridden from the UI. WCG recommends
a full scan after 24 hours, after 10 quick scans, when the observed total row
count changes, when identity/filter drift is detected, or when the previous
archive queue did not converge.

The public `sync-start` CLI command remains a full scan for compatibility. GUI
requests send {"scanMode":"quick"} or {"scanMode":"full"} to the existing
task route; the read-only `/api/v1/sync/recommendation` route exposes the
current aggregate recommendation. Page load does not scroll or inspect WeCom.

## WCG run

Install local Python and Swift dependencies once, then start the native app:

```bash
make gui-install
./bin/wecomcatch gui
```

`./bin/wecomcatch gui` starts the API-only loopback service and launches SwiftUI;
it never opens a browser. The compatibility flag `--no-browser` now means
API-only mode for supervisors and tests. A packaged `WCGApp.app` starts its own
bundled backend and stores runtime/configuration under
`~/Library/Application Support/WCG`, with build cache under `~/Library/Caches/WCG`.
The removed WebUI is available only through Git history and existing tags. It is
not a recovery path and must not be rebuilt into the current application.

### Accessibility helper identity

The packaged app contains all five native Accessibility executables under
`Contents/Library/Helpers`. They are compiled during `build_app.sh`, signed as
nested code with explicit `local.wecomcatch.wcg.helper.*` identifiers, and used
through the internal `WECOMCATCH_NATIVE_HELPER_DIR` environment variable. A
packaged backend must not compile replacements into `~/Library/Caches/WCG/build`:
if a bundled helper is missing or not executable, the operation stops with a
packaging error.

Grant Accessibility access to the current `WCGApp.app`, then quit WCG completely
and reopen it before starting a sync. Replacing an ad-hoc signed development app
may invalidate macOS privacy approval even when System Settings still displays
an enabled old entry; remove that stale entry and add the newly built app again.
Do not distribute ad-hoc builds as stable releases. A release intended to keep
privacy approval across upgrades must use the same Developer ID identity and
the same helper identifiers on every build.

Source-checkout development remains different by design: without
`WECOMCATCH_NATIVE_HELPER_DIR`, WCG may compile helpers into the repository
`build/` directory. In that mode macOS can attribute Accessibility access to the
launching terminal or development executable. Never use those cache binaries as
release artifacts, and do not ask end users to authorize `axnavigate`, `axdump`,
`axdraft`, `axscrollmessages`, or `axvisiblemessages` individually.

To diagnose a packaged build without touching WeCom data:

```bash
find WCGApp.app/Contents/Library/Helpers -type f -maxdepth 1 -perm -111 -print
codesign --verify --deep --strict WCGApp.app
codesign -dvv WCGApp.app/Contents/Library/Helpers/axnavigate
```

The helper path must remain inside the app bundle and its signing identifier
must begin with `local.wecomcatch.wcg.helper.`. Old files under
`~/Library/Caches/WCG/build` are no longer used by packaged builds; leave them in
place during diagnosis and remove them only after confirming the new package.

The packaged app manages that backend automatically. It reuses a healthy
compatible instance, gently replaces an orphaned backend only after verifying
its executable path, and attempts one bounded restart after an unexpected exit.
If another process owns port 3210, WCG shows its sanitized name and PID and asks
before sending `SIGTERM`; it never escalates to `SIGKILL` or silently switches
ports.

The GUI sync task remains `running` after `sync-start` launches the detached
archive worker. Refreshing the page reads that same job identity and cannot mark
the task complete until the worker has exited with a complete batch report. A
backend restart reattaches to a still-running job when its saved job ID matches.
One conversation failure is saved as a `failed` archive checkpoint and the batch
continues with the remaining conversations. If every planned item was attempted,
the GUI reports `partial` as “completed with failures” instead of presenting the
whole run as failed. Running `sync-start` again still performs the full sidebar
safety scan, but the archive worker receives only failed, unstarted, newly found,
or timestamp-advanced targets; already completed conversations are not archived
again.

Full sidebar discovery and archive execution advance in bounded generations. If
the previous worker stopped before reaching every target, the next safety scan
still records newly discovered or changed conversations but starts a worker only
for the previous generation's observable unstarted targets. Those newly pending
rows are deferred until that generation is drained. This prevents a deepening
sidebar history scan from making the active task grow from one retry to the next,
while preserving every pending row for a later generation.
Finished task cards are retained for 15 minutes so their result can be read, then
removed from memory and the privacy-safe task metadata directory. Starting the
same command again removes its previous finished card immediately, so repeated
failures do not accumulate in the task list.

The primary processing workspace has three explicit checkpoints:

1. Explicitly refresh the StudentTrack roster when needed, then run **确定性初筛**. It scans
   to the current archive watermark and builds the complete pending queue without
   calling an LLM. Ordinary page loads and model calls use only the last valid
   local snapshot. Snapshots older than 24 hours warn; those older than seven
   days block only creation of a new deterministic queue.
2. Run **LLM 筛选**. Continuous mode consumes the complete queue until empty;
   single-batch mode stops after at most 100 segments. Feedback-relevant results
   are atomically published to the local Student Track relay.
3. Use **人工处理例外** only for ambiguous identity matches and model failures.

Stopping the deterministic scan waits for the current page checkpoint. Stopping
LLM ingestion waits for the current five-item checkpoint. Neither stop action
deletes queued work. StudentTrack still requires teacher review and session
confirmation before creating formal teaching records.

While deterministic scanning, LLM ingestion, WeCom archival or batch summaries
are running, the GUI keeps a global activity strip below the top bar. It shows
the current phase, observed progress, elapsed time and available ETA on every
page. The processing workspace remains mounted during in-app navigation, so
switching pages does not stop its current loop or discard its progress state.
Closing the window is a different boundary: backend sync and summary tasks can
be reconstructed from the server, while SwiftUI-orchestrated
LLM ingestion should be resumed from its saved five-item checkpoint.

Optional local path overrides include `WECOMCATCH_GUI_DATABASE_PATH`. Keep
development and frozen profiles on separate runtime, GUI database and
configuration paths. Student Track does not point at, start, or inspect either
WCG profile; the only shared runtime path is the neutral handoff relay.

The GUI pipeline writes privacy-safe structured audit records to its own
`gui.sqlite3`. Inspect them without starting the GUI:

```bash
./bin/wecomcatch pipeline-log --runs 20 --events 100
```

The output contains counts, state, duration, model identifiers and normalized
error codes. It intentionally excludes message bodies, student and conversation
identifiers, message IDs, credentials and raw model output. Completed and failed
records are retained for 180 days. The explicit review-data `DELETE` action also
removes these audit records.

WCG 0.8 Core Recovery keeps Student Track integration optional. Local archive,
sync history and review remain usable without Student Track 1.4 or a Communication
Policy API. When Student Track integration is configured, WCG continues to use the
existing handoff/receipt v1, approved draft package and authenticated read-only
directory API. Revision publishing still requires a fresh Student Track capability
directory before WCG publishes a package.

Release sign-off uses [RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md). The normal
developer/user workflow supplies the real-use evidence; no second production
exercise is required. Record only aggregate counts, safe error codes and manual
recovery steps in the versioned evidence file. A beta record may leave real-use
items unchecked and must remain a prerelease; a formal record must sign off every
required stage. Pushing a tag does not create a Release. For a beta, after the tag
and evidence are ready, manually dispatch the prerelease workflow with that existing
tag; it builds and smokes an ad-hoc app on macOS before creating the prerelease and
uploading its ZIP. A stable release must instead be built on a trusted Mac with the
same Developer ID identity used by previous stable packages; the hosted prerelease
workflow deliberately rejects a formal tag.
The neutral relay root defaults to
`~/Library/Application Support/WCC Student Track Exchange` and can be changed
with `WECOMCATCH_ST_EXCHANGE_ROOT`. WCG writes only `v1/packages`; Student Track
writes only `v1/receipts`. JSON is atomically renamed first and its SHA-256 marker
is written last. Published packages are immutable and are never moved or deleted
by either application.

The GUI “中转仓库” page shows ready packages and Student Track receipts. Business
delivery has no HTTP or manual-JSON fallback. The only online integration is the
authenticated read-only roster endpoint used by the explicit refresh action.

On first 0.5 startup, opening the relay overview records lineage baselines for
existing packages and does not emit historical revisions. Later evidence changes
produce one candidate with a safe diff summary. A revision publish is enabled
only while the latest Student Track directory snapshot is at most 24 hours old
and includes `handoff-revisions-v1`; WCG rechecks the fingerprint immediately
before writing. Stop revision publishing before rolling Student Track back.

Before a live sync, confirm no other profile owns the WeCom control lease. A
second profile exits before inspecting or moving the WeCom window. The FastAPI
server itself does not hold the lease; only sync scanning and its inherited
background worker do.

The optional summary model is disabled by default. Enabling it does not call a
model by itself: the user must select conversations, acknowledge the data
boundary and explicitly start a summary batch. Core message-package generation
never calls a model. Remote base URLs require HTTPS; loopback
OpenAI-compatible servers may use HTTP.

`/api/v1/message-packages` is a WCG-local diagnostic API for inspecting archive
segments. It is not a Student Track delivery API and must not be used as a
business-data fallback. A source watermark is local to one configured
`source_profile`; never reuse it for another account or runtime profile.

Before starting a summary batch, use impact preview. It reports selected
conversations, pending messages, rebuilds and estimated calls. Batches continue
after an item failure and expose failed conversation IDs for retry. A single
conversation is limited to 20 chunks per task; choose a later initial start date
when the preview exceeds that bound. Report generation is local and deterministic.

The optimized sidebar engine uses the `sidebar_scan` settings. Keep
`settle_seconds` within `0.05..0.5` and `overlap_rows` within `1..10`; the shipped
values are `0.08` and `2`. Do not lower them without comparing candidate IDs and
raw coverage against a known-good full scan.

The privacy controls can export optional GUI data without model secrets.
Retention removes old non-head summary versions and old reports while preserving
each conversation's latest summary watermark. The explicit `DELETE` action also
removes temporary migration-compatibility data while keeping the message archive,
settings and Keychain entry intact.

## Failure handling

- Missing Accessibility permission or a missing WeCom process is an environment
  failure, not an empty successful scan.
- Locking or sleeping the Mac can remove scrollbars and tables from the
  Accessibility tree. The batch stops after consecutive structural failures.
- The full scan aborts without persisting when the window/sidebar size changes,
  visible rows disappear, or raw row coverage falls below 90%.
- A bounded quick scan aborts without persisting when its prefix is not
  contiguous, the row count changes during the native pass, or the window
  dimensions change.
- After unlocking, run sync again. A prior failure may produce a full-scan
  recommendation, but the GUI must still allow quick scan whenever a successful
  full baseline exists; only a confirmed missing baseline makes full scan
  mandatory. Only unfinished targets from the previous sync are resumed.
- During an active task, normal progress arrives through SSE. If no task field
  changes for 12 seconds, the GUI reconnects that stream and reads one overview
  snapshot. The conversation list refreshes after every completed target, task
  phase/status transition and failure-count change; neither path uses a permanent
  fixed polling loop.
- A conversation absent from one scan is not selected or pruned. After five
  successful scans without observation and 30 days since its last observation,
  a previously completed conversation is moved to reversible `archived_only`
  status; seeing it again reactivates it as pending without deleting history.

## Guarded draft fill; no outbound communication

The archive native helpers expose no text entry, send action, call action,
reaction, or contact mutation. After a one-time `draft-fill-v1` authorization,
the separate draft helper may set one empty composer in the selected existing
conversation. The teacher verifies the recipient before sending. The helper
never presses Send or Return and never overwrites an
existing draft. Before each draft write WCG reads a fresh snapshot of the first 50
sidebar conversations and locates only that target. If it is absent (not ambiguous),
WCG takes fallback snapshots of the first 150 and then 250 rows. A later draft never reuses the
previous row index. If a unique target moves after the initial match, filling uses the newly
observed position and still revalidates the target before selection. Only a unique live match
may be selected automatically.
Selection revalidates the left-sidebar title and, for duplicate titles, the preview
before changing the selected row; the draft helper then independently verifies the
chat-header title. Missing or ambiguous matches require the teacher to open the
conversation manually. Retryable missing/changed matches offer **自动重新匹配并填入**
as well as the manual current-conversation path; duplicate-title identity remains manual-only.
The manual choice can be **用当前会话重试** or **用当前会话重试，成功后记住**.
Remembering the choice happens only after the draft is filled successfully, then replaces the
student's other valid conversation mappings for that source. For an imported Student Track draft
package, missing or ambiguous mappings can instead be resolved in **会话映射器**. The mapper pages
through the complete local archive, searches student names/business IDs and conversation
titles/subtitles, and saves only the conversation explicitly selected by the teacher. This local
mapping step does not require draft authorization and does not operate WeCom. When `draft-fill-v1`
is enabled, WCG refreshes the in-memory package preview and then attempts the existing guarded fill;
a live-location failure keeps the saved mapping available for retry. A draft-package batch or automatic
row action retries one retryable location failure once before leaving the item for manual handling.
The imported package and per-item results stay in application memory when navigating to settings
or another page; they are cleared when WCG exits. Cancelling an import or choosing an invalid file
keeps the current package. Expand **查看草稿** to inspect the approved text or choose **复制草稿**
for manual pasting. **停止批量** finishes the current item, skips its automatic retry if stop was
requested, and preserves the remaining items. Starting again fills only the remaining ready items.
No draft text or progress cache is written to disk by this workspace. Preview and filling apply
the same exclusion rules to saved conversation mappings.
WCG retries transient missing or timeout results for a short bounded interval while
WeCom finishes loading the conversation pane, but existing composer content is
checked once and is never retried. Composer discovery hit-tests a bounded region inside the
normalized chat window, then validates a unique writable and empty AX text area;
it does not traverse the full message tree.

## Restore unread after archive

Enable **设置与隐私 → 扫描后恢复未读** only after acknowledging the independent
`restore-unread-v1` capability. The full sidebar scan already records an aggregate unread
hint for each row. If an originally unread row is actually attempted by the archive batch,
WCG restores it immediately after that item finishes, including when the item itself fails.
The native bridge accepts only the exact localized **标为未读 / 设为未读 / Mark as Unread**
menu action, verifies that an unread badge appears, and reports `communication_action=false`.

The capability is disabled by default, does not inherit `draft-fill-v1`, and is passed only to
an authorized GUI-started sync worker. A restore failure is recorded with a safe error code and
makes that task partial; already archived messages are not discarded and the entire batch is not
restarted. Manual CLI sync remains read-only with respect to unread markers unless it was launched
by the authorized GUI task path.

The sync page shows the current authorization state before starting. Every new sync task also
persists and displays whether unread restoration was enabled for that run. If it says disabled,
the worker intentionally made zero restore attempts; use the page's **前往设置** action, enable
the capability, acknowledge the separate boundary, and save the operation authorization before
the next sync. Merely changing the toggle is not enough: the settings card marks that state as an
unsaved change and states which persisted value the next sync will actually use.

Enable or disable the capability in **设置与隐私 → 草稿填入授权**. Once enabled,
open **已归档会话**, select a conversation, write the draft and choose
**填入企微（不发送）**. Keep WeCom open and unlocked. A busy control lease, a
missing live match after all three bounded scans, a missing composer or existing composer
content stops the operation without changing the input box. WCG never traverses the full sidebar
for draft fill; always confirm the recipient in WeCom before manually
sending. Student/contact and target-conversation binding lists use a searchable single-select
popover; filtering is by student name or conversation title, while duplicate results retain a
short identifier for explicit disambiguation.


## 全库会话证据检索

会话证据页的“搜索会话或消息正文”检索全部未过滤的本机归档，不再只搜索首批 250 个会话。输入关键词或日期后点击“搜索”；“清除筛选”返回全部归档。检索不扫描企微，不建立模型索引，也不调用云端或本地模型。

起止日期使用 YYYY-MM-DD，包含两端当天，并按消息记录中的日历日期比较。启用日期筛选时，没有解析日期的消息不会作为命中；打开结果后仍保留它们及筛选范围外消息作为上下文。正文关键词按字面匹配，百分号和下划线没有通配含义。

打开会话会分页读取完整上下文并显示已加载数量。可以取消搜索或上下文加载；取消不会把部分读取误报为完整归档。再次点击同一结果不会重复追加消息。切换页面后，搜索词、日期、选择和阅读位置保留在本次应用会话内，不额外保存聊天正文到磁盘。

命中消息有“命中”标记。日期或关键词改变后，结果中的会话会定位到新的第一条命中；正常刷新保持原阅读位置。其他页面的证据引用可打开不在当前筛选中的会话，原筛选保持不变。

“方向未知 · 需人工确认”表示归档尚不足以判定收发方。存在未知文本方向时，回复状态降级为人工复核；即使方向齐全，本页也不自动确认待办或待回复。此提示不会改写旧消息方向。

## UI 与 Agent 证据流程

已归档会话页显示正文最新时间，并默认收起草稿与方向修复区。检索并选择会话后，“导出复核材料”将命中与相邻上下文保存为本机 Markdown，注明来源、未知方向与截断情况，不生成待办结论。

`bin/wcg-agent` 和打包 app 的 `Contents/MacOS/wcg-agent` 提供能力发现、状态、检索、上下文和材料接口，以及 review-list/review 只读候选入口。流水线的“逐项证据复核与中转”与 agent 使用同一后端；confirm/publish/recover 默认预演，明确执行后才保存本机审批或不可变中转包。`draft-package` 默认预览 ST 已批准草稿包；明确授权后再次核对学生映射和当前企微会话，只填入唯一匹配的空白输入框，逐条报告未处理项，并保持 no-send。CLI apply 从 stdin 接收当前业务对象与精确动作 token。关于页列出入口与随 app 提供的 skill。命令、审批与重复操作规则见 [Agent 证据流程](AGENT_EVIDENCE_WORKFLOW.md)。

confirm 重复不改变首次确认时间，publish 重复不增加包；证据变化须重新确认。recover 仅补齐本地未完成 package/marker，不重试 ST 消费。accepted + pending_review 只表示 ST 收件后等待教师复核，真实 ST 消费和正式入库未由本轮验证。当前为 0.8.0-beta.1 本地试用构建，不是 release，也未声明 GUI 验收完成。

隔离试用 app 使用独立身份与端口，所有后端路径强制定位到专用副本目录。普通归档副本预览拒绝 HTTP 写操作；合成预览仅在启用 WECOMCATCH_PREVIEW_WORKFLOW=1 且 source/candidate 命中预先登记白名单时允许三个固定复核动作，仍要求 CSRF 与明确证据确认，不可执行真实采集、模型调用、草稿填入或 ST 业务写入。独立假 ST 工具只为合成包写演练回执。普通 app 的既有授权与功能不受此试用模式影响。
