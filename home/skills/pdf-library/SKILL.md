---
name: pdf-library
description: Use only when the user explicitly requests searching or reading a collection of PDF manuals, indexing large PDFs, or converting PDFs into a Markdown library. Do not activate for a mere PDF mention, unrelated work, or proactive scanning.
---

# PDF 手册库

仅在用户明确提出相应 PDF 任务后使用。先搜索索引，再读取命中的页；转为 Markdown 本身并不保证节省 token，把所有 Markdown 一次读入上下文仍会很大。一般 PDF 编辑、合并、表单和新建任务使用相邻的 `pdf` 技能。

## 便携边界与依赖

- 用当前包内 `tool/python/python.exe` 和本技能 `scripts/pdf_library.py`。根目录由脚本实际位置确定，忽略旧安装的 `CODEX_INSTALL_DIR`。Codex 默认工作目录为 `work`；先核对本次 `CODEX_INSTALL_DIR` 与本 Skill 所属包一致且存在 `env.ps1`、`codex.exe`。以下示例使用明确绝对路径，不假定当前目录为包根。各代码块沿用首次定义的变量。
- 输入、库、临时文件及 ZIP 都必须在当前包内。拒绝 `..`、符号链接、junction、reparse point、硬链接文件及不能在 Windows 保留的源文件名。包外输入须先取得授权，再复制到包内工作目录。
- 提取使用成熟上游 `PyMuPDF4LLM 0.2.9`、`PyMuPDF 1.26.6`、`tabulate 0.9.0`，适配器只负责便携校验、按页审计、索引和交付。版本及来源见 `tool/optional-python-manifest.json`。保留上游许可证；PyMuPDF / PyMuPDF4LLM 的 AGPL / 商业许可需按实际分发方式遵守。
- 不安装 `pymupdf-layout`、模型或驱动，不启动网络服务、MCP 或 OCR。缺依赖时如实说明，不借用宿主安装，也不自动下载。

- 正文及报告的原子写入暂存统一放在当前包内 `tmp`，成功或失败仅清理本次暂存文件；最终资料库及交付 ZIP 仍保存在用户指定的包内位置。

## 建库与按需阅读

`--input` 可以是一个 PDF，也可以是 PDF 目录；递归保留原目录与文件名，仅将扩展名改为 `.md`。库目录须为空或由此工具创建，且与源目录分开。

```powershell
$root = $env:CODEX_INSTALL_DIR
$python = Join-Path $root 'tool\python\python.exe'
$libraryTool = Join-Path $root 'home\skills\pdf-library\scripts\pdf_library.py'
& $python -B $libraryTool build --input (Join-Path $root 'work\manuals') --library (Join-Path $root 'work\manual-library')
& $python -B $libraryTool search --library (Join-Path $root 'work\manual-library') --query "connection_timeout" --limit 5 --max-chars 800
& $python -B $libraryTool read --library (Join-Path $root 'work\manual-library') --document "database/manual.pdf" --pages 12 13 --max-chars 12000
```

- `search` 按空白分词并要求同页包含全部词；`_`、`%` 等按字面搜索，返回文件名、页码及有限片段。无结果时缩短查询词再试，不直接读完全部手册。
- `read` 每次最多 10 页，默认最多 12,000 字符，输出截断会显式提示。片段不能作为“已经读完整页”的证据；需要时逐页继续。回答引用原 PDF 相对路径和页码。
- 单档更新只改该 PDF，保留库内其他 Markdown 与索引；仅对先前登记的来源目录明确传入 `--prune` 才清除已移除的来源文件。旧库先用原来源目录普通建库一次。
- 重复建库用 SHA-256、提取器版本与 OCR 选项跳过未变化文件；OCR 缺工具或失败的文档会重试。建库中断时重新执行建库，会完成尚未提交的单档更新；归属检查仍保护用户新建或编辑的 Markdown。不要手改 `_index.sqlite3`。
- 遇到超长页面时，传入输出提示的 `--offset` 和相同页码，即可从被截断的位置继续。
- `search` / `read` / `verify` 以只读方式打开索引；不需要导入 PDF 引擎或运行 OCR。

## 转换和检查的实际范围

正文存放于 `manuals/`，UTF-8，逐页包含 `## PDF 第 N 页`。PyMuPDF4LLM 提取标题、列表、表格等结构；对缺失的原文字行补入 fenced text，字符计数仍不足则以该页原始文字层回退。只忽略空白核对，不删除下划线、标点、大小写或数字。代码优先保持原字符，复杂表格允许保真文本回退，不能把无法判定的字段关系编造成结构化表格。

