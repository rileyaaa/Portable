# 开发与维护记录

## 2026-12-12：Codex 0.177.3 官方运行时升级候选（人工维护）

在独立检出目录中从官方 rust-v0.177.3 准备固定 Windows x64 工件，核对官方发布摘要与独立程序摘要，替换本地文字/Agent 所需主程序、Host、搜索和沙箱助手，并同步版本固定值、登录映射、运行清单、相关配置与模式副本。语音及独立 Exec Server 继续不打包；官方原始程序字节不修改。

**状态：候选源码更新，尚不能视为正式版或已确认兼容。** 必须在 Windows x64 上完成离线与原生兼容性检查、环境变量与工具/浏览器验证，处理新版 schema、请求协议与真实功能不兼容项；经 ZIP 解压、移位和哈希复核后方可人工发布。实际账号、联网 Agent 和用户终端显示须另行实测。

## AI Portable 开发分支（2026-12-12）

基线为 Portable `803e6d5` 和只读参考 Gp `598d77c`。改动限于 `dev/ai-portable`。下方历史发布条目没有覆盖本次整合。开发流程不创建标签，不发布 Release。

### 模块及维护边界

- `启动AI.bat` 保留原先的系统解释器和路径检查，经 `run-ai.ps1` 选择适配器。没有参数才显示选择菜单，带参数默认走 Codex。二级菜单首屏的返回值 80 由无参 BAT 重新进入选择流程，重新创建 PowerShell 进程，丢弃旧进程环境。
- `run-codex.ps1`、`env.ps1` 及两个模式模板保持同步。保留现有 Codex 活动槽、快照、退出及过渡标记。未重命名文件，避免新旧快照冲突。网页登录委托固定版本 app-server 的 `account/login/start` 和本机回调，辅助程序只处理终端交互与完成通知。入口不调用普通 `codex login`。原生 TUI 的内部认证不经过适配器。
- `run-antigravity.ps1` 单独持有 `.antigravity.instance.lock`，使用包内 Python 执行 `tool/antigravity/menu.py`，在自己的 Windows Job 中收束子进程。Google 的用户目录、AppData 和临时目录位于 `antigravity`。环境白名单参照 Gp 的 environment.go，保留系统组件。登录、状态和退出调用官方 CLI。未移入 Gp 的 API 分支或二进制启动器。
- `tool/antigravity-core.json` 源自 Gp 的 sources.json。变更版本时同步审核打包器的独立固定值，先验证 CLI 参数、下载与 SHA-512，再交付。只下载到当前包，已安装文件不匹配即停止。不要复制其他机器的用户目录来修复核心。
- 两个源码树按实际文件字节或 LFS SHA-256 比较。Chromium 305 个文件和 Android 16 个文件全部一致。Node 1,996 个文件仅 npm 包装器不同。自动化目录 201 个文件中有 5 个适配脚本不同。继续使用 Portable 的路径校验和浏览器任务锁。Python 使用已有的固定 wheel 构建步骤，未重复导入 Gp 的安装结果。Gp 额外携带的 MinGit 未纳入当前包，`tool/git` 仅为预留目录，不能假设 Git 可用。
- 公共技能源为 `home/skills`。对九个适用的内置技能和格式兼容的新增技能生成轻量指引。Google 侧发现目录中的用户改动优先。没有改写 Codex 插件或注册新的 MCP。清理及共享依赖更新同时检查两套锁。浏览器任务另用 `.codex-browser.instance.lock`。

### 旧候选清理与升级复核

本分支继承完整的 `803e6d5` 主线。旧 `ci/portable-*` 中的 0.175 候选包只用于历史验证。解开并比对后保留了本地执行参数限制及跟踪导出检查，清理沿用主线的可重建缓存白名单。一次性传输、试验夹具和 0.172.0 r4 专用发布任务均已退役。原始文件可从历史提交 `96b0f8f` 查看。下方过往发布记录中的工作流和工件描述仅对当时的提交有效。

手动升级器同步更新打包器和 Windows 策略回归中的 Codex 固定值。兼容检查只接受统一开发流程。Windows 写入探针给启动器传入带监测的模拟宿主目录，同时观察真实用户目录与 ProgramData 的产品相关路径。首次离线验证、版本、未登录状态、拒绝更新后复核两个核心摘要。此观察没有全盘进程归因能力，也不覆盖真实账号授权完成后的凭据写入。

### 开发包验证

在 Git LFS 已完整检出的源码目录运行下列命令。ZIP 内根目录为 `AI-Portable`，清单单独记录两个核心版本、便携修订和每个成员的摘要。

```powershell
git lfs fsck --objects HEAD
powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File tool/install-antigravity.ps1
python tool/package-release.py --ai-development --version r1 --check
python tool/package-release.py --ai-development --version r1
```

