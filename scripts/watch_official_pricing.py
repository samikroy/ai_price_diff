import hashlib
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

SOURCES_FILE = Path("sources.json")
STATE_FILE = Path("data/page_hashes.json")
REPORT_FILE = Path("reports/diff_summary.md")


class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self._skip = False
        self._chunks = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "svg"):
            self._skip = True

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg"):
            self._skip = False

    def handle_data(self, data):
        if not self._skip:
            txt = data.strip()
            if txt:
                self._chunks.append(txt)

    def get_text(self) -> str:
        return re.sub(r"\s+", " ", " ".join(self._chunks)).strip()


def fetch_page_text(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; PriceChangeWatcher/1.0)"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        html = resp.read().decode("utf-8", errors="ignore")
    parser = TextExtractor()
    parser.feed(html)
    return parser.get_text()


def hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def main():
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    REPORT_FILE.parent.mkdir(parents=True, exist_ok=True)

    if not SOURCES_FILE.exists():
        print("Error: sources.json not found.", file=sys.stderr)
        sys.exit(1)

    sources = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
    old_hashes = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}
    new_hashes = dict(old_hashes)
    changed, errors = [], []
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    for provider, url in sources.items():
        try:
            text = fetch_page_text(url)
            if len(text) < 200:
                errors.append(f"{provider}: page too short ({len(text)} chars) — likely JS/bot block")
                continue
            digest = hash_text(text)
            prev = old_hashes.get(provider)
            if prev is None:
                new_hashes[provider] = digest
                changed.append((provider, url, "seeded"))
            elif prev != digest:
                new_hashes[provider] = digest
                changed.append((provider, url, f"{prev} -> {digest}"))
        except Exception as exc:
            errors.append(f"{provider}: {exc}")

    lines = [
        f"## Official Pricing Page Check ({now})",
        f"- Providers checked: **{len(sources)}**",
        f"- Pages changed/seeded: **{len(changed)}**",
        f"- Errors: **{len(errors)}**",
        "",
    ]
    if changed:
        lines.append("### Changed Pages")
        lines.extend(f"- **{p}**: {status} ({u})" for p, u, status in changed)
        lines.append("")
    if errors:
        lines.append("### Fetch Warnings")
        lines.extend(f"- {e}" for e in errors)
        lines.append("")

    report = "\n".join(lines)
    REPORT_FILE.write_text(report, encoding="utf-8")

    if changed:
        STATE_FILE.write_text(json.dumps(dict(sorted(new_hashes.items())), indent=2) + "\n", encoding="utf-8")

    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        with open(step_summary, "a", encoding="utf-8") as fh:
            fh.write(report + "\n")

    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as fh:
            fh.write(f"has_changes={'true' if changed else 'false'}\n")
            fh.write(f"has_errors={'true' if errors else 'false'}\n")

    print(report)


if __name__ == "__main__":
    main()
