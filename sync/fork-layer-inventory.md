# Fork 专属层清单（上游同步使用）

merge 前基线 = 本仓库 main（上次上游同步合并点）；目标 = `upstream/main`。
冲突解决时：**本清单内的文件禁止无脑 theirs**；merge 后逐一核对 fork 改动未被静默覆盖。

## 1. 认证 / 凭证（去 OIDC，用户自带模型凭证）
- `crates/codegen/xai-grok-shell/src/auth/**`
- `crates/codegen/xai-grok-shell/src/agent/config.rs`（模型凭证解析）
- `crates/codegen/xai-grok-shell/src/agent/model_providers.rs`
- `crates/codegen/xai-grok-shell/src/agent/config_model_override_parse.rs`
- `crates/codegen/xai-grok-shell/src/agent/auth_method.rs`
- `crates/codegen/xai-grok-shell/src/util/config/load.rs`（双读 `~/.chaos`/`~/.grok`）
- `crates/codegen/xai-grok-pager/src/slash/commands/login.rs` / `logout.rs`
- 任何订阅检查 / 强制登录墙 dispatch 路径

## 2. Provider 管理（catpaw 已删，保留无 catpaw 形态）
- `crates/codegen/xai-grok-pager/src/slash/commands/provider.rs`
- `crates/codegen/xai-grok-pager/src/views/provider_modal/**`
- `crates/codegen/xai-grok-pager/src/app/actions.rs`（OpenProviderModal 等）
- `crates/codegen/xai-grok-pager/src/app/effects/mod.rs`
- `crates/codegen/xai-grok-pager/src/app/dispatch/task_result.rs`
- `crates/codegen/xai-grok-pager/src/app/dispatch/router.rs`
- `crates/codegen/xai-grok-pager/src/app/dispatch/settings/ui.rs`
- `crates/codegen/xai-grok-pager/src/app/agent_view/mod.rs`（provider outcome）

## 3. 品牌 / 中文 / UI
- `crates/codegen/xai-grok-pager/src/slash/commands/**`（中文 description）
- `crates/codegen/xai-grok-pager/src/settings/defs.rs` / `registry.rs`
- `crates/codegen/xai-grok-pager/src/views/settings_modal/**`
- `crates/codegen/xai-grok-pager/src/views/extensions_modal.rs`（中文 + 上游分组功能 → 手工）
- `crates/codegen/xai-grok-pager/src/views/shortcuts_help.rs`
- `crates/codegen/xai-grok-pager/src/actions/defaults.rs`
- `crates/codegen/xai-grok-pager/assets/logo/logo0{5,7}.txt`
- `crates/codegen/xai-grok-pager/src/views/welcome/**`
- `crates/codegen/xai-grok-pager-render/src/theme/mod.rs`（中文主题名）
- `crates/codegen/xai-grok-pager/src/views/agent_status.rs`（rate chip + 中文）
- `crates/codegen/xai-grok-pager/src/app/agent_view/render.rs`（rate chip 挂载）

## 4. rate chip（fork 独有）
- `crates/codegen/xai-grok-pager/src/acp/tracker.rs`
- `crates/codegen/xai-grok-pager/src/app/agent_view/session.rs`（live_rate_for_chip）
- `crates/codegen/xai-grok-pager/src/views/agent_status.rs`（tokens_per_sec_line + 0 占位）
- `crates/codegen/xai-grok-pager/src/app/agent_view/render.rs`

## 5. workbuddy（fork 修复）
- `crates/codegen/xai-grok-sampler/src/client.rs`
- `crates/codegen/xai-grok-sampler/src/retry.rs`
- `crates/codegen/xai-grok-sampler/src/shared_http.rs`
- `crates/codegen/xai-grok-sampler/src/attribution.rs`
- `crates/codegen/xai-grok-shell/src/agent/config.rs`（is_workbuddy / marker 注入）
- `crates/codegen/xai-grok-sampling-types/src/error.rs`（BYOK 网关的 reasoning_effort 错误分类）

2026-11-22：修正 `4720335a7` 的反向 `none` 误判，只在错误明确要求
`set reasoning_effort to 'none'`（或双引号形式）时显式关闭推理；服务器拒绝
`none` 或仅列出该枚举值时仍剥参重试。此处不能只改 `chaos-engine` 适配层：
终端 `xai-grok-sampler` 的 actor 在内部调用 `SamplingError` 分类并决定是否终止，
适配层无法拦截该决定。因此在核心错误类型里做最小谓词修正，并在 sampler 的
现有重试测试中固定拒绝 `none` → 删除参数的行为；独立的 `chaos-engine` HTTP
客户端同步同一口径，增加真实 TCP mock 的 400 → 剥参 → SSE 成功测试。
当前环境无 Rust 工具链，这些 Rust 测试尚未运行，不能视为编译或测试通过证据。

## 6. 版本 / 二进制 / 日志
- `crates/codegen/xai-grok-pager-bin/**`（`[[bin]] name = "chaos"`）
- `crates/codegen/xai-grok-version/Cargo.toml`、`xai-grok-pager/Cargo.toml`、
  `xai-grok-pager-bin/Cargo.toml`、`xai-grok-shell/Cargo.toml`（lockstep 0.4.0）
