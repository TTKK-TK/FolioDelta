# 核对 Word 超链接

在 HTML 报告中把「改动内容」切到「超链接」。每一侧会列出链接文字、目标、类型和段内字符范围。网页和 Word 审阅稿都把目标写成普通文字；目标中的不可见控制字符用 `⟦U+202E⟧` 等标记显示，JSON 保留原字符。

[河口资料索引示例](../links.html) 含 4 处改动、4 块相同内容。两份样稿均由本项目生成，外部地址使用保留域名 `.invalid`。

| 位置 | 屏幕上可以核对的变化 |
| --- | --- |
| 正文第 2 段 | 两稿都写「下载观测表」。资源路径由 `/tides/v1` 改为 `/tides/v2`，查询参数相同。 |
| 正文第 3 段 | 「查看集合说明」由 `#PierWest` 改指 `#PierEast`。两份样稿里都实际设有这两个书签。 |
| 正文第 5 段 | 「日志」改为「完整日志」，网址相同。这一段同时属于文字变化和链接变化。 |
| 默认页眉 | 「资料入口」由 `/desk` 改为 `/field`。页眉使用自己的关系表，即使其关系编号碰巧与正文相同。 |

正文第 4 段「观测日志」保持相同。两份文件用了不同的关系编号，解析后的目标和文字完全一致。下载 [初稿](../examples/links/links-before.docx) 和 [修订稿](../examples/links/links-after.docx) 即可复算：

```sh
python -m foliodelta compare examples/links/links-before.docx examples/links/links-after.docx --format json -o links.json
python -m foliodelta compare examples/links/links-before.docx examples/links/links-after.docx --format docx -o review.docx
```

## 目标怎样读取

- 普通 `w:hyperlink` 的 `r:id` 在当前正文、页眉、页脚或注释部件的关系表中解析。包内关系、外部关系、本文书签和缺失目标分开记录。错误类型的关系会产生 `invalid-hyperlink` 提示。
- 无关系编号时，`w:anchor` 记录本文书签名。对同时含外部地址和 `w:anchor` 的链接，FolioDelta 按 Word 的行为把地址与书签拼为 `地址#书签`。因此把同一片段直接写入关系目标不会产生虚假变化。额外的 `w:docLocation` 单独记录。[Microsoft 的 Word 实现说明](https://learn.microsoft.com/en-us/openspecs/office_standards/ms-oi29500/df06e423-11a6-4a36-bfb3-82139e531781)
- 简单的 `w:fldSimple` 支持字面量 `HYPERLINK "地址"`、`HYPERLINK "地址" \l "书签"` 和 `HYPERLINK \l "书签"`。显示文字取文档缓存。带未实现开关或动态参数的简单域给出 `unsupported-hyperlink-field`。使用开始、分隔、结束标记的复杂 HYPERLINK 域只读取缓存文字，并给出 `complex-hyperlink-field`。
- 原稿与修订稿各自按所选修订视图读取。连续文字运行会拼回显示文字；仅拆分运行不构成改动。嵌套链接保留外层目标和完整可见文字，并给出 `nested-hyperlink`。

JSON 的 `link_changed` 标记这一类变化，`link_fields` 指出文字、目标、类型、文档内位置、覆盖范围或数量。发生变化时，`link_details.before`、`link_details.after` 按各稿出现顺序列出对应记录。范围采用从零开始、右端不含的字符索引。仅在整段文字相同时比较覆盖位置，避免段首普通文字增加后把所有后续链接误报为移动。

报告比较文件中存储的目标字符串。书签名相同但书签标记本身被搬走、链接所指网页是否在线、相对地址在某台电脑上的最终路径，以及服务器的重定向，都不在结果中。屏幕提示、访问历史和打开窗口方式也不构成内容变化。审阅稿每侧最多列 6 个链接，过长的地址带有省略提示；JSON 保存完整记录。
