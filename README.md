# AI Portable（Windows x64 开发版）

将 Codex、Antigravity 启动适配器、包内工具和运行状态放在同一目录的便携项目，面向 **Windows x86-64、Windows PowerShell 5.1、本地 NTFS**，不支持 32 位 Windows。当前主客户端与 Code Mode Host 均为官方 **0.177.3**，用于文字与 Agent 工作，保留配套执行、搜索和沙箱组件，不包含语音聊天资源；来源和摘要见 [运行包清单](tool/runtime-manifest.json)。

默认面向 DBA 日常工作、爬虫与数据处理，也保留 Python 开发和调试能力。Python、Node 及已有文档/自动化运行依赖留在包内；Go 编译仍交给独立项目的手动 GitHub Actions，不预装 Go 编译器。Python EXE 打包已按用户授权恢复历史 PyInstaller，由 AI 直接调用包内 Python 的原生模块按任务使用，46339941069 的开发候选已在实际 Windows 受限 documents 任务完成最小 onedir EXE 构建、运行及清理；其他打包任务仍须按需验收。

**`D:\Codex` 只是常用位置，不是固定路径。** 解压到其他本地目录后，启动器从自身位置确定包根，重新设置工具、配置、用户状态、缓存和临时目录。正式发行的实际验证范围与来源见对应 Release；附件须上传回读校验。真实账号、在线 Agent/Host 和跨电脑迁移仍需本机验收。

## 从统一入口开始

本分支生成 `AI-Portable-r1-windows-x64.zip` 开发工件。r1 是便携包修订号。下方历史 Release 只含 Codex，尚未发布双核心正式版。请解压到新的本地 NTFS 目录，保留完整目录结构。

双击 **启动AI.bat**，按 **1** 使用原 Codex 菜单，按 **2** 进入 Google Antigravity，按 **0** 退出。两个二级菜单的首屏可按 0 返回。再双击一次即可用另一核心，各自保留一个实例。两个窗口共享 `work`，可分别打开不同项目。同时编辑同一文件请自行协调，历史会话不会跨核心复制。

| 任务 | 命令 |
| --- | --- |
| 原有自动化 | 将旧脚本中的启动文件名换为 `启动AI.bat`。不带核心选择器的非空参数仍走 Codex。 |
| Codex 官方登录 | `启动AI.bat --codex login` |
| 显式使用设备码 | `启动AI.bat --codex login --device-auth` |
| Google 环境检查 | `启动AI.bat --antigravity --antigravity-check` |
| 安装或验证 Google CLI | `启动AI.bat --antigravity --version` |
| Google 登录、状态、退出 | 在 `启动AI.bat --antigravity` 后分别加 `login`、`login --status`、`logout` |
| Google 继续会话 | `启动AI.bat --antigravity --continue` |

### Google Antigravity 1.5.29

首次需要核心时从 Google 下载到包内临时文件，通过 [固定 SHA-512](tool/antigravity-core.json) 后才安装到 `bin/agy.exe`。下载依赖 Windows 自带 curl，失败可在菜单 9 设置代理再试。已安装文件不匹配时停止，保留原件。确认所有 Google 窗口已关闭后移走损坏文件再重试。Codex 不依赖此次下载。

菜单 1 开始，2 继续，3 列出会话，4 手动登录，5 查状态，6 切换账号，7 退出账号，8 设置模型、思考等级及运行模式，9 设置代理，W 选择或创建 work 下的项目目录，I 检查环境。模型按 Google 账号可用名称填写，留空使用官方默认。启动请求官方 `--sandbox`，实际权限由 CLI 和 Windows 决定。Google 代理也传给授权的任务子进程，浏览器任务仅支持 HTTP 和 SOCKS5。代理与偏好写入 `antigravity/home/menu.json`。仅提供 Google 官方账号，未接入 API、第三方网关或导入账号。

登录时手动复制 `agy login --no-browser` 提供的网址，按官方提示把授权码粘贴回原终端。Ctrl+C 取消，最长等待 10 分钟。已登录时由 CLI 恢复和刷新。非交互任务缺少登录时返回错误。专属用户目录为 `antigravity/home`，官方文件由 CLI 管理。启动时设置 `AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1`，不导出或转换 Google 凭据。尚未用真实账号证实完全避开 Windows 凭据管理器，换机可能需要重新登录。切换或退出前应考虑同一 Windows 用户的其他 Google CLI 会话。

### 更新与写入范围

通过统一入口运行时，Codex 关闭启动更新检查，Antigravity 设置 `AGY_CLI_DISABLE_AUTO_UPDATE=true`。入口拒绝两个核心的 `update` 和 Google 的 `install` 子命令。Google 首次下载只补齐固定版本。更新请使用经校验的新整包，勿单独替换 EXE。直接运行原生程序、在原生界面内部执行命令或从任务终端自行安装软件会脱离部分入口控制。

包内重定向涵盖受管理的配置、工作区、缓存及临时目录。Windows 服务、系统日志、证书缓存、凭据管理器和用户自行选择的授权浏览器可能在包外留下数据。实际文件访问还取决于任务授权和系统权限，环境变量不能提供文件系统级隔离。

### 共享与维护

- `tool`、`b01` 和 `home/skills` 只维护一份。Google 启动时在 `antigravity/home/.gemini/config/skills` 生成发现指引，引用原始文件，保留用户编辑。Codex 系统技能、专属插件及依赖其授权的路由不自动启用。
- 网页任务使用包内 Playwright 和 Chromium。共享的 `cache/browser/profile` 由浏览器任务锁独占，冲突时只需稍后重试该任务。网站登录资料独立于两种 AI 官方登录。个人授权浏览器不会被启动器接管。
- 两个核心各自持有独占文件锁。公共清理需要退出两个核心及浏览器任务，默认只选可重建缓存。完整重置沿用 Codex 旧范围，涉及共享工作区及浏览器，不能用来退出 Google 账号。
- 环境变量与目录分离并非操作系统级沙箱。直接运行官方 EXE、在官方 TUI 内重新认证或使用第三方扩展可能调用系统浏览器。请退出该流程，从本启动器重新授权。

