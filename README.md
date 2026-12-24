# paper-zh · 文献阅读 Agent

用 Codex 把英文论文译成**可搜索的中文 PDF**。中英文页码对应，图内的基因名、坐标轴、比例尺留在原处，图题和图注译成中文。读到需要引用的结论时，可以在中英对照页里查找关键词，跳回原文核对。

[下载 ZIP](https://github.com/MilesLing/paper-zh/archive/refs/heads/main.zip)　·　[快速开始](#快速开始)　·　[看中英对照页](#中英对照页)　·　[查看工作规则](AGENTS.md)

![同一篇论文第 6 页的图 4e 和左栏图注。左边是英文原文，右边是中文译本。两幅图内标注一致，图注已译成中文。](docs/images/figure.png)

上图取自一篇 *Nature* 论文。为了方便比对，图 4e 和图注左栏分别截取、放大。两边的图都来自各自的 PDF，本例在相同坐标和分辨率下渲染，图 4e 区域逐像素一致。

## 快速开始

适用于能读写本地文件、运行命令的 **Codex**。已在 macOS 和 Python 3.12 上测试。翻译与语义校对由当前 Codex 对话完成，PDF 提取、排版、检查和归档由本地 Python 工具完成。无需另外配置翻译 API 密钥。

1. **安装。** 解压 ZIP，把文件夹放到准备长期保存文献的位置。在 Codex 中打开包含 `AGENTS.md` 的这一层，发送下面这句话。

   > 请读取 AGENTS.md，恢复并注册文献阅读技能。检查 Python 3.12 和 Poppler，安装依赖并运行测试。如已有同名技能，请保留原有设置。

2. **翻译。** 把英文 PDF 放在该文件夹顶层，新开一个对话，发送下面这句话。也可以只附上一份 PDF，指定处理这一篇。

   > 翻译并归档新文献，保留原图，同时生成中英对照阅读页。

3. **核对。** 打开 Codex 返回的中文 PDF 和对照页。想精读某段时，可以继续说「把第 6 页图 4 的图注与原文逐句核对，重点检查分组和数字」。

注册后，在其他项目里也可以附上文件并输入 `$paper-zh 翻译并归档这篇论文`。默认归档到注册时的文献库。每次处理都由你发起，无需保留上一次的对话。

<details>
<summary>手动安装与排查（macOS）</summary>

在解压后的项目根目录执行。已装好 Python 3.12 和 Poppler 时可跳过第一行。第一行需要 Homebrew。

```sh
brew install python@3.12 poppler
command -v pdftoppm
python3.12 -m venv .venv
.venv/bin/python -m pip install -r .paper-agent/requirements.txt
.venv/bin/python -m pip check
.venv/bin/python .paper-agent/test_agent.py
.venv/bin/python .paper-agent/portability.py register
.venv/bin/python .paper-agent/agent.py list
```

- 新文献库里没有 PDF 时，最后一条命令可以没有输出。测试用的是临时生成的示例 PDF。
- 注册会在 `$CODEX_HOME/skills` 下建立指向项目的符号链接，未设置时使用 `~/.codex/skills`。遇到同名文件或链接会停止，保留原设置。
- 若重新打开 Codex 仍找不到技能，请检查安装目录。使用 [Codex 用户级技能目录](https://developers.openai.com/codex/skills/) `~/.agents/skills` 的环境可改用 `CODEX_HOME="$HOME/.agents" .venv/bin/python .paper-agent/portability.py register`。只需注册到当前客户端识别的位置。
- Finder 默认隐藏 `.paper-agent`。按 `⌘ Shift .` 可查看。请保留该目录和注册时的项目路径。

</details>

## 中文 PDF 和英文原件

Codex 会逐段处理题名、摘要、正文、方法、表格文字与图注。作者、单位、参考文献著录、DOI、数据库编号和图内文字按来源保留。中文正文用宋体，标题用黑体，换行和行距按原栏宽调整。

![从中英文 PDF 首页分别截取的题名和摘要，可对照患者数、细胞数、缩写及引文上标。](docs/images/abstract.png)

每篇论文有一个以出版年、期刊标准缩写和中文题名命名的目录。比如上面的论文会得到以下两份文件。

```text
【2026】【Nature】三阴性乳腺癌对化疗应答的生态型/
├── CN【2026】【Nature】三阴性乳腺癌对化疗应答的生态型.pdf
└── EN【2026】【Nature】三阴性乳腺癌对化疗应答的生态型.pdf
```

来稿保留原名和位置。工具按文件内容识别重复来稿。修订前会检查归档指纹、备份旧译本，发现批注或手工改动时停止覆盖。

## 中英对照页

加一句「同时生成中英对照阅读页」，即可获得本地 HTML 文件。可以并排看同一页、拖动分隔线对比版面，或逐段阅读中英文。按 `/` 搜索，按左右方向键翻页。

![在本地对照页搜索 PRJNA1041570，定位到 PDF 第 16 页和第 34 页的两个中英文区块。](docs/images/reader.png)

例如，搜索 `PRJNA1041570` 能同时找到正文和报告表里的数据声明。点「查看原页」回到对应页，再点「原文 PDF」查看上下文。检索覆盖翻译区块，图里的标签需要看原图。

## 校验与使用边界

- 工具检查未处理的文字、页数与尺寸、书签、链接目标、嵌入图片及部分数值标记。图中的示例论文共 36 页，重新校验了 256 个翻译区块和 50 个嵌入图像区域。这些数字只描述本例。
- 优先使用有文字层的 PDF。扫描件、文字转曲的表格和复杂公式可能需要 OCR、人工转录或单篇排版配置。引用前请回看原文，尤其是比较方向、统计量和跨页续句。
- 对照页可离线阅读。翻译时 Codex 需要读取论文内容，使用前请确认材料可在当前环境中处理。请勿公开上传含全文的对照页或 `.paper-agent/jobs/`。只备份工具可运行 `python3 .paper-agent/portability.py backup`，迁移个人文献库应另行备份整个项目。

## 示例与字体来源

截图节选自 Yan, Y., Lin, Y., Kumar, T. 等的 [*Ecotypes of triple-negative breast cancer in response to chemotherapy*](https://doi.org/10.1038/s41586-026-10469-9)，*Nature* **654**, 1088–1097 (2026)。© The Author(s) 2026，[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。本项目做了局部裁切、缩放、中文翻译和对照排版，译文仅供阅读参考。仓库未附论文全文或完整译本。

随附的 [Noto Sans SC](.paper-agent/OFL.txt) 和 [Noto Serif SC](.paper-agent/OFL-Serif.txt) 使用 SIL Open Font License 1.1。英数排版优先使用本机 Times New Roman，缺少时回退到 Noto Serif SC。仓库不分发 Times New Roman。
