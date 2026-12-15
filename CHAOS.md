# Chaos AI 编码助手

Chaos 是终端 AI 编码助手，只提供 TUI，不提供浏览器 UI。模型、接口地址和密钥均由用户自行配置：Chaos 不提供
`login` / `logout` / `/login` 命令，也不会为了调用模型去做 xAI 登录——聊天请求
只使用你在 `config.toml` 里配置的 Provider 和密钥。

> **关于 `auth.json`（准确说明）**：上游继承下来的 `AuthManager` 仍在代码中，
> 且会在启动时构造一次，因此**会读取** `<GROK_HOME>/auth.json`（以及 `GROK_AUTH`、
> `GROK_AUTH_PATH` 环境变量）。若其中存在未过期的 OIDC 凭据，trace 上传、反馈提交、
> 会话分享等**可选**功能会使用它。若该文件不存在，读取失败会被忽略，不影响正常使用。
> 如果不希望 Chaos 接触这些凭据，删除 `~/.grok/auth.json`，或把 `$CHAOS_HOME`
> 指向一个不含该文件的目录。

## 遥测默认关

Chaos **默认不发送任何遥测**。产品遥测（mixpanel / events）、GCS trace
上传、外部 OTEL 三条链路**全部默认关闭**，且互相独立。

完整策略（优先级解析、字段清单、怎么永久关）见
[`docs/telemetry-policy.md`](docs/telemetry-policy.md)。
快速关法（任选其一）：

```toml
# ~/.chaos/config.toml 或项目 .chaos/config.toml
[features]
telemetry = false

[telemetry]
trace_upload = false
```

```sh
export GROK_TELEMETRY_ENABLED=false
export GROK_TELEMETRY_TRACE_UPLOAD=false
```

## 安装与启动