库内还生成 `INDEX.md`、`VALIDATION.md`、`OCR.md`、`SHA256.md` 和私有 SQLite 索引。这些是用户本次转换任务的输出，不是新增项目说明文档。报告应始终依据当前实际输入；禁止复制示例或过去任务的手册数、页数、覆盖率作为本次结果。

- **文字层覆盖率**：针对 PyMuPDF 实际提取出的非空白字符计数；原 PDF 的字体映射、阅读顺序、表格语义、截图、矢量文字或空间关系可能仍有误差。
- **代码行覆盖率**：启发式识别的代码行按仅忽略空白的规则检查；不能声称识别了所有代码。
- **人工复核**：工具不会伪造抽查结果。正式交付按任务要求检查代码、复杂表格、跨页内容和图中文字；不足抽样数量则检查全部可用样本并说明。纠正后应使用新的任务工作副本或实现对应转换修正，不要绕过生成正文的哈希保护。
- 源 HTML/XML 或 Markdown 示例保留在代码围栏内；正文不输出 HTML 表格、图片链接、`data:image` 或 `_assets` 资源依赖。页码标题位于围栏外。

## OCR 必须显式选择

默认 `--ocr none`。有图片或文字稀少的页面会列为待检查，绝不将“文字层覆盖完整”描述为截图内容也完整。仅当本次任务确实要求 OCR，且包内已有以下工具，才选择：

```powershell
& $python -B $libraryTool build --input (Join-Path $root 'work\manuals') --library (Join-Path $root 'work\manual-library-ocr') --ocr auto --language eng+chi_sim --strict
```

使用 `tool/ocr/tesseract/tesseract.exe` 和相邻的 `tessdata/<语言>.traineddata`、Tesseract 原版 `tessdata/configs/tsv`。不使用课件专用备援或宿主 OCR。`auto` 处理有图片或文字稀少的页，`all` 处理每一页；后者可用于检查矢量文字或自动信号漏检。OCR 只追加内容，不覆盖文字层；低置信度词标为 `[疑似：…]`。临时页图仅写入包内 `tmp/pdf-library-ocr/`，完成后清理，不放入交付 ZIP。

缺工具、缺语言数据/TSV 配置、执行失败、输出不是合法 TSV、合法 TSV 没有识别出文字、未处理候选页或低置信度，都会进入 OCR 报告并阻止严格交付。旧 OCR 条目缺少 TSV 格式校验凭据时，请用原 PDF 和相同设置重新运行 `build`；如果重新识别失败，保留原索引和 Markdown，不把它们当作本次识别成功。`build --strict` / `verify --strict` 返回退出码 **2**，保留已完成结果供检查；不能据此宣布完成严格交付。即使自动严格检查通过，也只表示文字/代码检查与已发现 OCR 问题满足自动门槛，仍需人工视觉检查。OCR 置信度不是正确率证明。

已有合格 OCR 结果的手册如果在本版更新时缺少工具、语言数据或执行失败，旧文字仍可查询。`retained_ocr_documents` 表示保留旧结果、仍待重试的手册数，不能只看未完成页数。普通验证及草稿导出会报告 `strict_ok: false`，严格验证和严格导出返回 2。请对受影响的手册重新建库；只更新其他手册不会解除提示。升级前已失败的更新请先重新运行，本版无法从旧索引还原当时的尝试。

## 验证与纯 Markdown ZIP

```powershell
& $python -B $libraryTool verify --library (Join-Path $root 'work\manual-library') --strict
& $python -B $libraryTool export --library (Join-Path $root 'work\manual-library') --output (Join-Path $root 'work\manuals-markdown.zip') --strict
```

导出前检查正文哈希、页映射、围栏及禁用资源，输出只含正文和四份 `.md` 报告，不含 SQLite、PDF、图片或其他附件。ZIP 先在目标同级目录暂存，校验完整条目、CRC 和 UTF-8 后才发布；校验失败不会留下最终 ZIP，已有或同时创建的目标不会被覆盖。命令输出 ZIP SHA-256，并更新库目录现有 `SHA256.md` 的最近导出记录；ZIP 内不能包含自身最终摘要。目标 ZIP 必须是包内的新路径，位于库目录之外；不会覆盖既有交付物。`export --strict` 在检查未完成时拒绝生成 ZIP。普通导出允许交付明确标为未完成的草稿，不能把它标成严格验收通过。
