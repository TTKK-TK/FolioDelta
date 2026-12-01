# FolioDelta · Word 文档对照

在自己的电脑上比较两份 DOCX，找出文字、表格、段落位置、页眉页脚、原生公式和内嵌图片的变化。结果是一份独立的 HTML，可以搜索、筛选和打印。

**[在浏览器中比较两份 Word](https://ttkk-tk.github.io/FolioDelta/workbench/)**　·　[查看样稿报告](https://ttkk-tk.github.io/FolioDelta/report.html)　·　[下载离线工具](https://ttkk-tk.github.io/FolioDelta/downloads/foliodelta.pyz)　·　[检查文件摘要](https://ttkk-tk.github.io/FolioDelta/downloads/foliodelta.pyz.sha256)

## 直接使用

网页版可以直接拖入原稿和修订稿，每份上限 32 MiB。首次生成报告时会从 npm 下载并校验 5.34 MiB 的 Python 运行包。两份 DOCX 的文件名和内容只交给浏览器工作线程，完成后可保存 HTML 或 JSON。[网页运行和核对方法](docs/PAGES_WORKBENCH.md)

电脑已有 Python 3.10 或更新版本时，也可以使用离线工具。在下载目录运行下面的命令，会打开一个仅限本机访问的页面。

```sh
python foliodelta.pyz serve --open
```

也可以直接比较、检查结构，或把有改动作为 CI 条件：

```sh
python foliodelta.pyz compare before.docx after.docx --format html -o report.html
python foliodelta.pyz compare before.docx after.docx --format docx -o review.docx
python foliodelta.pyz inspect after.docx --view original --output original.json
python foliodelta.pyz compare before.docx after.docx --fail-on-change
```

从源码运行时，把 `python foliodelta.pyz` 换成 `python -m foliodelta` 即可。工具只依赖 Python 标准库。比较默认读出接受修订后的内容；`--before-view` 和 `--after-view` 可分别设为 `original` 或 `accepted`。

## 看一个真实可复算的例子

仓库自带两份原创《河岸观察活动安排》。初稿写着 **08:30** 集合，修订稿通过 Word 原生修订改为 **09:00**。石桥停留时间从 12 改为 18 分钟，表格新增一行，平均停留时间公式的分母从 n 改为 n+1。

运行 `python -m foliodelta compare examples/before.docx examples/after.docx`，结果是 **8 块新增、4 块修改、1 段移动、29 块相同**。新增的表格行、单元格和其中的段落各自计数。文件可用 [生成脚本](tools/make_examples.py) 重新制作。

| 能比较什么 | 读法 |
| --- | --- |
| 正文与表格 | 按故事区、表、行、格及段落对齐；位置用于定位。 |
| 文字与公式 | 比较文字，并用原生数学结构指纹识别同字不同式。 |
| 已有修订 | 可独立选择读每份文件的修订前或接受后视图。 |
| 内嵌图片 | 用文件摘要识别换图，并比较替代文字、标题、行内或浮动放置方式和显示尺寸。报告只保留元数据。 |

把改动带进 Word 时，在网页点「保存 Word 审阅稿」，可拿到一份能继续批注、打印的独立 DOCX。样例里第 001 条对照集合时间，第 011 条列出公式文字和完整结构摘要。[下载两页 Word 样稿](examples/review.docx) · [审阅稿内容与上限](docs/WORD_REVIEW.md)

[Word 读取边界](docs/READING.md) · [差异对齐方法](docs/COMPARISON.md) · [HTML 报告使用说明](docs/REPORT.md)

**[图片改动示例](https://ttkk-tk.github.io/FolioDelta/figures.html)** 使用两份正文相同的样稿。第一张柱形图换了图像文件，第二张只改替代文字，两处均可用“图片”筛选查看。[样稿及复现方法](docs/FIGURES.md)

**[超链接改动示例](https://ttkk-tk.github.io/FolioDelta/links.html)** 中，两稿都显示「下载观测表」，实际地址由 v1 改为 v2。报告还区分书签目标、链接文字和页眉中的独立地址。所有目标以文字列出。[链接读法与边界](docs/LINKS.md)

## 开发和测试

```sh
python -m unittest discover -s tests -v
python tools/build_site.py --check
```

**English:** FolioDelta compares Word documents locally and generates a standalone HTML report. It reads revision views, nested tables, relationship-linked headers and footers, and native Office mathematics. The Python zipapp runs without third-party dependencies.
