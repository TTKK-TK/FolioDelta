import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from foliodelta.cli import main

ROOT = Path(__file__).resolve().parents[1]
A = ROOT / "examples" / "before.docx"
B = ROOT / "examples" / "after.docx"


class CliTests(unittest.TestCase):
    def call(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def test_inspection_fields_and_revision_views(self):
        code, text, _ = self.call("inspect", B, "--view", "original")
        self.assertEqual(code, 0)
        parsed = json.loads(text)
        self.assertTrue(any("08:30" in b["text"] for b in parsed["stories"]["body"]))
        self.assertIn("header:s1:default", parsed["stories"])

    def test_status_codes_and_machine_readable_output(self):
        code, out, _ = self.call(
            "compare", A, B, "--fail-on-change", "--format", "json"
        )
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertGreater(report["summary"]["modified"], 0)
        self.assertTrue(any(r["math_changed"] for r in report["rows"]))
        self.assertEqual(self.call("compare", A, A, "--fail-on-change")[0], 0)
        self.assertEqual(self.call("compare", A, A.with_suffix(".absent"))[0], 2)

    def test_writes_summary_and_html_without_overwriting_inputs(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "report.html"
            self.assertEqual(
                self.call("compare", A, B, "--format", "html", "-o", out)[0], 0
            )
            data = out.read_bytes()
            self.assertIn(b"<!doctype html", data.lower())
            self.assertEqual(self.call("compare", A, B, "-o", out)[0], 2)
            self.assertEqual(out.read_bytes(), data)
            self.assertEqual(self.call("compare", A, B, "--force", "-o", out)[0], 0)
            self.assertIn(b"FolioDelta", out.read_bytes())
            self.assertEqual(self.call("compare", A, B, "--force", "-o", A)[0], 2)

    def test_portable_zipapp_matches_source_checkout(self):
        with tempfile.TemporaryDirectory() as folder:
            app = Path(folder) / "foliodelta.pyz"
            proc = subprocess.run(
                [sys.executable, str(ROOT / "tools" / "build_zipapp.py"), str(app)],
                capture_output=True,
                check=True,
            )
            snapshot = app.read_bytes()
            subprocess.run(
                [sys.executable, str(ROOT / "tools" / "build_zipapp.py"), str(app)],
                capture_output=True,
                check=True,
            )
            self.assertEqual(snapshot, app.read_bytes())
            self.assertEqual(len(proc.stdout.decode().strip()), 64)
            run = subprocess.run(
                [
                    sys.executable,
                    str(app),
                    "compare",
                    str(A),
                    str(B),
                    "--format",
                    "json",
                ],
                cwd=folder,
                capture_output=True,
                check=True,
            )
            self.assertEqual(
                json.loads(run.stdout),
                json.loads(self.call("compare", A, B, "--format", "json")[1]),
            )


    def test_word_packet_never_replaces_an_input_and_works_as_binary_stdout(self):
        with tempfile.TemporaryDirectory() as folder:
            left, right = Path(folder) / A.name, Path(folder) / B.name
            left.write_bytes(A.read_bytes())
            right.write_bytes(B.read_bytes())
            for source in left, right:
                self.assertEqual(self.call("compare", left, right, "--format", "docx", "-o", source, "--force")[0], 2)
            self.assertEqual([left.read_bytes(), right.read_bytes()], [A.read_bytes(), B.read_bytes()])
            out = Path(folder) / "review.docx"
            self.assertEqual(self.call("compare", left, right, "--format", "docx", "-o", out)[0], 0)
            pipe = subprocess.run([sys.executable, "-m", "foliodelta", "compare", str(left), str(right),
                                   "--format", "docx"], cwd=ROOT, capture_output=True, check=True)
            self.assertEqual(pipe.stdout, out.read_bytes())
            self.assertEqual(out.read_bytes(), (ROOT / "examples" / "review.docx").read_bytes())


if __name__ == "__main__":
    unittest.main()