Windows 集成工作流在开发分支修改 `.github/workflows/ai-windows.yml` 或 `ci/ai-windows/` 后运行。构建阶段从 Google 取得固定版本并校验，打包器仅将精确匹配的 bin/agy.exe 纳入 ZIP，回读时复核 SHA-512。运行入口只用离线模式。公开仓库仅上传清单和摘要，完整 ZIP 留在构建环境自测。公开再分发前须核实 [Antigravity 条款](https://antigravity.google/terms/) 及 [Google 软件条款](https://policies.google.com/terms)。检查同一 SHA 的 ZIP 回读、解压、官方程序版本、并行和授权观测各步骤。仅在临时 Runner 中执行登录观察，禁止持久化授权链接或原始客户端输出。

首次整包 [160dbe6 的 Windows 运行](https://github.com/rileyaaa/Portable/actions/runs/48984781636) 与 Linux 按同一提交重建的 SHA-256 均为 `2dc070c4c1fbbadfb20a95a252e4ce1448148caaaa7845f787c17cef1416d8e2`，9,153 个文件，564,157,245 字节。该轮在解压后遇到 WinPS 读取无 BOM 中文命令的问题。第二轮发现干净目录的 Codex 版本查询依赖未配置的 API Key。以上为历史开发证据，不代表之后提交的工件。

## 正式发布索引

### v0.172.0-portable.4（2026-12-06 重发）

- [正式下载](https://github.com/rileyaaa/Portable/releases/tag/v0.172.0-portable.4)，源码 `786c0402434137a72cdfff9409870521fbf23d1a`，正式 Actions 运行编号 `47632130137`；该成品替换同名旧版。
- 新版验证了干净 Windows PowerShell 5.1 启动（含执行策略不向 Codex 子进程传递）、包内工具与配置隔离和清理保护，以及搬迁后的原生工具执行。

| 附件 | ID | SHA-256 |
| --- | ---: | --- |
| `Codex-Portable-v0.172.0-portable.4-windows-x64.zip` | 840372789 | `43192b884dbfd8a808070bba18bf85d1c52a2819bd494a90ee55bc730ae172b3` |
| `release-manifest.json` | 840373899 | `97c5a0bd4aa83e0c6f784d40350223a6148a876cdb8e83a73e016eae571d4f24` |
| `SHA256SUMS` | 840373946 | `e548315596d4176e3f30df02e6fe37841c6fdd28ab001ace1e245e0a60d76e12` |

### v0.172.0-portable.3

- [正式下载](https://github.com/rileyaaa/Portable/releases/tag/v0.172.0-portable.3)，源码 `70807cb328bdf3173c1441c9f9cc62a55fa18688`，正式 Actions 运行编号 `47034240691`。

| 附件 | ID | SHA-256 |
| --- | ---: | --- |
| `Codex-Portable-v0.172.0-portable.3-windows-x64.zip` | 825598589 | `3fd804feecc7ad92f1d9053f04458793b8b54a536aa3e85bd3a08f6690e7d25c` |
| `release-manifest.json` | 825599774 | `0fbbc3cd34cd7e353b95ee428435a877b3de8894d7fdc7b5ca2e8a72a7c9beed` |
| `SHA256SUMS` | 825599814 | `ecad15f10164ace88893570650893423efdf2e78ea0cea0d3a2f56f250b78847` |

`.4` 正式 Windows x64 验收已通过来源与 LFS、原生搬迁隔离、包内 TEMP、`-WhatIf` 输入不变、ZIP 9,143 个成员与发布草稿按附件 ID 的回读校验；独立重打包的 ZIP 与清单一致。默认 PowerShell 7 模块隔离、原生 ADB、交互式 Node REPL 与真实账号不视为已验。

以下为历史开发记录，标题与结论保留当时状态，不代表当前发布状态。旧 Actions 日志和临时工件不作为长期下载入口；历史跑次清理后，相关链接可能失效，成品请使用上方 Release。

## 2026-12-03：整合候选单亲更正，保留真实失败证据

- [46932563353](https://github.com/rileyaaa/Portable/actions/runs/46932563353) attempt 1 固定旧整合源码 e926205abda20ef9a38bbd2610cfbafe408bd8fd；143645182385 source success、143645283955 Windows failure、143649814154 publish skipped。L318–330 两种 LFS fsck 与完整实物来源审计通过，L430 --check、L442–445 三份 env 原子性与缺 draft ID/授权 guard 通过，L471 真 ZIP SHA-256 d9ad97c8e53521a14f995b5ce9e1759b60c779b897099845cf9fccc6f9d90cb7（9142 成员/580439436 bytes）；L513–516 四工具真实执行与摘要通过。L520–845 实际 npm/SSH/课件/HTTPX/launcher/Browser MCP 等均通过，独立 browser smoke exit 0 且宿主完整采样零变化；L846 的唯一综合拒绝来自对照独有的两个 60-byte __PSScriptPolicyTest_* .ps1/.psm1 完整 add/remove 对，使目录分类为 false。实际根 mtime 4/对照 5，AppData 与 Roaming 各 1/1，wrapper_only/excess_observations 均空，phase_trace_complete=true；L851 原始解压成员复验仍通过。旧 ZIP 不是新源码签收。
- 仅更正现有 owned-smoke 比较的控制侧目录分类：只识别控制独有、位于已验证独立 fixture 根、60-byte 精确成对的短暂 policy-probe add/remove；无最终文件差异、无无法解释的控制文件计数。原 control_only/raw reports 完整保留；实际侧仍只能是目录 metadata，任何实际探针（即使同签名）、额外同签名或窗口后的超额、非根目录 wrapper 重叠、截断或不完整仍拒绝。未改外层宿主基线、采样、窗口、原逐签名计数、cleanup/执行入口；没有新增追踪或 writer attribution。合成回放保持 L799/L842 观测次数与窗口关系，并加反向及不完整等负控。
- 精确开发内容基线是 3d1c9b1b70944e7e5b13a15d9ba3efde60af3f95；0fb47c01abcba420214b71862be21b75c6194822 只是回执，二者之间仅 .ac-trigger 和 ci/r3-receipt.json 变化。保留 tests/check_r3_course.py、tests/check_browser_isolation.py、tests/r3_native_argv.py、tests/ocr_synthetic_glyphs.json；不恢复 ci/、门铃或 r3 专属入库/验证控制。以同一 main 基底单亲更正，不叠加旧整合祖先，不合回。README 常规维护链接指 main，开发与旧整合证据绑定固定 SHA/跑次。新真 LFS/ZIP Windows 预检尚待同源结果，未建立 Tag、Release 或草稿。

## 2026-12-03：r3 单亲整合候选（未合回、未发布）

- main 基底 4c4b221fa0151ec37d7ed1a8c0e0216a70f0928b，正式 .2 标签 5a884575089e5a730abe229cd2588020bb948802。保留 main 的 d6d2a465（退役 round12 导入）、ddd0941c（一次性历史清理）、8c528c25（退役清理 workflow）、4c4b221f（合并维护文档、退役脚本/过时依赖文件）四个提交及其实际结果；不引入 dev 祖先。完整开发过程见[固定 dev 记录](https://github.com/rileyaaa/Portable/blob/0fb47c01abcba420214b71862be21b75c6194822/DEVELOPMENT.md)。
- [46921096882](https://github.com/rileyaaa/Portable/actions/runs/46921096882) attempt 1 三 job 143602449862/143602684692/143617578295 全绿；source 3d1c9b1b70944e7e5b13a15d9ba3efde60af3f95，trigger ddb213e2af4f968ed075d151fdefa5c2e18716ba，回执 0fb47c01abcba420214b71862be21b75c6194822。ZIP SHA-256 95343f635f729d221ecbce8e9e50406ddf6f74f9bef671753e9cf4a56a40603a（9142 成员/580438711 bytes），manifest 6820e7708962d39534a3eca45699dbc56be46469b5d08477532f16bece58fd2c。L338/340 LFS pointers/objects fsck、L481–483 两官方 ZIP 摘要与实际候选归档、L691 原生 cwd、L700–705 三辅助 BAT 正负例、L821/881–885 独立浏览器 31 自测、实际入口 exit 0 及同 ZIP 全绿。仅是 dev 实证，不冒充整合预检。
- 固定 Git/LFS：tool/bin/rg.exe canonical pointer blob 391714d2a8658f6bc5edddc36c55347fce41b580，oid a140ac0ec5346e6aa59e13bdb09f001237632bafcede54c13b885e08efcecf64 / 4074496 bytes；Node pointer 9bc2b5ab4c033292c1c418d727cdd186163a7eac，oid 14c768f33959dd5678c37be4d8c31784f6821dedd3b7fe49831858d6d1345623 / 99791176 bytes。Codex 自带 rg blob 752f2a6f41267511d635499c69e3a081eee674d2 / SHA-256 14231169855ec5205cf5a1b6f1db358ff4aed4247c86b69ce8aae647c77f6680，runtime manifest blob c3677d5962ec02f0c6d755d775052d0d907c2a06 原样。旧中间普通 blob 943d57b05f8d913382ff094300d8d59bb15d8493 必须不在整合可达历史中。
- 整合净树只剥离精确开发门铃/入库记录/专属 CI 及 r3 batch 驱动；保留真实浏览器独立验收、r3_native_argv、课件 OCR、SSH、现有测试与有效运行源。正式 packager 明传 --version，独立归档拒绝开发控制；移除退役预检，清理异常不覆盖构建原错。三份 env importer 整份解析后再应用并保留原白名单，真实 parser 负控。
- 正式 .3 预检在 integrate/r3-clean push 上只读运行，无发布 job；正式发布仅另行明确授权后在 main 手动指定已批准单亲源码 SHA 和 publish，前一步验证 draft ID 后按 ID 写入；只读预检执行生产纯 guard 的合成缺 ID/错误授权负控及两个发布步骤 AST 解析，不执行真实写入。正式预检需独立取得同源真 LFS、ZIP/manifest、完整实际运行/成员复验、四工具执行路径及摘要回执。此提交不预签尚未取得的整合结果。不建立 Release 或 Tag，不合回，不动 FingMi。原生 ADB NOT_RUN、默认 PS7 UNRESOLVED、Node REPL NOT_RUN_INTERACTIVE_TTY、真实用户账号/设备及其他未证项边界不扩大；采样不是完整写入追踪。

## 2026-12-01：正式 r2 与源码收尾

正式发行已完成，当前 main 只做源码清理和文档合并，不生成或替换客户 ZIP。两份核心文档之外，保留发布流程读取的 release notes、历史 release requests、技能/插件说明及参考资源、第三方原始文档与许可。历史试错记录和原三处说明通过固定提交查阅，不重写历史。

- [发布前完整开发记录](https://github.com/rileyaaa/Portable/blob/5a884575089e5a730abe229cd2588020bb948802/DEVELOPMENT.md)；[原工具说明](https://github.com/rileyaaa/Portable/blob/5a884575089e5a730abe229cd2588020bb948802/tool/%E5%B7%A5%E5%85%B7%E6%9B%B4%E6%96%B0%E8%AF%B4%E6%98%8E.md)；[原转换器说明](https://github.com/rileyaaa/Portable/blob/5a884575089e5a730abe229cd2588020bb948802/Version_History/AI%20account%20format%20conversion/README.md)。
- [历史 Windows 候选开发记录](https://github.com/rileyaaa/Portable/blob/1fb25369e55a524b31a189516498a51725ee8299/DEVELOPMENT.md)；历史跑次依用户授权已清理，不承诺旧 Actions 日志仍可下载。正式发布和历史清理两条跑次继续保留。
- 已审查 main 的第一方脚本/测试/维护文档。退休固定 round-12 导入器、旧 0.166 多轮审计包装器、已被正式 Python 依赖清单和 wheel 锁取代的 SSH 初始候选输入。保留实际回归、合成登录/转换夹具、运行时适配、四份模式模板、通用手工升级/兼容/CLI 校验入口；同步浏览器浅目录、正式 Playwright 内置 MCP 与文档消费点。旧 release requests 与 notes 是不可改的历史发布输入。

## 正式发布与版本记录

| 已发布版本 | 固定提交 | 正式 ZIP SHA-256 |
| --- | --- | --- |
| [v0.164.0-portable.1](https://github.com/rileyaaa/Portable/releases/tag/v0.164.0-portable.1) | `f4c0c4706fd052bdddc8b33207c6f2ea0145c4d1` | `bd3971f7d7633fd1260dedafa1e9a1aa88c6f0ddfaddca38d7406353a3409a5b` |
| [v0.166.0-portable.1](https://github.com/rileyaaa/Portable/releases/tag/v0.166.0-portable.1) | `8520dcb5f2fbe060d95e711685a88fcf6869537f` | `4f24e3696e5e9d16c586b608dc7b5d831f39fbc80671b4d19893c4f414a4133f` |
| [v0.170.0-portable.2](https://github.com/rileyaaa/Portable/releases/tag/v0.170.0-portable.2) | `9350ad7fa5856595ff07af4469afae6a3251ebbd` | `c0724cf2a32f3f77ce1bf0eae39e851ddeeb4c5440242ac7c4cfcc8f5759f98a` |
| [v0.172.0-portable.1](https://github.com/rileyaaa/Portable/releases/tag/v0.172.0-portable.1) | `4fb0b50228057cd0be41fbb191e15e065e64e368` | `a406e4487bde19057491b6515f7abcab74faf2e3437366b0b23f9940af5760dc` |
| [v0.172.0-portable.2](https://github.com/rileyaaa/Portable/releases/tag/v0.172.0-portable.2) | `5a884575089e5a730abe229cd2588020bb948802` | `0cd82e7fbd8cd0f4673d42b0c4423491e9fed5f1ee96da69537b8d2078b57159` |

另保留归档标签 `archive/release-prep-v0.172.0-portable.1` 指向 `c19978a0c6ce2a0f3d1496b4fc7de66f19996fca`。五份 Release 共 16 个现有附件（0.166.0 r1 有独立 BAT），版本对象及其发布记录一律只读。上述为读取的正式发布身份，不是重新构建结果。

### r2 实际终验

[46611853150](https://github.com/rileyaaa/Portable/actions/runs/46611853150) 三个 job 均 success：
- [142518844112](https://github.com/rileyaaa/Portable/actions/runs/46611853150/job/142518844112)：固定源码、版本和发布授权门禁。
- [142519136230](https://github.com/rileyaaa/Portable/actions/runs/46611853150/job/142519136230)：Windows x64 构建、ZIP 解压及搬迁 smoke；真实 BAT/配置、正常与维护模式、HTTPX help/回环 GET/download/404、Chromium screenshot/cookie、账号转换器 Unicode ZIP/vault 与包装数组、stdio MCP、HTTP/SOCKS 与 native Codex 本地 Responses 工具调用通过。
- [142526203657](https://github.com/rileyaaa/Portable/actions/runs/46611853150/job/142526203657)：独立重建 ZIP，上传草稿三附件，从 GitHub 下载回读，逐成员清单、大小、SHA-256、CRC 校验，复核发布身份后发布。实际 EXACT_ZIP / REPRODUCIBLE_ZIP / PUBLISHED_RELEASE 证据均对应 r2，不是候选包。

| 附件 | bytes | SHA-256 |
| --- | ---: | --- |
| 正式 Windows x64 ZIP | 580530300 | `0cd82e7fbd8cd0f4673d42b0c4423491e9fed5f1ee96da69537b8d2078b57159` |
| release-manifest.json | 1774591 | `42c59833a3595f494c24694ff26aee6156889ffba9364a6bc562e7e76356a400` |
| SHA256SUMS | 207 | `90abe557ff84eb2d0369a74e7b81dda516a7951b4b4680539ea47c44032f5155` |

真实 ZIP 9,143 个成员。发布 job 实际回读的 ZIP 由 .github/scripts/release-172.py 与 tool/package-release.py 对照固定 Git/LFS 清单和 wheel 覆盖规则审计；verify_zip 读取中央目录成员名、顺序、大小、实际字节 SHA-256 与 CRC。第一方 tests、CI、Git 配置、开发说明和构建专用文件排除；私人配置、认证、缓存、工作内容和锁文件不得混入，必要空目录占位与技能、完整第三方文件例外。源码树投影为 9,211 个文件、87 个开发排除项、9,124 个待打包输入，经 wheel 覆盖净增 19，和实际成员总数相符。这是源码交叉核对，不是新的 ZIP 实测。当前连接器无法独立下载二进制 ZIP，manifest/SHA256SUMS 浏览下载地址返回 404，因此本次未重新计算 ZIP SHA-256 或独立读取其中央目录；以上以正式发布原始真实回读和现有附件 API 摘要为证。

## 固定组件与来源

以下锁定发布 r2 的实物来源，源码维护清单与客户 ZIP 有明确区别。版本、工件 SHA-256、文件 SHA-256、许可及排除规则以相应 JSON/lock 为准。不要照搬上游最新版本、宿主工具或缺失文件。保留 Git LFS 实体及所有第三方原始授权。

| 组件 | 固定版本 / 来源与文件 |
| --- | --- |
| Codex 与 Code Mode Host | 0.172.0；[官方 rust-v0.172.0](https://github.com/openai/codex/releases/tag/rust-v0.172.0)，x86_64-pc-windows-msvc；[runtime-manifest.json](tool/runtime-manifest.json) 含六个文件及省略组件、官方工件摘要；tar.gz SHA-256 `b723674d7caf26a3f55121a02d6cad8f3ac8ddf5860747a6edde1c904cf593af`。保留 [LICENSE](tool/licenses/codex/LICENSE)、[NOTICE](tool/licenses/codex/NOTICE)。 |
| Python | Windows embeddable 3.14.10，[官方 Windows 发行](https://www.python.org/downloads/windows/)；tool/python/python314._pth 保留隔离与本地 site-packages。实际 Windows 版本已在正式发布日志验证。 |
| Node.js / npm / Corepack | 26.13.1 / 11.20.0 / 0.35.0；[Node 官方发行](https://nodejs.org/dist/v26.13.1/)，包内 npm、Corepack package.json 和固定 Git/LFS 字节；不运行系统安装器。 |
| fd / ripgrep / jq | 10.5.2 / 15.2.0 / 1.8.2；[cli-versions.json](tool/cli-versions.json) 含官方 Windows 资产及 EXE 摘要，也记录独立 Linux 资产。 |
| 7-Zip | 7z.exe 的 PE 文件/产品版本 26.6.0.0，固定 Git blob f0da834451915c0462850125cd89b1d4cbf9dc5f；7z.dll 固定 blob ac20fe57bb25341f25bb8e613a88c398e19ebd95；[上游](https://www.7-zip.org/download.html)。当前只独立读出 EXE PE 版本，DLL 原始资产摘要未单独复核，不另造版本。 |
| Playwright / MCP | Playwright、playwright-core 1.65.1，内建 MCP；[versions](tool/automation/versions.json)、[依赖锁](tool/automation/playwright/package-lock.json)、[文件清单](tool/automation/dependency-manifest.json)；无独立 alpha MCP。 |
| Chromium | Chrome for Testing Stable 158.0.8127.88 / r1727472；b01/chrome.exe，[固定浏览器工件](tool/automation/browser-manifest.json) 含官方下载地址和摘要；305 文件。Playwright 自带推荐 159.0.8154.6 / r1255 不是本包实物，无 ChromeDriver。 |
| Android Platform Tools / SQLite CLI | 37.0.1，[source.properties](tool/android/platform-tools/source.properties)，[Google 官方来源](https://developer.android.com/tools/releases/platform-tools)；adb.exe 与 sqlite3.exe 保留固定发布 Git 字节，SQLite 单独版本未从当前接口验证，不把 SDK revision 当 SQLite version。 |
| 课件 OCR | Tesseract 5.5.4 / chi_sim；[ocr-native-lock](tool/automation/course/ocr-native-lock.json)、[许可与实物清单](tool/licenses/course-ocr/manifest.json)；distributionQualified=true，来源和实际链接对象闭包保留。 |
| Office / PDF | defusedxml 0.7.1、PyMuPDF 1.26.6、pymupdf4llm 0.2.9、tabulate 0.9.0；[optional-python-manifest](tool/optional-python-manifest.json)；官方 payload 与许可证不改，PyMuPDF 系列适用 AGPL / 商业许可。 |
| Python EXE 构建 | PyInstaller 6.21.0、hooks 2026.6 等历史依赖；[python-build-manifest](tool/python-build-manifest.json) 固定源 fcaf45e5dfe4c97f096475f211a423b6d882c4ae 及 Git 对象。 |
| SSH / SFTP | Paramiko 5.1.0；七项依赖见 Python 清单、wheel 锁和原始 dist-info/许可。 |
| 插件与技能资源 | 已有 android-apk-lab 0.6.0、openai-templates 0.1.1，保留各自 plugin.json / SKILL.md / 参考资源和许可。不因名称删除、不新增或启用功能。 |

### Python 全量固定发行包依赖

源码 [python-packages.in.txt](tool/python-packages.in.txt) 和 [python-packages.lock.txt](tool/python-packages.lock.txt) 固定 49 项；构建时从官方固定 wheel 将 HTTPX 0.28.1 -> 0.29.0、Rich 15.0.0 -> 14.3.4，并新增 Click 8.5.1；实际客户包 50 项。三份 wheel 的 URL、原始摘要和覆盖范围由 [httpx-build-inputs.json](tool/httpx-build-inputs.json)、release-httpx-inputs.py 约束，客户 ZIP 内生成真实新清单、锁、httpx-cli-manifest.json；不修改冻结源 Python 字节。发行版本如下：

`pip==26.1.2`、`requests==2.34.2`、`httpx==0.29.0`、`beautifulsoup4==4.15.0`、`lxml==6.1.1`
`pandas==3.0.3`、`numpy==2.4.6`、`openpyxl==3.1.5`、`python-dateutil==2.9.0.post0`、`six==1.17.0`
`pyyaml==6.0.3`、`rich==14.3.4`、`python-docx==1.2.0`、`python-pptx==1.0.2`、`pillow==12.2.0`
`XlsxWriter==3.2.9`、`typing-extensions==4.15.0`、`PySocks==1.7.1`、`defusedxml==0.7.1`、`PyMuPDF==1.26.6`
`pymupdf4llm==0.2.9`、`tabulate==0.9.0`、`packaging==26.2`、`anyio==4.13.0`、`certifi==2026.5.20`
`charset-normalizer==3.4.7`、`et_xmlfile==2.0.0`、`h11==0.16.0`、`httpcore==1.0.9`、`idna==3.18`
`markdown-it-py==4.2.0`、`mdurl==0.1.2`、`Pygments==2.20.0`、`soupsieve==2.8.4`、`tzdata==2026.2`
`urllib3==2.7.0`、`pyinstaller==6.21.0`、`pyinstaller-hooks-contrib==2026.6`、`altgraph==0.17.5`、`pefile==2024.8.26`
`pywin32-ctypes==0.2.3`、`setuptools==82.0.1`、`bcrypt==5.0.0`、`cffi==2.1.1`、`cryptography==50.0.2`
`invoke==3.0.3`、`paramiko==5.1.0`、`pycparser==3.12`、`PyNaCl==1.6.2`、`click==8.5.1`

Python wheel 来源统一以实际 PyPI URL/hash 锁、运行时 manifest、历史 Git 对象为准；元数据 RECORD 安装后可能重写的明确例外见 optional-python-manifest。Go、uv、完整 SDK/JDK、Git、Office 渲染、通用 OCR 等可选工具未预置，按实际授权任务选择；不通过下载脚本自动扩展默认集。

## 维护与下一次发行

当前 .github/workflows/release.yml 是历史 0.172.0 .4（r4）一次性 workflow：on 仅配置 workflow_dispatch，固定 v0.172.0-portable.4 标签；手动调用只接受 main，approved_source、main 和固定 dev/portable-0.172.0-r4-repack6 引用必须同 SHA，并继续通过历史源码门禁。publish 默认为 false；源码门禁虽保留历史 push 的 NO_PUBLISH_R4_INTEGRATION 分支，当前并未配置 push 触发。不得将该历史门禁放宽来接受当前 main 或重发 .4。下一次发行须先取得用户对新版本的授权，审查新的固定运行组件、源码/依赖/许可和完整测试范围，再明确更新一次性门禁、版本及新的 notes 资源（保留旧 notes 和 release requests 原样）。已有 Release、Tag、附件不覆盖、不删除、不重发。

保留 .github/maintenance/01-upgrade-runtime.py、02-compatibility.py、03-verify-cli-versions.py 作为人工源码准备、兼容检查和 CLI 工件审核，不是自动发布入口。升级时成对更新 Codex/Host 和必要资源、固定清单、摘要、版本映射及四份模式模板；版本变更须真实核对上游查找顺序、schema 和运行行为，不能直接复用旧豁免。使用包内 Python 与完整正常 Git 索引、实际水合 LFS 工件；源码构建仅在明确授权后按新标签运行 tool/package-release.py --check，再正常打包、逐成员审计和实际 Windows 解压 smoke，上传草稿并下载回读三附件验证后才发布。旧 r2 的复现应从其固定发布 SHA 检出，使用相应固定 wheel 输入，不能在当前 main 覆盖旧发布。

### 人工升级 Codex 运行时（隔离暂存）

1. 从已核对的干净基线开始，确认 Git LFS 工件已水合，记录 `git rev-parse HEAD`。先用包内 Python 运行 `01-upgrade-runtime.py --metadata --repo <原检出目录> --plan <全新外部计划文件>`；按计划取得对应的官方原始压缩档。计划、压缩档和暂存目录均放在检出目录与 Git 存储之外。计划文件的父目录须已存在；若目标已有文件或中断后留下部分计划，改用新路径，不覆盖原文件。查询期间不要移动计划目录或改变其指向；检测到目录改变时会停止写入。
2. 使用 `--apply --repo <原检出目录> --version <计划版本> --plan <计划文件> --archive <官方压缩档> --candidate-dir <全新绝对路径>`。此命令只写隔离暂存；旧版不带 `--candidate-dir` 的调用会拒绝。看到 `UPGRADE_CANDIDATE=SEALED_OVERLAY` 才继续。中途失败就停用原暂存目录，下次换全新路径；不要手填 `READY.*`，也不要拿部分文件补写原检出目录。
3. 此手工升级流程须使用单独的推广检出目录：从记录的同一基线另作干净 worktree 或独立检出，并保持相同 Git 属性与换行设置。核对 `candidate.json` 的基线、版本和文件清单，只把对应 `payload/` 中的原始字节逐个复制到该检出目录的同名路径；不得重编码或转换换行。只将这些路径加入该检出目录的索引，不加入暂存目录、回执或其他文件。原检出目录的文件、索引及分支不做升级。两个检出目录及其共同 Git 存储均不得与暂存目录重叠。
4. 在独立检出目录执行 `--check-index --repo <独立检出目录> --candidate-dir <已封存的绝对路径>`。看到 `STAGED_EXACT_ALLOWLIST=PASS` 与 `STAGED_LFS_OID_SIZE_AND_MANIFEST_HASHES=PASS` 才进入人工差异审阅和正式验证。Git 规范化后对象未变的文本（例如内容相同的许可证）不会有 staged diff，但工作副本仍必须与暂存文件逐字节相同。验证失败不得提交；此流程不会自动提交、推送、触发 Actions 或发布。

维护脚本回归：`python tests/test_runtime_upgrade_overlay.py`（Python 3.10+、Git 与 Git LFS）。使用本机临时合成检出目录、真实 Git/LFS 索引与假发行资料，不下载或执行 Codex、不证明 Windows 运行兼容性。

源构建使用三份官方 wheel；离线时仅将固定三个原始文件放入 tmp/httpx-offline-wheels，再以新授权构建标签配合 --wheel-dir 指定。哈希或覆盖失败立即停止，不伪造 wheel 或新锁。客户 ZIP 不携带发布工具或构建输入文件。

依赖同版修复保留 tool/setup-tools.ps1、python-lock.py 与 refresh-python-cli-shims.py：退出活动进程，已初始化的 Windows 终端内取得包独占锁，先核验清单与已安装元数据，wheel-only/--require-hashes，包内缓存和临时目录，安装/入口刷新/导入验证后才发布锁；不擅自升级、清除旧锁或使用宿主 pip。PyInstaller 使用包内 python.exe -m PyInstaller，工作与 spec 目录在任务 tmp、产物在 work、PYINSTALLER_CONFIG_DIR 在 cache/pyinstaller；只运行可信 spec/hook。Node npm/npx 保留受管入口，显式包内 --prefix，维护 Playwright 时用包内 npm ci --ignore-scripts --bin-links=false，并同步包锁、实际 b01 工件和摘要。浏览器下载限定固定来源，检查不启动浏览器。可选工具在独立包内暂存，明确授权、来源、架构、许可、摘要和实际验证后才进入默认集。

## 历史开发验证与仍需本地验收的边界

46590380274 候选 ZIP `5c8127523b04f4f5f8903ead43db0b7e76b01633939d51339d8ad3905c76f362`：原 68 项 58 通过/0 失败分类/10 未运行（整体仍未通过门禁），新增十项继承变量行为 7/0/3，与原 68 项不可相加。候选原日志 1208–1228 记录 SSH/SFTP 308 个依赖文件、Ed25519、主机固定指纹、回环真实命令及 SFTP 不覆盖/超时边界；2103–2129 记录双 owner、独立重连、课件简中原生备援 OCR 与清理；1262/1267 记录受控 PS7 入口自动加载与异常清理。原 PDF/Office/PyInstaller/原生文档证据见固定开发记录；不扩大为任意真实服务或所有 Office 渲染、系统 OCR/外部站点验证。

- 官方 PowerShell 7.6.10 默认 normal/unknown 启动实测 engine/package/builtin/other=1/1/1/2（要求 1/1/1/0），共享模块路径会被原生 GetModulePath 前插。-NoProfile 不是 pre-init 隔离开关；官方 Codex rust-v0.172.0 stock shell 也无项目自定义 pre-init 配置参数。受控入口 tool/automation/start-powershell7.ps1 从正常 WinPS5.1 选定包内 work 脚本，限制首命令和 Job 生命周期，子任务重新走该入口；历史受控正负控通过不等于 stock PS7 默认入口通过。详见 [微软 PSModulePath 说明](https://learn.microsoft.com/powershell/module/microsoft.powershell.core/about/about_psmodulepath)。
- 三项受控变量保持 NOT_RUN：CODEX_STARTUP_INTERACTIVE（真实交互终端、菜单/重绘/resume）、CODEX_ACCOUNT_JSON_AUTH（用户提供获授权的独立一次性账号）、CODEX_ALLOW_HOST_SYSTEM_CONFIG（已配置且获授权的独立组织策略环境）。本地只在前提满足时验证；不开启宿主策略作为云端代替。七项继承值检查不是七项正向功能：D、DT、M、Y、NAME 清理；旧 CODEX_PORTABLE_ALLOW_CUSTOM_MANUAL_URL、CODEX_PORTABLE_ALLOW_HOST_PATH 不恢复。
- Android 原生 ADB：固定 37.0.1 Windows home API 会取 CSIDL_PROFILE，曾有宿主 .android 写入风险。云端只通过包内守卫和限定 I/O，原生 BLOCKED_PROFILE / NOT_RUN；即使 profile 匹配仍有 BLOCKED_NATIVE_UNVALIDATED，不调用 adb version/server/device 验收假装通过。须另在用户批准的真实本机隔离环境，以固定字节验证实际 profile、keys、server、设备、进程及文件清理，不回退宿主或解除 guard。[固定上游 home 实现](https://android.googlesource.com/platform/packages/modules/adb/+/1641648f2186930ee28107686e75591cd47c1cee/adb_utils.cpp)。
- LocalLow 长路径浏览器曾观测空 Temp、父目录 mtime 变化，零新增文件但创建者未归属；unknown 退出 WAL 仍缺证明。真实外部 SSH、真实账号、在线模型、宿主组织策略及本地原生设备依旧分别验收；成功 r2 的范围不消除这些限制。
- SQLite 中文路径兼容使用包内普通数据库的 Path.as_uri() 与 mode=ro，并保留 -readonly、任务内 ASCII 空 init 文件，历史只读成功和拒写 exit 8；不将其扩展到读写场景，不通过短路径或主机工具绕过。

## 合并后的维护约定
开始维护前阅读本节及 [README](README.md)。这里统一记录项目限制；使用方法在 README，来源和维护在本文件，不在多处复制整套说明。

1. **只维护两份项目核心文档。** 根 `README.md` 负责用户使用，本文件负责维护、来源、测试及发布记录。技能、插件引用、第三方许可和正式 release notes 仍保留其原始路径；每次变更同步受影响文档及回归，不新增重复说明。
2. **记录原因和结果。** 本文件开头维护稳定规则，下面按日期记录变更原因、最终结果、验证和必要的遗留问题。同一天同一事项可合并更正；不记录逐次尝试、排查对话、无效假设或临时命令输出。已解决事项应更新状态，不长期保留为待办。
3. **目标平台。** 以 Windows x86-64（x64）、本地 NTFS、Windows PowerShell 5.1 为准；x64 不等于 32 位 x86。保留 BAT 的 ASCII/CRLF、PowerShell 的 PS5.1 语法和既有编码兼容。Linux 或 PowerShell 7 的检查不能代替 Windows 验收。
4. **任意解压位置。** `D:\Codex` 仅为常用示例。包根从当前脚本位置派生，不依赖固定盘符、工作目录或继承的旧 `CODEX_INSTALL_DIR`；工具、配置、缓存、状态和临时路径跟随当前包根。不得把机器绝对路径写入默认设置。搬迁回归须覆盖旧包仍存在、无关工作目录、空格和中文目录。
5. **目录边界。** 默认只处理当前包内任务文件，不主动扫描、读写或清理宿主用户目录、其他目录及旧包。包外任务文件按用户已授权的具体范围访问；Windows 必需程序、系统依赖和固定系统策略存在性检查属于明确的系统访问。维护模式扩大包内可写范围，不自动授权包外操作；`workspace-write` 不能保证阻止全部包外读取。
6. **先验证路径，再访问。** 先检查词法边界，再检查完整祖先及目标的 reparse/junction/symlink、输入硬链接和适用的 ACL；检查应早于创建目录、读取内容或执行程序。保留正常/维护模式分界、受保护变量和 CLI 覆盖限制，不通过关闭身份校验、放开路径或关闭 Code Mode 掩盖故障。MCP/插件的外部命令及绝对路径需另行核对。
7. **每次升级复核变量。** 更新 Codex、Host 或任何工具后，核对对应变量的声明、默认值、加载/覆盖、生成配置、子进程最终值和新版实际消费点，并查看上游 schema/发行说明。区分启动器私有接口、原生变量、兼容别名和仅预留路径；确认失效时移除或替换并同步文档、回归。变量存在或程序安装成功都不等于功能生效。
8. **保持工件与工具来源。** Codex/Host 使用同一官方稳定 release 的 Windows x64 工件，校验来源和摘要，更新固定身份、登录版本映射及 `tool/runtime-manifest.json`；保留所需配套资源与许可证，不修改官方 EXE/DLL 字节。本包明确只做文字与 Agent 工作，省略语音组件并关闭仍有效的语音开关；无开关的上游入口如实说明不支持，不能保留失效配置冒充禁用。今后升级也保留文字/Agent 范围。其他工具按 [固定组件清单](#固定组件与来源) 在包内安装/更新，工具缺失时明确报告，不静默调用宿主或全局包管理器，不永久修改系统/用户 PATH，不运行 Node 随附的系统安装脚本。
9. **保护状态与清理边界。** 不读取、记录或提交真实账号 JSON、API Key、认证快照、会话、机器私密配置及其内容/哈希。测试使用合成数据，临时文件放包内 `tmp` 的独立目录，创建前检查链接；只清理本次创建的文件和启动的进程。认证 snapshot、transition/logout/recovery 标记及 installation identity 不当作缓存删除，既有用户数据和进程应保留。配套浏览器资料固定在 `cache/browser`，任务退出只关闭进程，默认保留资料；默认清理仅匹配包内可重建 pip HTTP、npm 下载缓存及 CPython 字节码的已知结构，不删除本地对话、认证、配置、工作内容或浏览器资料，不重写配置；额外工作/技能/插件按明确开关才进入逐路径预览；默认和这些单项选择仅处理冻结清单中的文件与空目录。完整重置预览只给出类别摘要；只有显式完整重置按原规则清除浏览器资料并重建配置，由专用锁拒绝清理活动会话。
10. **单一维护来源与模式副本同步。** Android 完整流程统一维护在 `home/plugins/android-apk-lab/skills`，外层只保留精简 `apk-test-router`，保留用户编写的 `mumu-adb`。Office 的 docx/pptx/xlsx 共用 helper 副本保持一致。根 `env.ps1` / `run-codex.ps1` 更新时，必须同步 `Version_History` 下的四份常用/YOLO 模式文件：常用两份与根文件逐字节相同；YOLO 启动脚本与根相同，env 基于根生成，保持 `CODEX_PORTABLE_PROFILE=strict`，仅将 approval 改为 `never`、sandbox 改为 `danger-full-access`，并保留原 YOLO 的 `CODEX_SANDBOX_NETWORK_ACCESS=true`。Fast、扩展默认值及其他修复全部同步，不另维护旧版客户端身份。用回归验证差异仅为这三项赋值。其他真正历史资料不批量替换；账号格式转换器代码与测试仍独立维护，用户说明在根 README。
11. **验证与交付。** 运行与变更相关的回归，明确区分通过、失败、跳过和未运行；不能用假输出或空程序冒充工具可用。保留用户改动，使用现有 checkout，不另建 worktree，除非用户要求。提交/推送前核对差异、引用、Git LFS 工件及私密/临时文件排除；没有执行的 Windows、真实账号或设备流程不得写成已通过。正式包从干净提交的文件清单生成，包含实际 LFS 工件，逐项验证 ZIP，并附来源提交与 SHA-256；不递归打包整个工作目录。
12. **按任务启用，默认关闭 Fast。** `CODEX_FAST_MODE=false`；Plugins、用户 MCP 默认关闭，维护模式也不自动启用。扩展配置须同时满足对应开关和本次 `--portable-extensions`。发现、读取技能或进入维护模式不代表授权运行其工具；只有用户明确提出相关任务，才检查依赖、启动服务、连接设备或操作目标。包内安装不等于授权控制整台电脑或模拟器；实际任务仍限已选目标。
13. **GitHub Actions 只手动运行。** main 只留 `release.yml`；禁止自动触发。已存在 Release、Tag、附件、发布请求和正式 notes 保持只读；不得清理已发布对象或删除分支。新版本必须另获用户授权，所有新输入、版本标签和源码提交均重新审查固定。
14. **及时提交并推送。** 每完成一批可独立验证、文档已同步的修改就提交并推送到用户指定仓库，不将大量已完成改动或多个提交长期堆在本地。推送前检查差异和测试，推送后核对远端提交；未完成的功能留待下一批，不能为赶进度发布已知损坏入口。
15. **控制体积与重复能力。** 默认面向 DBA、Python 爬虫/数据处理和偶尔开发调试；保留常用运行依赖，低频 Go 编译仍优先放独立项目的手动 GitHub Actions，不自动补回 Go 编译工具；Python EXE 打包已于 2026-10-25 获用户明确授权恢复历史 PyInstaller 及必要依赖，仅在明确打包任务中由 AI 直接调用包内 Python 原生模块，不额外维护打包封装。同一用途优先复用已装依赖；浏览器统一为一套 Playwright 和一份配套 Chromium，不并装 ChromeDriver、第二套浏览器或 Chrome DevTools MCP。先检查现有 API/CDP 是否能完成任务，再考虑新增工具并说明收益与体积。精简前核对上游查找路径、共享依赖和实际功能；不因文件名相似就删除官方助手或资源，不为体积牺牲已保留功能。所有可配置的 profile、下载、缓存、临时文件随包根移动；不能以“便携”名义隐藏系统权限或工具自身的限制。
16. **客户发行内容。** 先在源码检出中完成验证，再从干净提交构建发行 ZIP。第一方测试、CI、Git 配置和开发打包器留在仓库，不进入客户包；临时文件、缓存、账号和本机配置不发布。保留运行依赖、许可证、根 README 及技能所需资源，逐项验证 ZIP 与来源清单。
17. **按风险选择验证范围。** 小改动也可能阻断启动或改变请求协议，不能只按行数判断。客户端/Host、依赖工件、权限与路径边界有变化时执行完整 Windows 门禁。已授权维护范围内、工件未变的脚本补丁，可依据已通过的全量基线、差异核对、定向回归与必要的真机反馈重打包；记录未重跑的范围，逐项校验 ZIP 与上传回读。已知问题未解决时不得以旧测试通过覆盖它，也不将旧测试记成本次新测试。
18. **Release naming and language.** Use `Codex Portable <CodexVersion> - Portable r<N>` for the title, `v<CodexVersion>-portable.<N>` for the tag, and `Codex-Portable-v<CodexVersion>-portable.<N>-windows-x64.zip` for the package. Titles, tags and asset names must be ASCII; release notes must be English. Increment the portable revision when the downloadable package changes; restart at 1 after a Codex upgrade. Documentation-only commits do not require a new package revision. Never overwrite published tags or assets; keep dates in release metadata and maintenance records.

19. **终端偏好由启动器显式生成。** `CODEX_TUI_FULLSCREEN_TRANSCRIPT=false` 为默认值；`env.local.ps1` 仅通过受支持变量白名单覆盖，复用严格布尔解析并写入 `tui.fullscreen_transcript`。根脚本和四份模式副本同步；`--no-alt-screen` 的原生限制和 `--no-daemon` 的隔离策略保持不变。升级时核对该字段的定义、默认值及真正渲染消费点，不能把配置成功解析当作 Windows 滚动重绘验收。

### 升级必须检查的项目
- **来源与配套文件：** 官方固定 release、架构、摘要、许可证、Host/搜索/沙箱助手及实际查找顺序；同步 manifest、版本映射与四份模式模板。
- **真实交互入口：** 在真实终端覆盖双击、提示文本、resume/fork；检查共享后台服务的默认行为、安装路径及本包 `--no-daemon` 策略，不能为启动将 CODEX_HOME 移到包外。版本输出、模型导出和配置读取成功不代表交互启动成功。
- **认证与会话：** API、账号 JSON、官方设备码分别确认认证选择与实际请求路由；检查切换、刷新、退出及失败恢复的 snapshot/标记归属。`last` 不能替代显式认证模式诊断。没有实际验证的流程如实列为待验，不索取或记录真实 Key/账号文件。
- **模型与请求协议：** 核对模型 slug、元数据/schema、默认推理档位、上下文、工具声明及变量实际消费点；特别检查 `use_responses_lite` 等内部协议字段。不能仅看 `wire_api=responses` 就假定协议不变；对照实际请求路径、模型、头和消息/工具结构。自定义 API 保持配置原模型名并使用标准 Responses；官方账号单独验证。Fast 默认仍关闭。
- **代理与网络条件：** 沿用用户实际 HTTP/SOCKS 类型、主机、端口、桥接与 NO_PROXY 条件；覆盖明确开启、默认开启/回车、模型绕过及本地命令代理。模型 API 联网与 shell 沙箱联网分开检查；不能用跳过菜单的直连测试代替用户的代理流程。
- **便携路径与状态：** 正常/维护/YOLO、旧包仍存在、换盘符、中文/空格路径；确认配置、数据库、下载、缓存、编译临时文件随当前根移动，链接拒绝先于访问，清缓存不删除认证。系统依赖访问与“系统层面零包外写入”不能混为一谈；未做文件访问跟踪不能宣称后者已证实。
- **实际功能：** 覆盖模型回复与包内一项 Agent/Host 工具调用，确认功能没有因精简或兼容开关被关闭。假接口用于隔离协议/代理回归，不能单独算真实账号、模型或设备验收；不可用的测试环境要明确说明。
- **交付与编码：** Windows PowerShell 5.1、ASCII/CRLF BAT、单个 UTF-8 BOM、受保护变量及模式副本。下载脚本原文件，避免复制网页引入重复 BOM。按风险选择检查后，从干净提交打包，排除测试/临时/用户状态，上传回读后才发布；不删改现有发行包，保留 Git 历史追溯。

## 账号格式转换器开发与测试

保留 Version_History/AI account format conversion/app 的实际代码、index.html、test/smoke.js、test/static-audit.js 和合成 multi-array-sample.json。用户说明移至 README 的 AI 账号格式转换器段；static-audit 只审计该段及原代码资源，继续检查语法、页面结构、网络/存储约束和无效输入，实际测试只使用合成输入。不要将真实账号文件放入测试目录。

在完整源码的转换器目录以包内 Node 执行 test/smoke.js、test/static-audit.js。实际浏览器的 Windows 发行 smoke 与 Node 离线静态审计是不同证据；客户 ZIP 不带第一方 test 目录。

## 文档与验收范围

清场前 main 共 338 份 Markdown：4 份项目级说明、1 份正式 notes、85 份技能/插件文档、247 份第三方文档、1 份上游许可来源文档。合并后仅根 README 和 DEVELOPMENT 是项目核心文档；其余资料按真实消费和版权边界保留。正文以本轮只读核对及历史发布记录为依据。本轮不触发 CI、重新构建或发布；清理后的 Windows/真实设备回归没有重新运行。
