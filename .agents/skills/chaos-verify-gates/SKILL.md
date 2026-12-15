---
name: chaos-verify-gates
version: 1.0.0
description: "在本仓库（chaos-code）里自证一次改动：跑哪个验证回路、什么算覆盖、证据怎么写。覆盖 scripts/verify-gates.sh 快回路（--list/--only/--with-build 与 NOT COVERED 规则）、scripts/verify-in-docker.sh 容器门禁、平台脚本、定向 cargo check/test，以及 docs/verification/ 证据日志的格式惯例。"
when-to-use: "当任务要求『验证改动』『跑门禁』『提交前自检』『这个改动算不算完成』，或用户问『怎么验证』『跑哪些检查』『为什么 NOT COVERED』时使用。"
---

# Chaos 仓库：改动自证工作流

本仓库的验收标准是 `TODO.md` §1.2 的完成定义：fmt/check/clippy/相关测试全绿，安装器与发布脚本过对应检查，TUI 变更须真实终端验证。本技能是该定义的执行手册。

## 验证回路（从快到慢）

| 回路 | 命令 | 适用 |
|---|---|---|
| 单条 gate | `scripts/verify-gates.sh --only <label>` | 只关心一个守卫（秒级） |
| host 快回路 | `scripts/verify-gates.sh` | 全部非构建 gate（分钟级） |
| host 全量 | `scripts/verify-gates.sh --with-build` | 加 cargo check/clippy/test |
| 容器单 gate | `scripts/verify-in-docker.sh --only 'cargo clippy'` | 热卷约 3 分钟 |
| 容器全量 | `scripts/verify-in-docker.sh --full` | 全套（含测试） |
| 平台 | `scripts/test-platform.sh`（macOS/Linux）、`scripts/test-platform.ps1`（Windows） | 平台专属代码路径 |

`--list` 先看有什么 gate，`--only` 可重复、支持片段匹配；匹配不到任何标签会以退出码 2 拒答，不会空跑后误报绿。

## NOT COVERED 规则（最容易踩的坑）

diff 含 `*.rs` / `*.toml` / `*.lock` 而跳过构建 gate 时，host 快回路以 `NOT COVERED` 退出 1——它拒绝为没编译过的树出具绿结论。此时二选一：补 `--with-build`，或在交付说明里明确哪些文件没有编译验证。`--allow-unbuilt-changes` 只在有意不编译时使用，且总结仍会报告未编译的改动文件数。历史教训见 `docs/ci-test-debt.md`。

## 定向 Rust 验证

```bash
cargo check -p <crate> -j 4
cargo test -p <crate> --lib -j 4
cargo test -p <crate> --lib -j 4 -- <module_filter>
```

WSL / 低内存机器强制 `-j 4`（单 crate 迭代可 `-j 2`）：并发 cargo build 会打爆 vmmem，详见 `CONTRIBUTING.md`「Low-memory builds」。

## 证据日志惯例（docs/verification/）

1. 文件名 `<主题>-<YYYY-MM-DD>.log`，格式与该目录下已有日志一致：标题写结论与日期，小节按 `== N.` 编号。
2. 每个命令以 `$ ` 前缀逐字引用，输出原样粘贴；写明当时的 commit 与脏树状态。
3. **先写日志、再在文档里引用它**：`CHANGELOG.md` / `TODO.md` 引用不存在的日志路径会被 `scripts/ci/check-doc-path-refs.py` 直接打红。
4. 明示不覆盖面：哪个平台没跑、哪些测试没执行、什么条件下结论不成立。
5. 文档与日志里写下的命令会被 `scripts/ci/check-evidence-commands.py` 逐条校验——解释器要匹配文件扩展名、命令引用的路径必须存在。

## 交付前清单

- [ ] `scripts/verify-gates.sh` 全绿；diff 含 Rust/TOML/lock 时 `--with-build` 全绿
- [ ] Rust 改动另有定向 `cargo check` / `cargo test` 结果
- [ ] 证据已按惯例记录（如适用）
- [ ] TUI 改动另走 chaos-tui-verification 技能
- [ ] 发版物料变更另走 chaos-release-checklist 技能
