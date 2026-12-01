"""Make a repeatable, source-only Python zipapp and its SHA-256 checksum."""

import argparse
import hashlib
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
STAMP = (2024, 1, 1, 0, 0, 0)


def build(output):
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    paths = sorted(
        p
        for p in (ROOT / "foliodelta").rglob("*")
        if p.suffix in {".py", ".js", ".html", ".css"} and "__pycache__" not in p.parts
    )
    entries = [
        ("__main__.py", b"from foliodelta.cli import main\nraise SystemExit(main())\n")
    ]
    for path in paths:
        entries.append(
            (
                path.relative_to(ROOT).as_posix(),
                path.read_bytes().replace(b"\r\n", b"\n"),
            )
        )
    with ZipFile(output, "w") as package:
        for name, data in entries:
            info = ZipInfo(name, STAMP)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            # Source is small; storing it avoids platform-specific zlib output.
            info.compress_type = ZIP_STORED
            package.writestr(info, data)
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    output.with_name(output.name + ".sha256").write_bytes(
        (digest + "  " + output.name + "\n").encode("ascii")
    )
    return digest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "output", type=Path, nargs="?", default=ROOT / "downloads" / "foliodelta.pyz"
    )
    args = parser.parse_args()
    print(build(args.output))