## 历史 Codex 正式发行与下载

- **最新版 [v0.172.0-portable.4](https://github.com/rileyaaa/Portable/releases/tag/v0.172.0-portable.4)**：Windows x64，2026-12-06 重发：修复干净 Windows 的 PowerShell 5.1 启动与桌面子脚本加载，运行策略不传给 Codex 子进程；同时修复缓存误删、凭证保留、TOML 与包内工具路径。ZIP SHA-256：`43192b884dbfd8a808070bba18bf85d1c52a2819bd494a90ee55bc730ae172b3`。
- **前版 [v0.172.0-portable.3](https://github.com/rileyaaa/Portable/releases/tag/v0.172.0-portable.3)**：Windows x64，随包提供 Node.js 26.14.0、npm 11.21.3、独立 rg 16.0.0；Codex 自带 rg 15.2.0。ZIP SHA-256：`3fd804feecc7ad92f1d9053f04458793b8b54a536aa3e85bd3a08f6690e7d25c`。

两个版本均已正式发布。请从对应 Release 下载发行 ZIP 与同版 `SHA256SUMS`，不要把 GitHub 的 Source code ZIP 当作安装包。默认 PowerShell 7 模块隔离尚未完全确认，原生 ADB、交互式 Node REPL 和真实账号未实测。固定来源与三附件摘要见 [维护记录](DEVELOPMENT.md#正式发布索引)。

## Codex 使用说明

旧版 Codex 发行命名为 `Codex Portable <CodexVersion> - Portable r<N>`；同一客户端版本的打包更新递增便携修订。优先下载 [Releases](https://github.com/rileyaaa/Portable/releases) 中命名为 `Codex-Portable-版本-windows-x64.zip` 的发行附件，并用同次发布的 `SHA256SUMS` 核对摘要。客户发行包不包含第一方测试/夹具、CI、Git 配置、开发记录和打包器、用户运行数据；完整固定运行依赖和许可随包保留。GitHub 自动生成的 Source code ZIP 不等同于便携发行包。

新版官方 EXE、搜索程序和配套浏览器使用 Git LFS 管理。通过 Git 克隆后先执行 `git lfs pull`；使用源码 ZIP 时确认其中包含实际 EXE，而不是文本形式的 LFS 指针。缺少实际工件时按[工具文档](#工具更新与包内命令)取得并校验完整运行包。

1. 解压到独立目录，例如 `D:\Codex` 或 `E:\Tools\Codex Portable`。不要从压缩包、网络盘或 symlink/junction 路径运行。
2. 保留清单中的六个运行文件：主客户端、Code Mode Host、两个根目录沙箱助手、`codex-package.json` 和 `codex-path/rg.exe`，以及布局所需的 `codex-resources` 目录，不要只复制两个 EXE。
3. 按下文配置认证方式。使用自定义 API 时，需要接口地址、Key 和上游实际支持的模型名；官方账号可在启动菜单选择账号 JSON 或手动网页授权。 有 Key 的自订端点必须走 HTTPS；HTTP 仅限 127.0.0.1 和 ::1 两个本机回环 IP。不要在 URL 中放入账号密码或查询参数。
4. 双击 `启动AI.bat`，选择 1 后按菜单选择登录、思考等级、网络和代理。默认工作目录为包内 `work`。

日常和维护都通过 BAT 进入。BAT 会在创建运行目录前检查包根祖先，并在启动 PowerShell 前重定向用户目录与缓存；直接执行 `powershell -File ...` 可能在项目脚本接管前使用宿主缓存。

### Codex 的几个 EXE 分别做什么

这些程序来自同一官方版本，承担不同的运行职责：

| 文件 | 用途及保留理由 |
| --- | --- |
| `codex.exe` | 主客户端，必需。 |
| `codex-code-mode-host.exe` | Code Mode 工具执行进程，文字 Agent 也会用到；保留此能力就需要它，并且必须与主客户端匹配。 |
| `codex-command-runner.exe` | **提权 Windows 沙箱（elevated）**的命令执行助手；当前默认 unelevated 路径不调用它。 |
| `codex-windows-sandbox-setup.exe` | **提权 Windows 沙箱**的初始化助手；普通便携启动不因此自动提权或执行系统初始化。 |
| `codex-path/rg.exe` | Codex 自带的文件内容搜索程序，避免依赖宿主安装。 |
| `codex-voice-host.exe` 及语音资源 | 已按文字/Agent 用途移除；有效的 App 语音/听写开关保持关闭，TUI 语音快捷键解除绑定。上游 0.166.0 仍可显示 `/voice`，本包不支持该语音功能。 |

之前只有 Codex 和 Host 也能运行，是因为默认的 `windows.sandbox="unelevated"` 使用客户端内置的受限令牌执行路径。仍保留一对根目录沙箱助手，是因为 TUI 的 `/elevate-sandbox` 入口可达，不能靠普通配置可靠地移除；缺少助手时，上游还可能退回按文件名查找程序。保留包内匹配文件可避免该功能缺件及宿主程序回退。提权沙箱的系统级初始化需要另行明确授权。

当前为 0.177.3；运行组件的查找顺序须经发布前兼容检查确认，省略 `codex-resources` 中两份重复助手和语音组件。当前保留六个运行文件（体积及摘要以清单为准）；不含 `tool` 工具和用户状态。0.166.0 新增的独立 `codex-exec-server.exe` 属于可选服务端程序，本地文字/TUI/Agent 不依赖它，本包已将其及 `codex-package.json` 的 `execServer` 字段一并省略；官方 npm 包也采用这种精简布局。`codex.exe` 本身仍内置 `exec-server` 子命令，便携启动器会拒绝直接调用该入口；删除独立 EXE 不等于在二进制级别移除全部网络/远程代码。

交互界面、`resume` 和 `fork` 默认附带官方 `--no-daemon`，使用当前进程内的服务。0.166.0 共享后台服务禁止把状态目录放在其 CLI 包内，因此本包采用此模式保留包内 `home`；文字、Agent 和 Code Mode 仍可使用，共享后台服务功能不启用。若使用旧包遇到 `CODEX_HOME must be outside the source CLI package`，API 模式可临时通过 `.\启动AI.bat --portable-auth api --no-daemon` 启动；沿用此前已保存的认证使用 `--portable-auth last`，它不等同于 API 模式。恢复会话在相同参数后加 `resume --last`。

## 五个 BAT 入口

| 文件 | 用途与注意事项 |
| --- | --- |
| `启动AI.bat` | 日常受限启动。无参数默认显示菜单；带参数可执行 `exec`、`resume` 等允许的客户端命令。 |
| `启动Codex-维护模式.bat` | 有意修改包内脚本、工具、Skills、Plugins 或 MCP 时使用；扩大包内可写范围，扩展仍须明确选择后启用。 |
| `检查login_json.bat` | 检查 `login_json` 中待导入账号，生成包内 CSV 报告；会访问认证服务，网络失败不代表账号可删除；输入不可读、无法解析或指定索引不存在时保留原文件，不按失效凭证删除。 |
| `检查隔离.bat` | 报告初始化后的包内固定路径快照，区分正常目录、缺少、不是目录、无法验证。初始化可能已补建部分目录，不能反推启动前状态。双击仍只询问是否只读查看预设宿主残留位置，默认拒绝。不会删除宿主资料，也不追踪进程写入（`HOST_WRITE_MONITOR=NOT_RUN`）；零命中不等于没有包外写入。 |
| `清理缓存.bat` | 默认只清可重建的 Python 字节码、pip HTTP 和 npm 下载缓存；保留本地对话、认证、配置、工作文件及浏览器 Cookies / 网站登录。支持 `-WhatIf` 查看包内相对路径；确定后只处理清单中未变化的项目。运行中的包或浏览器拒绝清理。 |

命令行示例，在包根打开终端：

```powershell
.\启动AI.bat exec "检查当前项目"
.\启动AI.bat resume --last
.\codex.exe --version
```

带参数启动时，`CODEX_AUTH_MODE=menu` 默认使用 API；如需沿用上次选择，设为 `last`，或明确设为 `api`、`account_json`、`browser`。命令行显式 `--portable-auth <模式>`（或等号写法）即使不附加 Codex 子命令或提示词，也沿用原有非菜单认证路径；显式 `menu` 和普通无参数双击保留启动菜单。

## 目录与配置

| 位置 | 内容 |
| --- | --- |
| `env.ps1` | 长期默认配置；包含各变量的用途、默认值和适用模式。 |
| `env.local.ps1` | 可选的本机配置与私密值，仅允许受支持的纯数据赋值；不要提交或随包分发。 |
| `work` | 默认项目工作区。 |
| `home`、`sqlite` | Codex 配置、认证、会话和数据库状态；不要公开或整目录迁移给他人。 |
| `login_json` | 待导入的账号文件与检查报告，按凭据管理。 |
| `cache/browser` | 配套浏览器 profile、缓存和进程用户目录；任务退出与默认清缓存均保留，只有明确完整重置才按原规则清理。 |
| `cache`、`tmp`、`home-runtime`、`appdata` 等 | 包内缓存、临时文件及工具用户状态；部分路径会进一步指向本次会话目录。 |
| `tool`、`home/skills`、`home/plugins` | 工具、技能和插件。变量或目录存在不代表对应工具已安装。 |
| `Version_History` | 与根脚本同步的常用/YOLO 四份模式模板，以及独立账号格式转换子项目。 |

启动器先清理宿主继承的相关变量，再加载 `env.ps1` 和允许的 `env.local.ps1` 设置，处理菜单与命令行参数，最后生成 `home\config.toml`。**不要直接修改生成的 `config.toml` 保存长期设置。** 大部分 `CODEX_*` 是启动器接口，会转换成客户端配置，并非要求官方客户端识别同名变量。

`env.local.ps1` 只接受单行字符串赋值和注释，不执行表达式或变量插值。自定义 API 的基本示例：

```powershell
$env:CODEX_AUTH_MODE = "api"
$env:CODEX_PROVIDER_MODE = "custom_provider"
$env:CODEX_BASE_URL = "https://your-provider.example/v1"
$env:OPENAI_API_KEY = "替换为自己的Key"
$env:CODEX_MODEL = "上游实际提供的模型名"
```

不要使用 `CODEX_API_KEY` 代替 `OPENAI_API_KEY`，也不要只设置 `OPENAI_BASE_URL` 代替本项目的 `CODEX_BASE_URL`。包根、`PATH`、用户目录、缓存/临时目录及工具链路径受保护，不能在本机配置中覆盖。`CODEX_*` 仅接受启动器明确支持的设置；未经核对的原生调试、日志或安装路径变量会被拒绝，避免绕过包内路径限制。

### 终端显示模式

`CODEX_TUI_FULLSCREEN_TRANSCRIPT` 默认 `false`，在每次启动时生成 `tui.fullscreen_transcript = false`。需要启用 Codex 全屏转录视图时，在包根 `env.local.ps1` 添加：

```powershell
$env:CODEX_TUI_FULLSCREEN_TRANSCRIPT = "true"
```

改回 `"false"` 即使用终端 scrollback。修改在下次启动生效，非法布尔值会拒绝启动；命令行 `--no-alt-screen` 仍优先限制备用屏幕。启动器每次重新生成 `home\config.toml`，所以不要依赖 `/tui` 写入的设置在重启后保留。本开关不更改登录、模型、代理、普通/YOLO 权限或 `--no-daemon`。它是显示模式选择，不代表已证明或修复全部终端叠字问题。

### 常用功能设置

| 设置 | 默认行为与修改方式 |
| --- | --- |
| 登录菜单 | `CODEX_STARTUP_INTERACTIVE=true`；设为 `false` 后按配置启动，非法布尔值会报错。 |
| Provider | `CODEX_PROVIDER_MODE=custom_provider`；支持 `local_ollama`，默认本地地址为 `http://127.0.0.1:11434/v1`；账号登录由启动器选择 `official_chatgpt`。 |
| 模型 | `CODEX_MODEL=gpt-6-sol`。官方账号可在 `/model` 选择实际可用模型；中转站必须自行提供对应模型。 |
| 思考等级 | `CODEX_REASONING_EFFORT` 默认空，启动器在自定义/本地模式不显式覆盖，客户端仍可能采用模型目录默认；官方菜单读取客户端内置目录。目录不可用时 Sol/Luna 均默认 `medium`。 |
| 输入能力与上下文 | `CODEX_MODEL_MODALITIES=auto`、`CODEX_MODEL_CONTEXT_WINDOW` 留空。手动 `text`/`text_image` 或上下文数值仅用于自定义/本地模型兼容，官方账号使用官方目录。 |
| 模型指令文件 | `CODEX_MODEL_INSTRUCTIONS_FILE` 必须为包内普通单链接文件，相对路径基于 `home`；在 `env.local.ps1` 显式设为空会同时关闭旧指令文件自动发现。 |
| WebSocket | `CODEX_DISABLE_WEBSOCKET=true`。自定义接口确实支持时才改为 `false`；Ollama 固定 HTTP/SSE。 |
| Apps / Plugins | `CODEX_DISABLE_APPS=true`、`CODEX_ENABLE_PLUGINS=false`、`CODEX_ENABLE_PLUGIN_SHARING=false`。Plugins 须配置为 true 且本次启动带 `--portable-extensions`；Apps 还需要官方登录与连接器授权。 |
| 用户 MCP | `CODEX_PORTABLE_ALLOW_USER_MCP=false`，保留配置但不激活。须配置为 true 且本次启动带 `--portable-extensions`；维护模式不会自动启用。 |

自定义 API/本地 provider 使用标准 Responses 协议，生成包内当前模型目录以关闭 0.166.0 内置的内部 Responses Lite；模型名保持配置原值，官方账号使用原生目录。`CODEX_MODEL_CATALOG_JSON` 是输出路径，相对包根解析，不是导入任意模型目录的入口。其他 Provider header、query、状态栏等选项见 `env.ps1` 注释；需要 TOML 的选项使用单行 inline table。`CODEX_ENV_HTTP_HEADERS_TOML` 引用的自定义变量需在当前包 `env.ps1` 或 `env.local.ps1` 显式赋值，不回退到宿主同名变量；原必要系统/便携运行时变量白名单不变。

### 权限、联网与 Fast

根配置默认为 `CODEX_APPROVAL_POLICY=on-request`、`CODEX_SANDBOX_MODE=workspace-write`、`CODEX_SANDBOX_NETWORK_ACCESS=false`、`CODEX_FAST_MODE=false`。这些策略只能在 `env.ps1` 修改，不接受 `env.local.ps1` 覆盖。

正常模式主要开放 `work` 和受管理的会话临时目录；维护模式扩大到包内维护范围。`workspace-write` 主要限制写入，并不保证禁止所有包外读取；默认不扫描或处理宿主用户文件，需要包外任务文件时按用户授权的具体范围访问。Windows 系统程序、系统依赖及固定系统策略文件的存在性检查是必要系统访问。维护模式不自动授权包外操作。

联网开关控制 Codex 执行的本地命令，不限制模型 API 连接。Fast 与权限模式独立：关闭生成 `service_tier="default"`，开启生成 `priority`，实际可用性还取决于账号、模型和上游。以启动器的 `Fast`、`Approval`、`Sandbox`、`ShellNetwork` 输出确认本次配置。YOLO 仅用于明确选择的隔离无人值守场景；`danger-full-access` 要求与 `approval_policy=never` 配对，旧值 `untrusted` 已不支持。

`Version_History` 的常用两份文件与根文件相同；YOLO 使用同一启动器，保留 `strict`，将 approval/sandbox/network 分别设为 `never` / `danger-full-access` / `true`。YOLO 不再等待权限批准，但关闭了执行器的文件写入沙箱；包内路径设置仍保留，不能保证任意命令绝不越界。要求严格写入边界时使用常用模式。无人值守还需要可用认证及非交互命令，例如 `exec`，仅改变权限设置不会自动完成登录或跳过菜单。

### 代理与账号检查

代理桥沿用已验证的 HTTP/SOCKS 受控实现与回归；原 0.166.0 多轮修复记录保留在固定版本历史，不是当前 r2 的发布门禁。

代理默认关闭，可在菜单或 `CODEX_PROXY_ENABLED` 中开启。`CODEX_PROXY_PROTOCOL` 支持 `socks5` / `http`，默认端点为 `127.0.0.1:10808`；SOCKS5 默认通过包内 Python 的 HTTP bridge 使用，bridge 仅监听回环地址。

`CODEX_PROXY_BYPASS_MODEL=true` 默认让自定义模型接口直连；接口本身需要代理时改为 `false`。本地工具需同时满足联网开启、代理开启和 `CODEX_PROXY_FOR_SUBPROCESS=true` 才会继承代理。不要直接覆盖启动器生成的 `HTTP_PROXY`、`HTTPS_PROXY`、`ALL_PROXY`、`NO_PROXY`。

账号 JSON 检查的 `CODEX_LOGIN_JSON_PROXY_MODE` 支持 `auto`（先直连后代理）、`direct`、`proxy`。默认 HTTP 后端为包内 Python；连接超时 `CODEX_LOGIN_JSON_CONNECT_TIMEOUT_SEC` 默认 8 秒、最多 30 秒，Python 还受本次请求总限约束；PowerShell 后端仅支持整体超时，且不支持 SOCKS5。任务总限、并发和文件数分别由 `CODEX_LOGIN_JSON_JOB_TIMEOUT_SEC`（420）、`CODEX_LOGIN_JSON_THROTTLE`（12）、`CODEX_LOGIN_JSON_MAX_FILES`（0 表示全部）控制。

## 认证与换电脑迁移

| 模式 | 用途 | 持久认证 |
| --- | --- | --- |
| `api` | 自定义 API / 本地 Provider | 自定义 API 使用本机配置中的 Key；Ollama 不要求 Key。 |
| `account_json` | 从 `login_json` 选择并导入账号 | `home\auth-account-json.json` |
| `browser` | 手动网页授权，设备码可选 | `home\auth-browser.json` |

`home\auth.json` 是当前活动槽位，`home\mode` 记录其认证模式。启动器从对应快照恢复活动槽位，并在正常退出或后续启动时将刷新后的凭据回收到正确快照；两种账号模式的长期快照分开保存。

官方账号默认采用 `manual_url`。启动器通过官方 app-server 显示完整网址，用户自行复制到同一台电脑的浏览器，保持终端开启并允许访问本机回调。按 R 重试，Q 或 Esc 取消。菜单 4 或显式设置 `CODEX_BROWSER_LOGIN_FLOW=device_auth` 可选用官方设备码，失败不会自动切换。旧版明确保存的设备码偏好仍生效，删除该项可恢复网页授权默认值。原有有效凭证沿用原位置。若已失效，请使用 `启动AI.bat --portable-auth browser logout` 后重新登录。`login status` 只检查本地配置。

显式退出登录会删除对应快照并设置 `logout-*.block`，阻止旧快照复活；成功重新登录后才清除。`auth-transition.block` 表示认证切换未完成，`auth.json.invalid-transition-*` 是归属不明的恢复材料，都不能当普通迁移文件处理。

### 同一台电脑换目录

正常退出 Codex、Host 和相关工具后移动完整目录，再从新位置的 BAT 启动。受管理环境路径和生成配置会自动重建。自定义 `env.local.ps1`、模型指令、MCP 或插件中的绝对路径仍需核对，确认不会继续调用旧包或包外程序；启动器不会推测并改写这些用户配置。

### 迁移到另一台电脑

1. 在 A 机正常退出 Codex、Host 和工具，确认认证切换已完成，最新活动凭据已回收到快照；有 transition、logout block 或归属不明的恢复文件时，先解决或选择在 B 机重新登录。
2. 在 B 机解压同版本干净包，复制所需 `work` 项目和非私密配置；不要直接复制整个 `home`、缓存或会话目录。
3. API 模式在 B 机重新配置 Key。需要延续账号登录时，仅通过私有受控渠道复制该模式的认证快照和一致的 `home\mode`；无法确认快照包含最新刷新凭据时，重新登录更稳妥，不要单独搬运或编辑活动 `auth.json`。
4. B 机保留或生成自己的 `installation_id`。从 BAT 启动并选择对应认证模式；若出现 401、refresh 无效或账号不一致，重新登录。

浏览器 `cache/browser` 包含 Cookies 和网站资料，不应随公开包分发。它能在本机连续任务间保留登录；Windows 加密可能绑定账号或机器，换电脑后应准备重新登录，不能保证复制 profile 就能沿用网站登录。

认证快照、账号 JSON、API Key 和私密配置等同密码，不得进入 Git、公开压缩包、截图或日志；不要读取、编辑或比较真实凭据内容/哈希。同机完整搬迁与对外分发是不同操作，发布包必须排除这些私密状态。

## 按任务使用技能

技能可以被发现和阅读，但只有你明确提出相关任务后才能运行其工具、检查依赖、启动服务或连接设备。例如文档任务不会顺带运行 APK、MuMu 或浏览器工具。安装在包内只规定文件位置，不代表授权操作整个桌面。

| 工作 | 当前方案 |
| --- | --- |
| Word / PPT / Excel | 保留 `docx`、`pptx`、`xlsx`。用户提供的模板优先；PPT 检查版式、层次、字体与实际预览，Word 保留样式和结构，Excel 检查公式及重算结果。缺渲染/重算工具时明确标注未验证。 |
| PDF 编辑与大量手册阅读 | 普通编辑使用 `pdf`；`pdf-library` 使用 PyMuPDF4LLM 按页转换并建立本地索引，先搜索后读取命中页，支持增量更新和纯 Markdown ZIP。仅转换格式不保证省 token；避免一次加载全部全文。OCR 引擎尚未预置，扫描/图中文字会标为待处理。 |
| APK / MuMu | `apk-test-router` 按任务读取插件内唯一的完整流程；你的 `mumu-adb` 保留。测试优先考虑 Appium/UiAutomator2 的 UI 树、resource-id、accessibility 和等待条件，画布/游戏界面仍可能需要截图。完整 SDK/JDK/Appium 尚未预置。 |
| 网页调试 | `browser-debug` 共用一套 Playwright：任务脚本、可选 MCP、控制台/网络及 CDP 诊断都使用同一份 Chromium，无需 ChromeDriver，也不另装 Chrome DevTools MCP。已迁入正式 Playwright 1.65.1（内建 MCP）与 Windows x64 Chrome for Testing Stable 158.0.8127.88/r1727472；浏览器约 449 MiB 解压体积。正式 r2 的实际 task、stdio MCP、native Codex 浏览器 smoke 已通过；长路径及 LocalLow 边界仍按开发证据单列。 |
| Windows 应用调试 | `windows-desktop` 使用系统 UI Automation，仅处理明确指定的进程主窗口。默认读取控件树，点击/赋值需明确选择；不提供全盘 Shell、注册表或整桌面 MCP。实际 Windows 行为待验。 |

维护模式的 `mcp` / `plugin` 管理命令也需对应开关和 `--portable-extensions`，确保命令处理完整的该类配置；缺少时明确拒绝，不会清空保存的配置。成功修改只回写当前类型，另一类保持不变；查看无变更不回写。首次迁移旧 config 中的扩展时，先保存到 `home\portable-extensions.toml`，再重建生成配置；即使后续启动失败，也可重试。已有持久文件优先（空文件表示已清空），启动不会用旧配置覆盖它。

需要启用已配置的扩展时，在本机配置中将对应开关设为 `true`，再通过 `.\启动AI.bat --portable-extensions` 明确选择本次扩展会话；这个启动器参数不会传给官方 CLI。技能本身可按需读取，不要求启用整套插件。扩展配置保存不等于运行授权，实际工具调用仍须符合当前任务。浏览器 MCP 继续使用已有的前台 stdio 入口和用户 MCP 配置；按本次任务选择，默认不注册。子进程代理及配置示例见 `browser-debug` 技能。

包内入口管理的用户资料、配置、下载临时文件和缓存随解压目录移动；任务脚本必须遵守同样的路径约定。这些路径设置不能阻止任意自行执行的程序越界，也不能控制 Windows 的事件日志等系统记录。常用模式提供写入沙箱；YOLO 的边界见上文。受控登录不会启动宿主浏览器。

## 工具、更新与故障处理

当前包保留 Python 的网络、数据、Office/PDF 依赖，支持日常脚本开发和调试；Node 用于已有浏览器工具与账号转换器，Android 已有工具和技能也保留。Git、完整 Android SDK/JDK、Office 渲染和通用 OCR 等可选工具尚未预置（课件专用简中原生备援除外），目录或变量存在不表示工具已安装。

Go、uv 系列和可再生 Python 字节码仍不包含在默认包中。已恢复 PyInstaller 6.21.0、配套 hooks 和必要依赖；AI 在明确的打包任务中直接使用包内 `python.exe -m PyInstaller`，不另维护专用 CMD 或自定义封装，也不直接执行带旧安装路径的 vendor EXE。AI 须按项目约定设置包内 tmp、cache 和工作输出路径。默认 PATH 不暴露 vendor Python bin 中绑定旧绝对路径的 EXE；使用已有便携 CMD 或包内 Python 模块。实际 Windows EXE 冻结构建仍需按任务验收；依赖维护继续使用包内 pip、固定版本和 wheel 摘要，见 [工具下载与更新](#工具更新与包内命令)。

启动器固定 `PIP_CONFIG_FILE=nul`，日常 Agent 命令与安装器均不读取宿主的 `pip.ini`；依赖维护参数按工具文档显式指定。

包内 `npm` / `npx` 入口默认把当前包内目录作为项目根，不再向外层寻找项目配置。需要操作包内其他项目或 monorepo 根时，显式指定 `--prefix <包内项目目录>`；全局安装位置也留在包内。不要绕过这些入口调用原始 CLI 来获取便携约束。

| 现象 | 处理 |
| --- | --- |
| `failed to spawn code-mode host` / Host 缺失或身份不匹配 | 恢复同一版本的完整 runtime pair 和配套资源，不单独覆盖 EXE、不关闭 Code Mode 绕过校验。 |
| 配置修改启动后消失 | 修改 `env.ps1` 或允许的 `env.local.ps1`，而不是生成的 `home\config.toml`。 |
| 本机配置被拒绝 | 检查是否包含受保护变量、表达式或非法值；用脚本支持的纯数据设置。 |
| 工具找不到 | 核对包内实际 payload 和工具文档，不回退系统 PATH 或使用空 EXE 充数。 |
| 移动后仍访问旧位置 | 核对自定义模型指令、MCP、插件和本机配置中的绝对路径。 |
| 提示存在宿主系统配置 | 默认拒绝加载；只有确需采用组织系统策略时，才显式设置 `CODEX_ALLOW_HOST_SYSTEM_CONFIG=true`。 |

开发者请阅读 [DEVELOPMENT.md](https://github.com/rileyaaa/Portable/blob/main/DEVELOPMENT.md)。正式发行仅使用已批准的固定版本、固定源码和工件清单；当前 main 的整理提交不重新发布旧标签。账号格式转换器说明已合并至本文末尾。

### 工具更新与包内命令

正式 r2 的包内 Python 为 **3.14.10**、Node.js **26.13.1**、npm **11.20.0**、Corepack **0.35.0**；pip 使用固定 wheel 锁。HTTPX CLI 在正式 ZIP 中使用 HTTPX 0.29.0 / Rich 14.3.4 / Click 8.5.1，从 `tool/bin/httpx.cmd` 进入，普通运行无需联网安装。源码检出保留构建输入版本，不能当成发行包版本。

工具来源与维护版本以 [DEVELOPMENT.md](https://github.com/rileyaaa/Portable/blob/main/DEVELOPMENT.md) 及各清单为准。常见工具不足时按包内位置补齐经授权的固定版本；先退出活动会话，不修改宿主 PATH，不回退宿主同名程序。依赖损坏优先重新解压已校验的正式 ZIP，维护者才在受控环境执行 `tool/setup-tools.ps1`、锁定 wheel 同版修复。

已由 BAT 初始化的包内终端可使用：

```powershell
.\tool\bin\httpx.cmd --help
.\tool\automation\install-browser.ps1 -Check
.\tool\automation\start-browser.ps1 -Check
```

Chromium 使用包内固定 `b01\chrome.exe`，检查不启动浏览器；缺少工件时按固定清单修复，只有明确选择安装任务才使用 `install-browser.ps1 -Install`。实际任务通过 browser-debug 技能选择已授权的包内脚本或 stdio MCP。浏览器资料留在 `cache/browser`；默认清缓存不删除它。需要完整重置可先用 `清理缓存.bat -CleanAll -WhatIf` 看范围摘要（并非逐路径清单），再明确执行；`-CleanWork`、`-CleanSkills`、`-CleanPlugins` 只额外选中各自类别。活动期间拒绝并行操作。

Android Platform Tools 37.0.1 随包放在 `tool/android/platform-tools/`，不是完整 SDK；这个独立目录不加入默认 PATH。使用非 ADB 工具时，从包根在 PowerShell 中指定包内程序路径，不调用宿主同名工具，例如：

```powershell
.\tool\android\platform-tools\fastboot.exe --version
.\tool\android\platform-tools\make_f2fs.exe -V
.\tool\android\platform-tools\make_f2fs_casefold.exe -V
.\tool\android\platform-tools\sqlite3.exe ':memory:' 'SELECT 42;'
```

以上仅为路径和调用示例，不代表 Windows 实际执行已验证，也不代表没有包外写入。

ADB 仍只允许包内受保护检查 `tool\python\python.exe -I -B tool\portable-adb.py --check`。原生 ADB 仍未完成安全 profile / 设备 / 进程与文件清理验收，不把退出 2/3/4 或版本字符串视作可运行授权。通用 OCR、完整 SDK/JDK、Appium、LibreOffice、Pandoc 等未预置；课件简中 OCR 备援是独立例外。

### 升级已有便携包

只在新修订的实际 Release 和三份附件校验完成后升级。先正常退出旧包的 Codex、Host、浏览器及工具，另建新目录解压完整 ZIP，按 SHA256SUMS 校验；不要直接覆盖旧版本的运行组件或混用 DLL、浏览器和 Python 依赖。按上面的迁移规则选择所需 work 项目、个人纯数据配置，必要时重新登录；SSH 的 keys/known_hosts 由本人经私有受控方式选择迁移并保持权限，不复制宿主 SSH 目录。保留旧包直到新包的本机常用操作已验证。

## SSH / SFTP 扩展

正式 r2 保留 `tool/portable-ssh.py` 与 `home/skills/portable-ssh`，目标是通过包内 Python / Paramiko 操作用户明确授权的远端主机。私钥、固定主机指纹及本地传输文件集中在包内 `work/ssh/`（Git 和客户 ZIP 均排除），默认拒绝读取宿主 `~/.ssh`、SSH Agent，且不会自动信任远端主机。连接、执行命令和传输操作须指定目标并明确授权。完整使用方法见 [SSH 技能说明](home/skills/portable-ssh/SKILL.md)。

**Windows 候选已取得包内 SSH/SFTP 受控真实协议证据。** [历史开发候选 46590380274 记录](https://github.com/rileyaaa/Portable/blob/1fb25369e55a524b31a189516498a51725ee8299/DEVELOPMENT.md) 原日志 1208–1228 使用包内 Python 3.14 / Paramiko 5.1.0 核对 308 个固定依赖文件、许可、回环主机固定指纹、Ed25519、命令与 SFTP 不覆盖及六处截止边界；不回退宿主解释器。使用前按 Skill 生成/选择包内私钥、独立核验并固定服务端 SHA256 指纹，再按明确授权执行或传输。该证据仅限受控回环，不代表任意外部服务器或真实账号验收。

## 课件与练习助手

只处理用户明确授权、规则允许 AI 辅助的课件和练习页面；不得替用户登录、获取凭据、开始计时、提交测验或绕过站点限制。按 [课件 Skill](home/skills/course-assistant/SKILL.md) 明确选定已授权账号/页面及任务，使用独立 owner、本地命名管道 MCP、账号隔离目录及 OCR。默认不自动注册或启动；仅缺少 Windows 中文 OCR 时使用包内 Tesseract 5.5.4 / chi_sim 备援，不使用外部 OCR、不自动交卷。[历史开发候选 46590380274 记录](https://github.com/rileyaaa/Portable/blob/1fb25369e55a524b31a189516498a51725ee8299/DEVELOPMENT.md) 原日志 2103–2129 已验证双独立会话、20/35/50 分批、两份 50/50 待提交状态、九格中文 OCR、四个数值/坐标、缺语言拒绝、真实重连和独立清理；该 runner 的系统中文 OCR 不可用，实测为包内备援，不代表系统 OCR 或真实外部站点验收。

## 受控官方 PowerShell 7 任务入口

若 Windows 已在正常 Program Files 位置安装官方 PowerShell 7，在本包已初始化的环境中，将明确授权的任务保存为包内 work 下的 .ps1，然后从包根执行：

```powershell
& (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe') -NoProfile -NonInteractive -File .\tool\automation\start-powershell7.ps1 -TaskAuthorized -TaskScript work\task.ps1
```

这是本项目对官方引擎的受控首命令与 Job 生命周期入口，并非微软提供的 pre-init 开关。不安装/替换引擎、不绕过执行策略；子 PS7 任务应再次走同一入口。候选 [历史开发候选 46590380274 记录](https://github.com/rileyaaa/Portable/blob/1fb25369e55a524b31a189516498a51725ee8299/DEVELOPMENT.md) 原日志 1262/1267 证明父子自动加载、同名宿主模块负控、外部任务拒绝及异常清理通过，仅限该入口已测范围。

默认 stock Codex 的 normal/unknown PS7 启动仍会重插共享模块路径：实际 engine/package/builtin/other=1/1/1/2，要求仍为 1/1/1/0（2065–2066），不能用受控入口或启动后重置冒充默认隔离。LocalLow 实际长路径浏览器入口观察到空 Temp 与父目录 mtime 变化、零新增文件，创建者未证实，不能称全局零外写。ADB 仅云端守卫/包内 I/O 限定通过，原生 BLOCKED_PROFILE / NOT_RUN，不使用未获准设备。交互终端、一次性账号、预置管理策略三项缺前提仍未跑；unknown 退出后 WAL 本轮未证明。原 68 项为 58/0/10，新增十项行为为 7/0/3、正向功能通过数 0，两者不可相加。原开发候选仍有失败/未运行项目；正式 r2 的独立发行门禁全绿不代表这些项目已全部补验。历史跑次已清理，以上候选证据保留于固定 Git 开发记录。

## AI 账号格式转换器

这是独立的本地静态工具，用于识别账号数据并转换为不同客户端或代理平台的配置格式。打开 [转换器 index.html](Version_History/AI%20account%20format%20conversion/index.html) 即可使用，不需要后端或安装依赖；移动整个目录后仍可运行。

### 使用

1. 用浏览器打开 `index.html`，粘贴文本、选择文件或拖入文件。
2. 查看识别到的账号、缺失字段和有效期提示；需要时启用规则映射或字段补全。
3. 选择输出格式，复制、下载单个结果，或点击“下载ZIP”保存批量结果。
4. 使用后清空输入并关闭页面，妥善保管剪贴板和下载文件。

工具业务代码不发送网络请求，也不使用 localStorage、sessionStorage、IndexedDB、Service Worker 或 Cache API。导入的账号类型按纯文本显示，不作为 HTML 执行。转换结果在内存中生成；主动复制会写入剪贴板，主动下载会交给浏览器保存。下载位置由浏览器决定，需要留在便携包内时，请选择包内工作目录。

### 输入与输出

| 输入 | 支持的形式 |
| --- | --- |
| ChatGPT session / Codex auth | web session JSON、含 `tokens` 的 `auth.json` |
| OAuth / API Key | 通用 token JSON、`sk-...` / `sk-proj-...`、`.env` |
| 代理配置 | `base_url + api_key`、Bearer Header、Cookie/Header 文本 |
| sub2api | 单账号对象或 `{ accounts: [...] }` |
| 多账号 | 纯数组、`data` / `items` / `tokens` 包装数组；依次选取实际数组，忽略非数组的同名元数据；可混合以上格式 |

输出包括 Codex auth、OAuth、sub2api、`.env`、OpenAI-compatible JSON、LiteLLM YAML、One API / New API、Cherry Studio、Chatbox、LobeChat、cURL、VSCode REST Client `.http` 及识别报告。平台模板属于配置草稿，需按目标软件版本核对字段。

LiteLLM 的动态字段按 YAML 字符串编码，避免账号名、密钥被解释为注释或其他类型。cURL 草稿使用 POSIX shell 语法，对 URL 和已有凭据进行字面量引用；多行账号名仍保持为注释，只有缺失凭据时的 `$OPENAI_API_KEY` 占位会展开环境变量，不应直接作为 PowerShell 脚本运行。

单个 Codex auth 默认选择第一个 OAuth 账号；多账号使用批量数组、文件包 JSON 或 ZIP。ZIP 中 `outputs/` 保存各格式结果，账号子目录保存拆分文件；ZIP 在浏览器内存生成，不创建工具临时文件。 文件名使用 UTF-8，并在本地文件头及中央目录显式标记，保留中文和其他 Unicode 账号名。

### 辅助功能

| 功能 | 作用与限制 |
| --- | --- |
| 识别报告 | 展示账号类型、身份字段、token 是否存在、有效期及重复提示；评分只基于输入字段，不验证服务端可用性 |
| JWT 解码 | 查看 token payload；只解码、不验签，不证明 token 真实或仍然有效 |
| 规则编辑器 | 将特殊字段名映射到标准名，例如 `{"token":"access_token","mail":"email"}`；仅使用规则自有字段，未映射字段保留，`__proto__` 等名称作为普通数据键；仅适用于可解析 JSON |
| 字段补全 | 修改 name、email、account_id、user_id、base_url、plan 后重新生成输出 |
| 加密账号库 | 用密码导出/导入 vault 文件，使用 PBKDF2-SHA256（150000 次）和 AES-GCM；依赖浏览器 Web Crypto；大密文分块编码，按点击导出时的账号快照生成文件；无效导入保留当前转换，不自动保存 |
| 离线自检 | 展示工具的网络/存储设计说明；不是动态网络监测或对浏览器扩展的检查 |

导入文件或解密期间，清空、编辑输入、重新转换或选择新文件会使旧导入失效，不让较晚完成的旧请求覆盖当前输入。导出则保留点击时的账号快照，后续清空不会改变本次已选择的导出内容。

### 凭据与兼容限制

- **普通输出的“预览脱敏”不改变复制或下载内容，也不覆盖 JWT 面板。** JWT 面板会显示身份等 payload 字段。不要把真实输入、输出、报告、截图或 vault 密码提交到仓库或发送给他人。
- ChatGPT web session 通常没有真正的 OAuth `refresh_token`；格式转换不能生成续期能力，`sessionToken` 也不能替代 `refresh_token`。
- API Key 不能转换为 OAuth 登录。缺失 token、过期、MFA、风控或工作区限制仍可能导致导入/续期失败；本工具不联网验证或刷新账号。
- 自动识别和重复检测属于提示，不应据此删除真实账号。导入 Codex Portable 时遵循主项目的认证流程，不直接覆盖活动凭据。
- 浏览器下载、剪贴板、扩展及系统本身有各自的数据行为；工具离线不等于这些外部组件也没有访问数据。


预览脱敏按导入账号的实际凭据值处理，复制与下载仍包含完整凭据。dotenv 输出会引用特殊字符；含换行、NUL 或无法一致引用的值会提示使用 JSON，避免生成失真的配置。
