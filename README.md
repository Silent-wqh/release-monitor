Codex CLI 更新监控守护进程（macOS）需求文档（PRD/Spec）

0. 背景与目标 🎯

你希望在 macOS 上运行一个“像 server 一样稳定、无感后台运行”的小工具，用于 每小时检查一次 GitHub Release，当 codex CLI 有新版本发布时，通过 Bark 推送通知到你的设备。

该工具强调：
	•	低资源占用（轻量、短时运行、少网络请求）
	•	少依赖（只用 shell + Python；不引入数据库；用文本文件存储状态）
	•	稳定后台运行（不对外提供服务，不暴露 API）

⸻

1. 范围定义 ✅ / ❌

1.1 必做（In Scope）
	1.	监控源：仅 GitHub Releases（单一仓库/项目）
	2.	检查频率：每小时一次（通过 cron 或 launchd 定时）
	3.	通知渠道：Bark 推送（HTTP 请求）
	4.	状态存储：文本文件（记录上次已知版本、上次检查时间等）
	5.	鲁棒性：网络失败/限流/临时错误时不崩溃，且有合理重试策略（轻量级）
	6.	日志：本地日志文件（可轮转或简单裁剪），用于排查问题
	7.	可配置：通过一个配置文件（或环境变量）配置 repo、Bark key、检查间隔、通知开关等

1.2 可选（Nice to Have）
	•	支持 --dry-run（不推送，仅输出将推送内容）
	•	支持 --force-notify（强制发送一次当前最新版本通知）
	•	支持 “只通知 stable release，忽略 pre-release/draft” 的开关

1.3 不做（Out of Scope）
	•	不做对外 server / HTTP API
	•	不引入数据库（SQLite/Postgres 等）
	•	不做复杂 UI（菜单栏 app、Web UI 等）
	•	不做多源订阅（只监控 codex 一个目标）

⸻

2. 用户故事（User Stories）
	1.	作为用户，我希望工具在后台稳定运行，每小时自动检查 codex 的最新 GitHub Release。
	2.	作为用户，当出现新版本时，我希望收到 Bark 推送，包含版本号、发布时间、Release 链接。
	3.	作为用户，我希望工具足够轻量，不明显占用 CPU/内存，也不频繁打 GitHub。
	4.	作为用户，当网络/ GitHub 暂时不可用时，工具不要疯狂报错或重复通知，恢复后能继续工作。
	5.	作为用户，我希望能通过查看日志快速知道最近一次检查结果与失败原因。

⸻

3. 功能需求（Functional Requirements）

3.1 GitHub Release 检查

FR-1：工具必须能从 GitHub 获取目标仓库的最新 Release 信息（建议使用 GitHub REST API releases endpoint）。
FR-2：默认只关注 Latest Release；并可配置是否忽略：
	•	Draft releases（默认忽略）
	•	Pre-releases（默认忽略，或可配置）

FR-3：需要解析并提取至少以下字段：
	•	tag_name（版本号，如 v0.12.3）
	•	html_url（Release 页面链接）
	•	published_at
	•	name（Release 标题，可选）
	•	body（Release notes，可选：用于通知简要摘要）

FR-4：版本比较逻辑
	•	若 tag_name 与本地记录的 last_seen_tag 不同，则判定为新版本
	•	不要求严格 SemVer 比较（以“变化”为准即可），但需对 v 前缀做归一化（例如存储时保留原样，但比较时允许忽略前缀差异，防止重复）。

3.2 Bark 通知

FR-5：发现新版本后必须发送 Bark 推送。
FR-6：推送内容最少包含：
	•	标题：codex cli 更新：<tag_name>
	•	正文：发布时间 + Release 标题（如有） + 链接
	•	链接：Release URL（Bark 支持的 URL 参数/跳转方式按 Bark 规范实现）

FR-7：通知去重
	•	同一 tag_name 只允许推送一次
	•	若用户手动清空状态文件，则允许再次推送（这是用户主动行为）

3.3 状态存储（文本文件）

FR-8：使用单个文本文件（推荐 JSON）保存状态，至少包含：
	•	last_seen_tag
	•	last_seen_published_at
	•	last_checked_at
	•	last_result（success/fail）
	•	last_error（最近一次错误摘要）
	•	etag 或 last_modified（可选，用于 HTTP 缓存与减流量）

FR-9：状态文件读写必须具备原子性
	•	写入采用临时文件 + rename 替换，避免断电/崩溃导致文件损坏

3.4 日志

FR-10：写本地日志文件，记录每次检查：
	•	开始时间、结束时间、耗时
	•	获取到的 release tag
	•	是否触发通知
	•	错误详情（必要摘要 + 可选堆栈）

FR-11：日志体积控制（任选其一）
	•	简单裁剪：超过一定大小后截断/备份
	•	或按日期分文件（推荐：每日一个 log）

3.5 运行与调度

FR-12：支持“单次运行模式”
	•	工具本体是一个可执行脚本：执行一次 → 检查 →（必要时）通知 → 退出
	•	调度交给 cron/launchd

