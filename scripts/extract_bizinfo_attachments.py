#!/usr/bin/env python3
"""Download the attachments of a collected corpus and pull out the fields the
page itself does not carry.

기업마당 detail pages carry six fields and no 제출서류. The 제출서류, 지원대상 and
신청 제외 sentences live in the attached 공고문 (PDF or HWPX here), so a warden
that only reads the page can never check them. This script keeps the file, its
plain text, and the sentence spans around the headings we care about.

Usage:
    python3 scripts/extract_bizinfo_attachments.py dataset/bizinfo/2026-12-09
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
import urllib.request
import zipfile
from pathlib import Path
from xml.etree import ElementTree

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
HEADINGS = (
    "제출서류",
    "제출 서류",
    "지원대상",
    "지원 대상",
    "신청자격",
    "신청 자격",
    "신청제외",
    "신청 제외",
    "지원제외",
    "지원 제외",
    "결격",
    "중복지원",
    "중복 지원",
    "참여제한",
    "참여 제한",
)


def download(url: str, target: Path) -> None:
    if target.exists() and target.stat().st_size > 1000:
        return
    request = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://www.bizinfo.go.kr/"})
    with urllib.request.urlopen(request, timeout=60) as response:
        target.write_bytes(response.read())


def download_links(page_html: str) -> list[tuple[str, str]]:
    """The page's real download links.

    The `fileLoad('/webapp/upload/...')` argument in the onclick attribute is a
    display path and answers 404. The link the download button uses is
    `/cmm/fms/fileDown.do?atchFileId=...&fileSn=...&downloadToken=...`, and its
    title carries the file name.
    """
    links = []
    pattern = re.compile(
        r'href="(/cmm/fms/fileDown\.do\?[^"]+)"[^>]*title="첨부파일\s*([^"]+?)\s*다운로드"',
        re.S,
    )
    for match in pattern.finditer(page_html):
        href = html.unescape(match.group(1))
        name = html.unescape(match.group(2))
        links.append((name, "https://www.bizinfo.go.kr" + href))
    return links


def hwpx_text(path: Path) -> str:
    chunks: list[str] = []
    with zipfile.ZipFile(path) as archive:
        names = [n for n in archive.namelist() if re.match(r"Contents/section\d+\.xml$", n)]
        for name in sorted(names):
            root = ElementTree.fromstring(archive.read(name))
            for paragraph in root.iter():
                if paragraph.tag.endswith("}p"):
                    line = "".join(t.text or "" for t in paragraph.iter() if t.tag.endswith("}t"))
                    if line.strip():
                        chunks.append(line.strip())
    return "\n".join(chunks)


def pdf_text(path: Path) -> str:
    # pypdf (BSD) rather than PyMuPDF (AGPL): the repo is Apache-2.0 and the
    # submission has to be reproducible without a copyleft dependency.
    from pypdf import PdfReader  # noqa: PLC0415

    reader = PdfReader(str(path))
    chunks = []
    for page in reader.pages:
        chunks.append(page.extract_text() or "")
    return "\n".join(chunks)


def extract_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".hwpx":
        return hwpx_text(path)
    if suffix == ".pdf":
        return pdf_text(path)
    if suffix == ".docx":
        import docx  # noqa: PLC0415

        return "\n".join(p.text for p in docx.Document(str(path)).paragraphs)
    return ""


def spans(text: str, heading: str, width: int = 260) -> list[str]:
    out = []
    flat = re.sub(r"[ \t]+", " ", text)
    for match in re.finditer(re.escape(heading), flat):
        start = max(0, match.start() - 10)
        snippet = flat[start : match.start() + width]
        snippet = re.sub(r"\s*\n\s*", " / ", snippet).strip()
        if snippet and snippet not in out:
            out.append(snippet)
        if len(out) >= 3:
            break
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("corpus", help="corpus directory produced by collect_bizinfo_corpus.py")
    parser.add_argument("--pause", type=float, default=0.4)
    args = parser.parse_args()

    root = Path(args.corpus)
    files_dir = root / "attachments"
    files_dir.mkdir(parents=True, exist_ok=True)
    results = {}
    for record_path in sorted((root / "notices").glob("*.json")):
        record = json.loads(record_path.read_text(encoding="utf-8"))
        pid = record["board"]["pblancId"]
        entry = {"id": pid, "title": record["notice"]["title"], "files": []}
        page_path = root / "notices" / f"{pid}.html"
        real_links = download_links(page_path.read_text(encoding="utf-8", errors="replace")) if page_path.exists() else []
        for attachment in record["notice"]["attachments"]:
            name = attachment["name"]
            url = next((u for n, u in real_links if n == name), None)
            if url is None and real_links:
                url = real_links[0][1]
            url = url or attachment["url"]
            safe = re.sub(r"[^\w.\-가-힣]", "_", name)[:110]
            target = files_dir / f"{pid}__{safe}"
            try:
                download(url, target)
            except Exception as error:  # noqa: BLE001
                entry["files"].append({"name": name, "error": str(error)})
                continue
            try:
                text = extract_text(target)
            except Exception as error:  # noqa: BLE001
                entry["files"].append({"name": name, "path": str(target), "error": f"extract: {error}"})
                continue
            text_path = target.with_suffix(target.suffix + ".txt")
            text_path.write_text(text, encoding="utf-8")
            found = {heading: spans(text, heading) for heading in HEADINGS}
            found = {k: v for k, v in found.items() if v}
            entry["files"].append(
                {
                    "name": name,
                    "path": str(target.relative_to(root)),
                    "chars": len(text),
                    "headings": sorted(found),
                    "snippets": found,
                }
            )
            print(f"{pid} {name[:40]} chars={len(text)} headings={sorted(found)}", flush=True)
            time.sleep(args.pause)
        results[pid] = entry
    (root / "attachments.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print("notices:", len(results), "files:", sum(len(v["files"]) for v in results.values()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
