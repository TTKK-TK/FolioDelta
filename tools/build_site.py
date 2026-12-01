"""Refresh the exact sample report, portable app, and checksum served by GitHub Pages."""

import argparse
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from build_zipapp import build
from make_figure_examples import example_documents
from make_link_examples import link_documents
from foliodelta.compare import compare_documents
from foliodelta.ooxml import read_docx
from foliodelta.report import render_html
from foliodelta.review_docx import render_review_docx


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    check = parser.parse_args().check
    a = read_docx(ROOT / "examples" / "before.docx")
    b = read_docx(ROOT / "examples" / "after.docx")
    result = compare_documents(a, b, include_equal=True)
    html = render_html(
        result,
        before_name="河岸观察活动安排 · 初稿",
        after_name="河岸观察活动安排 · 修订稿",
    ).encode("utf-8")
    figures = example_documents()
    figure_report = compare_documents(
        read_docx(figures["figure-before.docx"]),
        read_docx(figures["figure-after.docx"]),
        include_equal=True,
    )
    figure_html = render_html(
        figure_report,
        title="图片改动对照",
        before_name="两组观测 · 初稿",
        after_name="两组观测 · 修订稿",
    ).encode("utf-8")
    link_files = link_documents()
    link_report = compare_documents(read_docx(link_files["links-before.docx"]),
                                    read_docx(link_files["links-after.docx"]), include_equal=True)
    link_html = render_html(link_report, before_name="河口资料索引 · 初稿",
                            after_name="河口资料索引 · 修订稿", title="超链接目标对照").encode("utf-8")
    with tempfile.TemporaryDirectory() as temp:
        app = Path(temp) / "foliodelta.pyz"
        build(app)
        assets = {
            ROOT / "report.html": html,
            ROOT / "figures.html": figure_html,
            ROOT / "links.html": link_html,
            ROOT / "examples" / "review.docx": render_review_docx(
                result, before_name="before.docx", after_name="after.docx"
            ),
            ROOT / "downloads" / app.name: app.read_bytes(),
            ROOT / "downloads" / (app.name + ".sha256"): app.with_name(
                app.name + ".sha256"
            ).read_bytes(),
        }
        for filename, data in figures.items():
            assets[ROOT / "examples" / "figures" / filename] = data
        for filename, data in link_files.items():
            assets[ROOT / "examples" / "links" / filename] = data
        for target, content in assets.items():
            if check:
                if not target.is_file() or target.read_bytes() != content:
                    raise SystemExit(
                        "Stale generated asset: " + target.relative_to(ROOT).as_posix()
                    )
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
    print("Verified" if check else "Generated", result["summary"])


if __name__ == "__main__":
    main()
