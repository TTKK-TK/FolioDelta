"""Command-line interface. Reads local files and emits a self-contained review."""

import argparse
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path
from xml.etree.ElementTree import ParseError

from . import __version__
from .compare import compare_documents
from .ooxml import read_docx
from .report import render_html
from .review_docx import render_review_docx


def _args():
    parser = argparse.ArgumentParser(
        prog="foliodelta", description="Compare Word documents locally."
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    compare = commands.add_parser(
        "compare", help="Compare structure, text, embedded pictures and native Word math."
    )
    compare.add_argument("before", type=Path)
    compare.add_argument("after", type=Path)
    compare.add_argument(
        "--format", choices=("summary", "json", "html", "docx"), default="summary"
    )
    compare.add_argument(
        "--before-view", choices=("accepted", "original"), default="accepted"
    )
    compare.add_argument(
        "--after-view", choices=("accepted", "original"), default="accepted"
    )
    compare.add_argument(
        "--include-equal",
        action="store_true",
        help="Include matching blocks in the output.",
    )
    compare.add_argument(
        "--fail-on-change",
        action="store_true",
        help="Return 1 for a semantic difference, 2 for an input/output error.",
    )
    inspect = commands.add_parser(
        "inspect", help="Inspect the normalized structure of one document as JSON."
    )
    inspect.add_argument("document", type=Path)
    inspect.add_argument("--view", choices=("accepted", "original"), default="accepted")
    server = commands.add_parser(
        "serve", help="Open a comparison interface on this computer only."
    )
    server.add_argument(
        "--port",
        type=int,
        default=0,
        help="Loopback port (0: choose an available port).",
    )
    server.add_argument(
        "--open",
        action="store_true",
        dest="open_browser",
        help="Open the interface in your browser.",
    )
    for command in (compare, inspect):
        command.add_argument(
            "-o",
            "--output",
            type=Path,
            help="Destination file (default: standard output).",
        )
        command.add_argument(
            "--force",
            action="store_true",
            help="Replace an existing output; input documents are always protected.",
        )
    return parser


def _json(data):
    return json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def write_result(text, destination, source_paths, force=False):
    data = text if isinstance(text, bytes) else text.encode("utf-8")
    if destination is None:
        if isinstance(text, bytes) and (sys.stdout.isatty() or not hasattr(sys.stdout, "buffer")):
            raise ValueError("Use --output review.docx to save the Word review.")
        if hasattr(sys.stdout, "buffer"):
            sys.stdout.buffer.write(data)
        else:
            sys.stdout.write(text)
        return
    destination = Path(destination)
    for source in source_paths:
        if destination.resolve() == source.resolve() or (
            destination.exists() and source.exists() and destination.samefile(source)
        ):
            raise ValueError("The output would replace an input document.")
    if not force:
        with destination.open("xb") as out:
            try:
                out.write(data)
                out.flush()
            except OSError:
                out.close()
                destination.unlink(missing_ok=True)
                raise
        return
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as out:
            temp_name = out.name
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp_name, destination)
    finally:
        if temp_name:
            Path(temp_name).unlink(missing_ok=True)


def _summary(report):
    counts = report["summary"]
    lines = [
        "FolioDelta",
        "  ".join(
            f"{key}: {counts[key]}"
            for key in ("added", "removed", "modified", "moved", "equal")
        ),
    ]
    for row in report["rows"]:
        if row["change"] == "equal":
            continue
        old = row.get("before") or {}
        new = row.get("after") or {}
        text = (new.get("text") or old.get("text") or row["kind"]).replace("\n", " ↵ ")
        if len(text) > 90:
            text = text[:87] + "…"
        if row.get("figure_changed"):
            text += " [figure: " + ", ".join(row["figure_fields"]) + "]"
        if row.get("link_changed"):
            text += " [link: " + ", ".join(row["link_fields"]) + "]"
        lines.append(
            f"{row['change']:8} {row['story']}  {old.get('locator', '—')} → {new.get('locator', '—')}  {text}"
        )
    diagnostics = report.get("diagnostics", {})
    total = sum(len(value) for value in diagnostics.values() if isinstance(value, list))
    if total:
        lines.append(f"Reader/comparison diagnostics: {total} (see JSON or HTML).")
    return "\n".join(lines) + "\n"


def main(argv=None):
    args = _args().parse_args(argv)
    try:
        if args.command == "serve":
            from .web import serve

            if not 0 <= args.port <= 65535:
                raise ValueError("Port must be between 0 and 65535.")
            serve(args.port, args.open_browser)
            return 0
        if args.command == "inspect":
            document = read_docx(args.document, revision_view=args.view)
            write_result(_json(document), args.output, [args.document], args.force)
            return 0
        before = read_docx(args.before, revision_view=args.before_view)
        after = read_docx(args.after, revision_view=args.after_view)
        report = compare_documents(before, after, include_equal=args.include_equal)
        if args.format == "docx":
            result = render_review_docx(report, before_name=args.before.name, after_name=args.after.name)
        elif args.format == "html":
            result = render_html(
                report, before_name=args.before.name, after_name=args.after.name
            )
        elif args.format == "json":
            result = _json(report)
        else:
            result = _summary(report)
        write_result(result, args.output, [args.before, args.after], args.force)
        changed = any(
            report["summary"][kind]
            for kind in ("added", "removed", "modified", "moved")
        )
        return 1 if args.fail_on_change and changed else 0
    except FileExistsError:
        print(
            "foliodelta: output already exists; use --force or choose another filename.",
            file=sys.stderr,
        )
    except (OSError, ValueError, TypeError, zipfile.BadZipFile, ParseError) as error:
        print(f"foliodelta: {error}", file=sys.stderr)
    return 2