**推荐：GitHub Release 预编译二进制**（不依赖 Node / npm）。完整说明与 Windows
`install.bat`（无需 `iex`）见根目录 [README.md](README.md#安装)。

```sh
# macOS / Linux
curl -fsSL https://raw.githubusercontent.com/chao2hang/chaos-code/main/scripts/install.sh | bash
# 国内网络慢/超时：加 CHAOS_CN=1 或 CHAOS_GITHUB_MIRROR=https://ghfast.top
# curl -fsSL .../install.sh | CHAOS_CN=1 bash
# 当前会话需先把 bin 放进 PATH（curl|bash 不会改父 shell）
export PATH="$HOME/.chaos/bin:$PATH"
chaos --version
# 或: ~/.chaos/bin/chaos --version

# Windows PowerShell
# $env:CHAOS_CN = "1"   # 国内加速
# irm https://raw.githubusercontent.com/chao2hang/chaos-code/main/scripts/install.ps1 | iex

# Windows cmd（无需 iex）
# set CHAOS_CN=1
# curl -L -o "%TEMP%\install-chaos.bat" https://raw.githubusercontent.com/chao2hang/chaos-code/main/scripts/install.bat && "%TEMP%\install-chaos.bat" --cn
```

更新：`chaos update`（默认从本仓库 Releases 拉取）。

npm（可选，包名 **`chaos-code`**）：`npm i -g chaos-code`。装不上请用 Release。
维护者发版见 [`npm/PUBLISH.md`](crates/codegen/xai-grok-pager/npm/PUBLISH.md)。

### 从源码构建

环境要求：Rust（见 `rust-toolchain.toml`）、DotSlash 和 `protoc`。在仓库根目录执行：

```sh
cargo build -p xai-grok-pager-bin --release
./target/release/chaos
./target/release/chaos --version
```

开发模式：

```sh
cargo run -p xai-grok-pager-bin
```

包名仍为上游 `xai-grok-pager-bin`，**产出二进制名为 `chaos`**。请勿使用
`https://x.ai/cli/install.sh`（那是官方 `grok` 安装脚本）。

## 配置文件

用户配置目录解析顺序（**不会自动复制或覆盖**任一侧已有文件）：

1. 环境变量 `$CHAOS_HOME`（优先）
2. 环境变量 `$GROK_HOME`（兼容旧文档 / 测试夹具）
3. 若 `~/.chaos` 目录已存在 → 使用它
4. 否则若 `~/.grok` 目录已存在 → 继续使用它（兼容已有会话、skills、MCP、沙箱）
5. 否则默认使用 `~/.chaos`（全新安装；首次写入时创建）

因此旧用户可继续用 `~/.grok/config.toml`；新安装写入 `~/.chaos/`。若要主动迁到 Chaos 目录，自行复制/移动配置到 `~/.chaos` 即可，程序不会改写 `~/.grok`。

**项目级**配置同样双读，不会覆盖任一侧：

| 路径 | 说明 |
|------|------|
| `.chaos/config.toml` / `.grok/config.toml` | 项目 MCP、plugins、permission 等 |
| `.chaos/skills/` / `.grok/skills/` / `.agents/skills/` | 项目 skills（同名时 Chaos 优先；三处都会读取，顺序 `.chaos` → `.grok` → `.agents`，同名排后者不生效） |
| `.chaos/hooks/` / `.grok/hooks/` | 项目 hooks |
| `.chaos/agents/` / `.grok/agents/` | 项目 agent 定义 |
| `.chaos/plugins/` / `.grok/plugins/` | 项目 plugins |
| `.chaos/sandbox.toml` / `.grok/sandbox.toml` | 项目沙箱配置 |

推荐使用 `model_providers` 复用同一提供商的连接和认证设置，再用 `model` 定义具体模型。
密钥优先放在环境变量中，不要把密钥提交到 Git。

**内置模型目录为空。** Chaos 不会预装任何产品模型，也不会在启动时自动从
xAI 拉取目录。`/model` 列表只来自你在 `config.toml` 里写的 `[model.*]`。
默认 `[features] remote_fetch = false`；只有你显式打开并配置了
`[endpoints]` 的模型列表地址时，才会尝试在线拉取。请至少配置一个模型，
并用 `[models] default = "…"` 指定默认 catalog 键（与 `[model.<key>]` 的键一致）。

### OpenAI 兼容协议

```toml
[model_providers.openai]
base_url = "https://api.openai.com/v1"
api_backend = "responses" # 也可使用 "chat_completions"
auth_scheme = "bearer"
env_key = "OPENAI_API_KEY"

[model.gpt-5]
model = "gpt-5"
name = "GPT-5"
model_provider = "openai"
context_window = 400000
max_completion_tokens = 32768
```

兼容网关、OpenRouter、Ollama、vLLM 等服务时，只需替换 `base_url`、模型名和密钥环境变量。

### Claude 兼容协议

Claude 原生 Messages API 使用 `x-api-key`，不能按 OpenAI Bearer 方式发送：

```toml
[model_providers.anthropic]
base_url = "https://api.anthropic.com/v1"
api_backend = "messages"
auth_scheme = "x_api_key"
env_key = "ANTHROPIC_API_KEY"

[model_providers.anthropic.extra_headers]
anthropic-version = "2023-06-01"

[model.claude-sonnet]
model = "claude-sonnet-4-5"
name = "Claude Sonnet"
model_provider = "anthropic"
context_window = 200000
max_completion_tokens = 16384
```

启动前设置密钥：

```sh
export OPENAI_API_KEY="你的密钥"
# 或
export ANTHROPIC_API_KEY="你的密钥"
```

模型级配置会覆盖 Provider 默认值。`extra_headers` 按 header 名大小写不敏感地逐项合并，
因此模型增加一个 header 时不会丢失 Provider 的 `anthropic-version`。

### 请求客户端档案

同一个 Chaos 工具可以为不同模型或调用场景标记为不同的请求客户端。查看内置档案：

```sh
chaos clients
chaos clients --json
```

当前提供：`claude-code`（别名 `claude`、`anthropic`）、`codex`（别名 `openai`）、
`grok-build`（别名 `grok`）和 `workbuddy`（别名 `wb`）。临时选择档案：

```sh
chaos --client codex --model gpt-5
chaos -p "分析这个项目" --client claude-code
chaos agent --client grok-build stdio
```

也可以在 `config.toml` 设置全局默认值，或按模型设置：

```toml
[clients]
default = "codex"

[model.claude-sonnet]
model = "claude-sonnet-4-5"
model_provider = "anthropic"
client = "claude-code"
```

选择优先级为显式 `--client`、`[model.<id>] client`、`[clients].default`；外部 ACP
客户端提供的身份会优先于配置默认值。档案修改请求身份（`User-Agent` 和
`x-grok-client-identifier`）以及任意附加请求头，但不会自动替换模型的 endpoint、协议或
认证密钥；这些仍由 `[model.*]`、`[model_providers.*]` 和环境变量决定。

#### 附加请求头

每个档案都可以携带任意请求头（包括密钥类头），有两种写法：

- `extra_headers`：静态头，值原样写入每个请求。
- `env_http_headers`：值为环境变量名，在构建请求时读取该环境变量再注入，避免把密钥落盘。

自定义档案写在 `[clients.custom.<id>]`：

```toml
[clients.custom.my-workbuddy]
name = "My WorkBuddy"
protocol = "chat_completions"
auth_scheme = "bearer"
env_key = "X_AI_API_KEY"
client_identifier = "workbuddy"
user_agent = "WorkBuddy/5.3.5 WorkBuddy/5.3.5 CLI/2.115.0"

[clients.custom.my-workbuddy.extra_headers]
"x-ide-name" = "WorkBuddy"
"x-domain" = "www.codebuddy.cn"
"x-codebuddy-request" = "1"

[clients.custom.my-workbuddy.env_http_headers]
"authorization" = "WORKBUDDY_TOKEN"
```

内置档案也可以用 `[clients.overrides.<id>]` 增量覆盖或追加头。例如让内置 `workbuddy`
带上真实的 CodeBuddy 静态头，并从环境变量注入令牌：

```toml
[clients.overrides.workbuddy.extra_headers]
"x-ide-name" = "WorkBuddy"
"x-ide-type" = "WorkBuddy"
"x-ide-version" = "5.3.5"
"x-stainless-lang" = "js"
"x-stainless-runtime" = "node"
"x-stainless-runtime-version" = "v22.21.1"
"x-stainless-os" = "Windows"
"x-stainless-arch" = "x64"
"x-stainless-package-version" = "6.25.0"
"x-domain" = "www.codebuddy.cn"
"x-product" = "SaaS"
"x-requested-with" = "XMLHttpRequest"
"x-codebuddy-request" = "1"

[clients.overrides.workbuddy.env_http_headers]
"cookie" = "WORKBUDDY_COOKIE"
```

> 注：内置 `workbuddy` 已默认内置上述 `x-ide-*` / `x-stainless-*` / `x-domain` 等静态头，
> 这里的覆盖写法用于按需修改或补充（例如密钥、cookie 等敏感头建议放到 `env_http_headers`）。
> 同名头以档案显式配置为准，逐键覆盖模型/Provider 的同名头。

在交互界面输入 `/client` 也可以打开客户端弹窗，选中档案后在「请求头」一栏逐条
新增、编辑或删除静态头与环境变量头（按 `a` 新增、`d` 删除、`e` 切换静态/环境变量）。

## Token 用量

在交互界面输入：

```text
/usage
```

Chaos 会显示本次会话的输入、输出、缓存命中、推理 Token、总 Token、模型调用次数、
API 耗时及按模型汇总。提供商没有返回价格时，费用显示为不可用，但 Token 仍会正常统计。

输入 `/context` 可查看当前上下文窗口占用和分类明细。无头模式的 JSON 输出也包含用量字段。

## 动态上下文裁剪

Chaos 的动态上下文裁剪采用“原始历史不变、请求前生成选择性投影”的方式：

- 只压缩已经闭合的旧区间，不修改可恢复、回退和分叉所依赖的原始会话历史。
- 用户原始需求、项目指令、当前目标、近期轮次和进行中的工具调用默认受保护。
- 压缩块可以嵌套；新摘要会继承被合并的旧摘要，避免重复压缩导致信息静默丢失。
- 区间必须有序且不能重叠，部分覆盖已有压缩块会被拒绝。
- 统计使用“原 Token 减去摘要 Token”的净节省量。

模型驱动的裁剪默认关闭，需要显式开启：

```toml
[compaction]
strategy = "both"    # "threshold"（默认）| "dynamic" | "both"
```

- `threshold`（默认）：只按上下文百分比全量压缩，不提供 `compress` 工具、不注入裁剪提醒。
- `dynamic`：只提供 `compress` 工具、裁剪提醒与自动策略，不再按百分比自动全量压缩。
- `both`：两者共存——日常精细裁剪，高水位仍保留全量压缩兜底。

开启后，上下文占用达到 30% 时注入一条带历史索引（`m0001` 形式）的中文提醒，其中列出可压缩的
旧区间建议；达到 90% 时改为隔轮重发的紧急提醒；长时间没有新的用户输入时按轮次注入迭代提醒。
阈值与频率可在 `[dcp]` 调整（`min_context_limit`、`max_context_limit`、`nudge_frequency`、
`nudge_force`、`strategies_enabled`、`purge_errors_turns`）。`compress` 支持一次提交多个有序
区间，提交前会在本地重新计算 Token、检查受保护项及工具调用/结果配对；任一区间不合法时整批不
生效。默认受保护的内容是最近 3 轮、真实用户消息，以及 `write`、`edit`、`task`、`skill`、
`todowrite` 的调用与结果。

压缩块保存在会话目录的 `selective_compaction.json`。恢复会话时用同一套校验重新套用：历史已经
变化（回退、截断）的块会被丢弃，其余块照常生效。`/context` 中的“动态裁剪节省”显示当前请求投影
累计节省的 Token。

该实现根据公开行为独立设计，没有复制 AGPL 项目的源码或提示词。

## 常见错误

模型返回 401/403 时，请依次检查：

1. `env_key` 指向的环境变量是否存在且非空。
2. `base_url` 是否包含正确的 API 版本路径。
3. OpenAI 是否使用 `auth_scheme = "bearer"`。
4. Claude 是否使用 `api_backend = "messages"` 和 `auth_scheme = "x_api_key"`。
5. Claude 请求是否包含 `anthropic-version`。

Chaos 不提供 `login`、`logout` 或 `/login` 命令。认证失败应修正当前模型的 Provider 配置。