- `crates/codegen/xai-grok-pager/npm/chaos/package.json`（npm 元包，版本跟 crate 版本线；
  六个 `chaos-<平台>/package.json` 的版本由
  `crates/codegen/xai-grok-pager/npm/chaos/scripts/assemble-platform-packages.js`
  打包时按元包盖写，仓库里的值是占位，不必手改）
  - **曾知的不一致（2026-10-04 复核：仓库侧已修）**：元包 `optionalDependencies` 里六个平台包
    曾钉在 `0.2.121`，0.3.1 那一跳就没跟着改；而 assemble 脚本会把平台包盖成元包版本，两者对
    不上，`npm install chaos-code@<新版本>` 会去要一个没发布过的平台包版本。现在
    `scripts/ci/check-versions.sh` 把「元包 = 六个平台包 = 六条钉版 = Cargo」钉成一条命令，
    CI 与 `scripts/verify-in-docker.sh` 都跑（2026-10-04 实测三者一致于 `0.4.2`）。仍未解决的是
    registry 侧：`chaos-code-win32-{x64,arm64}` 被 npm 的安全占位包占着，`0.4.2` 从未发布。
- `CHANGELOG.md`（仓库根，fork 中文）
- `crates/codegen/xai-grok-shell/CHANGELOG.md` + `changelogs/**`（fork 版本线）
- `crates/codegen/xai-grok-shell-base/src/util/changelog.rs`（CDN base / 缓存路径）

## 7. 遥测弱化
- `crates/codegen/xai-grok-shell/src/agent/otel_gate.rs`
- 其它强制遥测点（上游若重新打开，需要评估）

## 8. 已移植项的再核对
- `crates/codegen/xai-grok-workspace/src/session/git.rs`（默认分支检测，两边都改）
- `crates/codegen/xai-grok-markdown/**`（表格换行）
- `crates/codegen/xai-sqlite-journal/src/lib.rs`（busy retry）

## 9. Chaos engine fork layer
- `Cargo.toml`（workspace members 的 fork 区段）
- `crates/codegen/chaos-engine/**`

2026-11-14：Web/GUI 线整体废弃，`frontend/zcode/**`、`xai-grok-web/**` 与
`zcode-rpc-protocol` 已从仓库删除；原先的 Web 宿主与 RPC 桥不再属于需要维护的
fork layer。2026-11-19：桌面宿主 crate `xai-grok-desktop` 也已删除，本项目不再有
桌面端目标；剩余 fork 层只有 `chaos-engine`。

## 10. 文档
- `crates/codegen/xai-grok-pager/docs/**`（中文；上游新增章节视情况补译）
- `crates/codegen/xai-grok-pager/docs/user-guide/**`（27 篇指南，`include_str!` 进二进制，
  首次启动解包到 `~/.chaos/docs/user-guide/`）
- `scripts/check-doc-l10n.py` + `scripts/check-doc-l10n-selftest.py`（中文化不变量与自测）
- `scripts/doc-cell-glossary.tsv`、`scripts/doc-span-removals.tsv`（词典与已声明删除）
- `scripts/l10n-guard.sh`（收尾硬门：regressed / shrunk / fortress-breach）
- `sync/doc-l10n-conventions.md`（中文化写作与执行约定）
- `sync/doc-claims-verification.md`（指南断言逐条核对结论）
- `sync/doc-l10n-progress.md`（逐章进度与恢复点）

## 10. 内置模型目录（BYOK 空目录，2026-09 新增）
- `crates/codegen/xai-grok-models/default_models.json` — 必须保持
  `{"default": "chaos-default", "models": []}`；上游 merge 冲突一律取本侧空目录，
  **禁止带回 grok 模型**（上游 tip 含 grok-4.6 等条目）
- `crates/codegen/xai-grok-models/src/lib.rs`（空目录 + 中性兜底 slug 语义）
- `crates/codegen/xai-grok-shell/src/util/config/resolve/features.rs`（`remote_fetch`
  代码默认必须为 **false**，与 CHAOS.md / user-guide 文档一致；上游默认 true 不合入）
- 守卫测试：`bundled_default_models_catalog_is_empty`（`agent/config.rs`）、
  `remote_fetch_defaults_to_false_when_absent`（`features.rs`）——merge 后必跑

## 11. `.chaos/` 项目级目录扫描优先级（2026-12-15 新增）

CHAOS.md 承诺项目级配置双读且「同名时 Chaos 优先」，但引擎去重是**先见者胜**：
扫描顺序里 `.chaos` 必须排在 `.grok` 前面，承诺才成立。2026-12-15 前的实况是
skills 启动扫描根本不含 `.chaos`、动态发现与 hooks/agents/plugins 同样缺失或次序
颠倒——文档为真、代码为假。本层让 `.chaos` 在所有项目级扫描中先行：

- `crates/codegen/xai-grok-config/src/compat.rs`：`skill_config_dirs()` =
  `[".chaos", ".grok", ".agents"]`（claude/cursor 仍按开关门控）
- `crates/codegen/xai-grok-tools/src/implementations/skills/discovery.rs`：动态发现
  顺序同上；测试 `discover_skills_for_paths_lists_chaos_before_grok`
- `crates/codegen/xai-grok-hooks/src/discovery.rs`：项目源加入 `.chaos/hooks` 且先于
  `.grok/hooks`；测试 `project_sources_include_chaos_hooks_before_grok`
- `crates/codegen/xai-grok-agent/src/discovery.rs` +
  `src/config.rs` + `src/plugins/discovery.rs`：`.chaos/agents` 先于 `.grok/agents`，
  `scope_from_path` 识别 `.chaos/agents`，项目插件目录含 `.chaos/plugins`；测试
  `test_chaos_agents_discovered_and_win_same_name_over_grok`
- `crates/codegen/xai-grok-shell/src/config/watcher.rs`：`VENDOR_CONFIG_ROOT_NAMES`
  含 `.chaos`
- 上游 merge 时这些点属于「两侧都会改」的高冲突区：上游若重排扫描表，保留
  `.chaos` 首位再手工合流，禁止整段取 theirs。