FR-13：提供安装方式（更推荐 launchd 而非 cron）
	•	你明确说“像 server 一样后台无感稳定”，macOS 上 launchd 是更正统的后台常驻/定时方式
	•	但仍可提供 cron 示例作为备选

⸻

4. 非功能需求（Non-Functional Requirements）

4.1 性能与资源
	•	单次运行总耗时目标：< 2 秒（网络正常情况下）
	•	CPU 占用：短时运行可忽略；不得常驻忙等
	•	内存占用：尽量小（Python 单脚本）

4.2 可靠性
	•	网络失败时不崩溃；记录错误；下次按计划继续
	•	GitHub API 限流时：
	•	记录限流信息
	•	采用较温和退避（不需要复杂队列）
	•	Bark 推送失败时：
	•	不应影响状态更新（仍记录已发现新版本，但可配置是否“推送成功才更新 last_seen_tag”）
	•	推荐策略：若发现新版本但推送失败，则不更新 last_seen_tag，下次继续尝试（避免错过通知）。同时要加“失败重试不刷屏”的控制（见 5.3）。

4.3 安全与隐私
	•	Bark key 视为敏感信息：
	•	不写入日志明文
	•	配置文件权限建议 chmod 600
	•	不对外监听端口，不提供服务

4.4 可维护性
	•	结构清晰：config、state、log 分离
	•	所有可变项都可配置（repo、是否忽略 pre-release、路径、Bark key 等）

⸻

5. 关键策略细节（必须写清的“坑位”）

5.1 GitHub 请求与减流量
	•	优先使用 ETag / If-None-Match 或 Last-Modified / If-Modified-Since
	•	若返回 304 Not Modified：不解析 body，快速结束
	•	没有 token 的情况下也可工作（公共 repo），但更容易限流；可以支持可选 GITHUB_TOKEN（环境变量）提升额度

5.2 Release 过滤

默认行为建议：
	•	忽略 draft
	•	忽略 pre-release
可通过 config 开启 pre-release 监控。

5.3 推送失败的“防刷屏”策略

如果推送失败且不更新 last_seen_tag，下一小时会再推一次，可能刷屏。
解决方案（轻量）：

状态里增加：
	•	pending_tag：发现但尚未成功通知的 tag
	•	pending_first_seen_at
	•	pending_last_notify_attempt_at
	•	pending_attempt_count

规则示例：
	•	发现新 tag → 设置 pending_tag
	•	推送成功 → last_seen_tag = pending_tag，清空 pending
	•	推送失败 → 记录 attempt，并限制最小重试间隔（例如至少间隔 3 小时才再次尝试），或者只在接下来 24h 内最多尝试 N 次

这样既不漏通知，也不会刷屏。

⸻

6. 配置与文件结构

6.1 配置文件（推荐 YAML/JSON；这里以 JSON 举例）

配置路径建议：
	•	~/.config/codex_release_watcher/config.json

配置项（示例）：
	•	repo_owner: "openai"（示例）
	•	repo_name: "codex"（示例；以你实际监控仓库为准）
	•	github_api_base: "https://api.github.com"
	•	check_prerelease: false
	•	check_draft: false（通常固定 false）
	•	bark_base_url: "https://api.day.app"
	•	bark_key: "..."
	•	notify_sound: "..."（可选）
	•	notify_group: "codex-cli"（可选）
	•	state_path: "~/.local/state/codex_release_watcher/state.json"
	•	log_path: "~/.local/state/codex_release_watcher/logs/watcher.log"
	•	min_retry_interval_hours: 3（Bark 失败重试最短间隔）
	•	max_retry_attempts_per_tag: 8

你说“尽量不引入新工具”，所以配置用 JSON 最省：Python 原生支持。

6.2 状态文件（JSON）

路径建议：
	•	~/.local/state/codex_release_watcher/state.json

字段（最低要求 + pending 机制）：
	•	last_seen_tag
	•	last_seen_published_at
	•	last_checked_at
	•	etag / last_modified（可选）
	•	pending_tag（可选）
	•	pending_first_seen_at（可选）
	•	pending_last_notify_attempt_at（可选）
	•	pending_attempt_count（可选）
	•	last_result
	•	last_error

6.3 日志文件

路径建议：
	•	~/.local/state/codex_release_watcher/logs/

⸻

7. 运行方式（macOS 后台稳定）

7.1 推荐：launchd（定时、稳定、无感）

交付物应包含：
	•	watcher.py（主脚本）
	•	config.json（用户填写）
	•	一个 plist 模板（LaunchAgent）

LaunchAgent 目标：
	•	每小时运行一次
	•	标准输出/错误重定向到 log（或由脚本自己写 log）

7.2 备选：cron

提供一条 crontab 示例即可（不作为主推）。

⸻

8. 命令行接口（CLI）

脚本命令建议统一为：
	•	codex_release_watcher.py（单次执行）

支持参数（可选但强烈建议）：
	•	--config /path/to/config.json
	•	--check（默认行为）
	•	--dry-run
	•	--force-notify
	•	--print-latest（只打印最新 release 信息，不写状态，不通知；用于调试）
	•	--verbose

