"""Check local Markdown file links in README and docs; no network access.

Run: uv run --offline --no-sync python -m report_tools.check_links
"""

import re
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]


def main():
    files = [ROOT / "README.md", *(ROOT / "docs").glob("*.md")]
    errors = []
    checked = 0
    for source in files:
        text = source.read_text(encoding="utf-8")
        for match in re.finditer(r"(?<!!)\[[^\]]*\]\(([^)]+)\)|!\[[^\]]*\]\(([^)]+)\)", text):
            link = (match.group(1) or match.group(2)).strip()
            if not link or link.startswith(("http:", "https:", "mailto:", "#")):
                continue
            target = unquote(link.split("#", 1)[0])
            checked += 1
            if not (source.parent / target).exists():
                errors.append(f"{source.relative_to(ROOT)}: {link}")
    if errors:
        for error in errors:
            print(f"MISSING {error}", file=sys.stderr)
        return 1
    print(f"PASS: {len(files)} documents, {checked} local file links")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
