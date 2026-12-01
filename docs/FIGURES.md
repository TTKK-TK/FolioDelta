# Compare embedded Word pictures

Open the [worked figure report](https://ttkk-tk.github.io/FolioDelta/figures.html) and select **图片** under **改动内容**. Both modified paragraphs have identical visible words in the two documents. The first pair contains a different chart file and a revised alternative description. The second pair retains the original chart bytes and changes only its alternative description. In each report column, changed labels carry **已改**. Expand the file summary for the full SHA-256.

## Reproduce the two examples

```sh
python tools/make_figure_examples.py ./figure-demo
python -m foliodelta compare figure-demo/figure-before.docx figure-demo/figure-after.docx --format html -o figure-report.html
python -m foliodelta compare figure-demo/figure-before.docx figure-demo/figure-alt-only.docx --format json
```

The generator draws the two bars using Python's standard library. The two-chart comparison reports two modified paragraphs; the alt-only pair reports one modified and one equal. The checked-in inputs are [before](../examples/figures/figure-before.docx), [after](../examples/figures/figure-after.docx), and [alt only](../examples/figures/figure-alt-only.docx).

## What the report measures

| Field | Meaning |
| --- | --- |
| File SHA-256 | Digest of the entire embedded raster file, including its image metadata. Re-encoding visually identical pixels can change the digest. |
| Content type | Normalized declared content type, selected using package overrides and defaults. The reader checks the corresponding file signature; it does not decode the raster. |
| Alternative text and title | Stored placement properties. An outer description takes precedence over the picture's inner description, including when the outer value is intentionally empty. |
| Display size | Width and height from the Word placement extent. One centimeter is 360,000 EMU. These dimensions are independent of the source pixel count. |
| Placement | Inline in a text line or floating at an anchor. |

The structured comparison uses `figure_changed` and the `figure` aspect. Each placement has its own figure token. The paragraph preview uses a neutral `[图片]` marker so an alt-only update keeps `text_changed` false. Within a matched paragraph, equal-length figure lists are compared in placement order. When counts differ the columns list the available placements without claiming an ordinal match. Package paths, relationship IDs and drawing IDs never serve as figure identity. HTML and JSON carry metadata only, with no embedded image payload.

Embedded PNG, JPEG, GIF, BMP, TIFF and WebP parts are supported. The reader resolves each image from its owning body, table, header, footer or note story and observes the selected revision view. Per-document raster limits are 16 MiB per selected part, 32 MiB total and 512 distinct expanded parts. Unreferenced media are skipped. Linked-only pictures, missing or mistyped relationships, unsupported formats and incorrect signatures get diagnostics. Cached copies of externally linked pictures can be compared without fetching the external source. Shape groups, charts, vector artwork, wrapping, floating coordinates, cropping and image effects are outside the visual comparison.