⸻

9. 错误处理与退出码（给调度系统看的）
	•	0：执行成功（无更新/已通知/304 等都算成功）
	•	2：配置错误（缺字段、路径不可写）
	•	3：网络错误（GitHub 不可达、DNS 等）
	•	4：GitHub 返回异常（401/403/5xx 等）
	•	5：Bark 推送失败
	•	6：状态文件读写失败

日志中需记录对应错误详情；但避免泄露 bark_key。

⸻

10. 验收标准（Acceptance Criteria）✅
	1.	首次运行
	•	能拉到最新 Release
	•	状态文件写入 last_checked_at
	•	不会错误地连续推送（可配置首次是否通知：默认“不通知历史最新”，或提供 --force-notify）
	2.	出现新 Release
	•	1 小时内（取决于定时）触发一次 Bark 推送
	•	推送内容包含版本号与链接
	•	状态更新 last_seen_tag
	3.	无更新
	•	不推送
	•	运行耗时短
	•	若 GitHub 返回 304，日志记录“not modified”
	4.	GitHub API 临时失败
	•	不崩溃
	•	记录错误与退出码
	•	下次仍能继续正常检查
	5.	Bark 推送失败
	•	不崩溃
	•	进入 pending 重试机制（不刷屏）
	•	推送成功后清除 pending 并更新 last_seen_tag
	6.	资源占用
	•	常态下不常驻（仅定时运行）
	•	单次运行无明显 CPU 长时间占用

⸻

11. 交付物清单（Deliverables）

Codex 需要产出：
	1.	watcher.py（主脚本，Python 3）
	2.	config.example.json（示例配置）
	3.	README.md（安装、配置、运行、调试、卸载）
	4.	cron 示例（如 scripts/cron.example）
	5.	（可选）shell 辅助脚本（用于检查/诊断，不自动写 crontab）

⸻

12. 实施建议（供 Codex 参考的工程约束）
	•	只用 Python 标准库（urllib/http.client/json/datetime/os/pathlib/logging），尽量不依赖 requests
	•	HTTP 请求要支持：
	•	timeout（避免挂死）
	•	ETag/Last-Modified 缓存头
	•	状态写入必须原子替换
	•	日志不要写 bark_key 明文
	•	所有路径支持 ~ 展开

⸻

13. 默认策略建议（减少“第一次就踩坑”）
	•	默认忽略 pre-release 与 draft
	•	默认首次运行不推送（避免一装就响），但在日志里提示“当前最新版本为 X；如需通知用 –force-notify”
	•	Bark 失败时采用 pending 重试：每 3 小时最多尝试 1 次，最多 8 次


---

14. Reference Implementation (Launchd + Cron)

This repository now includes a working implementation based on this PRD.

### Files

- `watcher.py`: main single-run watcher script
- `config.example.json`: config template
- `config.json`: active local config (repo-local)
- `scripts/launchd.plist.template`: launchd plist template
- `scripts/launchd_install.sh`: install and load LaunchAgent
- `scripts/launchd_uninstall.sh`: unload and remove LaunchAgent
- `scripts/launchd_status.sh`: inspect launchd status and logs
- `scripts/cron.example`: cron line example (fallback)

### Quick Start

1. Run a debug query (no state write, no push):

```bash
python3 watcher.py --config ./config.json --print-latest
```

2. Run in dry-run mode (no state write, no push):

```bash
python3 watcher.py --config ./config.json --dry-run --verbose
```

3. Normal check (writes state, may push if needed):

```bash
python3 watcher.py --config ./config.json --check --verbose
```

4. Force one notification:

```bash
python3 watcher.py --config ./config.json --force-notify --verbose
```

### Launchd Setup (recommended on macOS)

1. Install and load LaunchAgent (runs once immediately, then every hour):

```bash
./scripts/launchd_install.sh
```

2. Check runtime status and recent logs:

```bash
./scripts/launchd_status.sh
```

3. Optional: customize label / interval / config path:

```bash
./scripts/launchd_install.sh \
  --label com.codex.release-watcher \
  --interval 3600 \
  --python "$(command -v python3)" \
  --config ./config.json
```

4. Uninstall:

```bash
./scripts/launchd_uninstall.sh
```

### Cron Setup (manual fallback)

If you do not want launchd, use the provided example:

```bash
crontab -e
```

```cron
0 * * * * cd /ABSOLUTE/PATH/TO/REPO && mkdir -p ./logs && python3 watcher.py --config ./config.json --check >> ./logs/cron.log 2>&1
```

### Exit Codes

- `0`: success
- `2`: config error
- `3`: network error
- `4`: GitHub API error
- `5`: Bark push failure
- `6`: state read/write error

### Notes

- State is atomically written (`tmp file + rename`) to avoid corruption.
- Bark secret is not logged in plaintext.
- First run does not notify by default. It seeds `last_seen_tag`.
- Retries after Bark failures use pending state with backoff and attempt caps.
