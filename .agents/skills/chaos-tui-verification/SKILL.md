---
name: chaos-tui-verification
version: 1.0.0
description: "Chaos TUI 变更的真机验证流程：真实终端操作、共享状态的所有读取界面、窄/宽终端、PTY 真机测试与中文化保护。本仓库完成定义第 5 条的执行手册。"
when-to-use: "当改动涉及 TUI（视图、布局、文案、快捷键、渲染、滚动、弹窗、状态栏），或任务要求『验证界面』『冒烟 TUI』『检查中文回退』时使用。"
---

# Chaos TUI 变更验证

本仓库完成定义（`TODO.md` §1.2 第 5 条）要求：TUI 变更必须在**真实终端**里操作验证，不能只看快照；涉及共享状态时验证**所有**读取该状态的界面；布局变更验证**窄终端和大终端**。

## 1. 真机 PTY 测试

真机测试基建在 `crates/codegen/xai-grok-pager-pty-harness`：portable-pty 拉起真实 chaos 二进制，终端仿真器对转义序列流做断言（OSC 8 超链接、OSC 52 剪贴板、鼠标序列都有专用断言）。

改动 TUI 后先跑冒烟族：

```bash
scripts/pty-smoke.sh
```

等价的手动形式（冒烟族全部 `#[ignore]`，须显式 `--ignored`）：

```bash
cargo test -p xai-grok-pager-pty-harness --test pty_e2e_smoke -- --ignored --test-threads=4
```

滚动正确性矩阵（`tests/scroll_matrix_curated.rs`，同为 `#[ignore]`）没有接进 CI，改动滚动相关代码时按测试名单独跑：`cargo test -p xai-grok-pager-pty-harness --test scroll_matrix_curated -- --ignored --test-threads=4`。

## 2. 中文化保护（上游合并后必跑）

上游合并把中文 UI 冲回英文，是本分叉发生过多次的真实事故（曾靠 60 文件的大回滚兜底）：

```bash
bash scripts/l10n-guard.sh --before main --after HEAD
```

`regressed` / `shrunk` / `fortress-breach` 任一非空都必须手工恢复中文再交付，登记 allowlist 救不了 `regressed`。文档侧死链检查：

```bash
python3 scripts/check-doc-l10n.py --links --glob 'crates/codegen/xai-grok-pager/docs/**/*.md'
```

改了标题就同提交改齐所有入链——翻译改标题会换锚点，死链历史上烂过整轮才发现。

## 3. 平台与终端宽度

- 平台专属路径（沙箱、PTY、更新器）跑对应入口：`scripts/test-platform.sh`（macOS/Linux）、`scripts/test-platform.ps1`（Windows），日志留档。
- 布局改动在 50 列窄终端与全宽终端各验一遍（PTY harness 默认 50×120，可覆盖）。
- Windows 侧注意：沙箱只有 Job Object（进程树可杀），文件/网络不设防，别假设有等价的内核级隔离。

## 4. 手工冒烟清单（DoD 第 5 条的最低集）

启动 TUI → `/` 斜杠菜单中文 → 设置/扩展弹窗开关 → 欢迎页 logo 与更新日志 → 状态栏与滚动回溯。改了哪个界面就把该界面的正常态、空态、错误态各过一遍。
