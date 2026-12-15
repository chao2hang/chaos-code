---
name: chaos-release-checklist
version: 1.0.0
description: "Chaos 发版链路的硬性检查清单：版本号唯一可信源、四处 lockstep、CHANGELOG、安装器实验室、签名与 SBOM。用于准备发版、打 tag、核对版本一致性或排障发布流水线。"
when-to-use: "当用户要『发版』『发 release』『打 tag』『对齐版本号』『发 npm 包』，或发布流水线红了要排查时使用。"
---

# Chaos 发版链路

## 版本号：一个数字，多处同步

唯一可信源是 `crates/codegen/xai-grok-pager/npm/chaos/package.json` 的 `version`：`release.yml` 的 resolve-version 读它，它决定 tag、二进制里的 GROK_VERSION 与 npm 各包版本。发布前必须过 lockstep 检查：

```bash
python3 scripts/ci/check-version-lockstep.py
```

它逐项核对：六个平台包子版本与元包 optionalDependencies 的 pin、`xai-grok-pager` / `xai-grok-pager-bin` 两个 crate 的版本、`CHANGELOG.md` 的 `## <版本>` 节。两个 crate **故意不跟随**发布版本（`chaos-engine` 按其协议版本、`xai-grok-update` 沿用上游编号）——把它们"对齐"不是修复，检查也不会要求。

## 发布链路（按顺序）

1. `CHANGELOG.md` 顶部新增 `## <版本>` 节；版本号写进 `crates/codegen/xai-grok-pager/npm/chaos/package.json`。
2. 打 tag 前确认 `scripts/verify-gates.sh --with-build` 全绿，且 `TODO.md` MT-1（发布链路正确性）阻断项清零。
3. `release.yml` 流程：resolve-version → signing-preflight → build（六平台矩阵）→ package（SHA256SUMS + ed25519 签名 + SBOM 附到 Release）。
4. 发布后核验真实产物的签名链：

```bash
scripts/verify-release-signature.sh --tag <tag>
```

它会额外验证两件事：一字节损坏的同产物必须被拒、无密钥构建必须拒绝而不是放行。

5. 安装器与 npm 的独立实验室（发布物料有变时必须跑并留档）：

```bash
scripts/install-sh-in-docker.sh
scripts/install-integrity-in-docker.sh
scripts/npm-install-in-docker.sh
```

npm 的两个 Windows 平台包未发布时 `npm-install` 实验室会红：那是发布动作待执行，不是仓库缺陷，详见 `CONTRIBUTING.md`「Running the installers the way a user does」。

## 发不出去时先查这里

- 第一次 `v0.4.0` 没发出去的事故与原因：`TODO.md` §9。
- npm 发布步骤「假成功」的既有问题：`TODO.md` §9.3。
- 签名密钥生成、轮换与 `CHAOS_SIGNING_PUBLIC_KEY` 的影响：`docs/release-signing.md`。
- 安装器三脚本（install.sh / install.ps1 / install.bat）的资产名与签名策略各有独立夹具，见 `scripts/ci/` 下 `test-installer-*.py`。
