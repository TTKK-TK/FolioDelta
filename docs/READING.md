# Reading a Word document

`read_docx(path_or_bytes, revision_view="accepted")` returns a dictionary with `stories`, `diagnostics` and `revision_view`. The reader uses Python's standard library. It opens referenced parts inside the ZIP package in memory and does not start Word, extract files to disk, fetch linked content, or execute field instructions or macros.

## Story and block model

The `body` story is an ordered list of block dictionaries. Every block has `kind`, `locator`, `style`, `text` and `tokens`. Paragraphs contain their own text. Table, row and cell boundaries occupy separate positions in the list, so a cell's words appear once. A paragraph inside a nested table can have a locator such as `tbl[1]/tr[1]/tc[2]/tbl[1]/tr[1]/tc[1]/p[1]`. Indices start at one and count siblings of the same kind. Cell indices describe stored cells. Horizontal and vertical merge tokens describe how those cells span the visual grid.

| Story key | How it is selected |
| --- | --- |
| `body` | The package's internal `officeDocument` relationship |
| `header:s2:default`, `footer:s2:first` | The effective section relationship, including inheritance from the previous section. First-page stories require `titlePg`; even-page stories require `evenAndOddHeaders`. |
| `footnote:1`, `endnote:1` | A visible reference in a compared story. The stable number follows first reference order, independent of the internal Word note ID. Separator notes and unreferenced definitions are skipped. |

Run boundaries and XML prefix spelling do not change text tokens. Stored tabs, line breaks, paragraph and table style IDs, hyperlinks and typed symbols are retained. Hyperlink destinations are data only. The reader supports Transitional and Strict WordprocessingML namespaces. It uses package relationships to locate the main part, headers, footers, notes and settings, even when part filenames change.

## Revisions, fields and equations

- **Revisions.** The accepted view includes insertions and move destinations. The original view includes deletions and move sources. The reader handles ordinary paragraph-mark insertion/deletion, row and cell insertion/deletion, and stored historical property snapshots for supported properties. Tracked paragraph-mark removal joins adjacent paragraphs within their container. A diagnostic flags historical cell-merge geometry that cannot be reconstructed.
- **Fields.** Simple fields expose their stored result. Complex fields use their begin, separator and end delimiters, including nested fields spanning multiple paragraphs. `cached-field` flags this behavior. Word may show a newer result after recalculation. Opening a document here never performs that recalculation.
- **Mathematics.** Each native Office Math equation gets a readable string and a SHA-256 fingerprint of its normalized structure. The fingerprint retains operator and argument order, mathematical properties and explicit mathematical run styles, such as double-struck characters. It folds split text runs. Fractions, scripts, radicals, matrices, delimiters, functions and large operators have readable forms. Other operators use their child text for the preview, while the fingerprint still captures the tree.
- **Pictures.** Ordinary inline and anchored DrawingML pictures resolve through the relationships owned by their story. Supported embedded raster parts contribute the SHA-256 of their original bytes, declared media type, placement size, alternative text and title. A repeated picture is hashed once per media part and recorded for each placement. [Figure comparison details](FIGURES.md).

## What is outside the comparison

Native Word hyperlinks resolve using the relationships belonging to their specific story. Literal simple HYPERLINK fields with an address or bookmark are also recognized. The displayed label and stored destination appear as inert text. Complex fields and nested links have explicit diagnostics. [Link comparison and limitations](LINKS.md).

FolioDelta reads logical Word content. It records explicit style IDs without resolving font metrics, theme, cascading styles, page layout or the generated list-number text. Diagnostics identify encountered direct run formatting, numbering, comments, unsupported drawings, text boxes, embedded objects, alternate-content chunks and unknown elements. For markup-compatibility alternatives it reads the fallback and emits `alternate-content`. A raster image of an equation can be compared as a picture. Native OMML formula structure is available only for Word equations. The reader does not reconstruct visual layout, revision authorship, edit dates or all specialized Word revision types.

## Resource bounds

| Resource | Limit |
| --- | ---: |
| Supplied package | 64 MiB |
| ZIP entries / central directory | 8,192 / 4 MiB |
| Single referenced XML part / total referenced XML | 8 MiB / 32 MiB |
| Single supported raster / total expanded raster bytes / unique raster parts | 16 MiB / 32 MiB / 512 |
| XML nesting / parsed elements | 128 / 400,000 |
| Referenced stories / emitted blocks | 2,048 / 100,000 |
| Expanded semantic text, style and token characters | 16 Mi characters |

Unreferenced binary parts and orphaned Word stories are never expanded. Encrypted referenced parts, document type declarations, oversized packages and malformed required XML raise `DocxError`. Missing optional resources produce diagnostics with fields `code`, `story`, `locator` and `message`. Diagnostics are capped at 1,000 distinct entries plus a truncation notice.
