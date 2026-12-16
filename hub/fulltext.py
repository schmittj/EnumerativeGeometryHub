"""Fetch full texts of candidates deterministically, so that the agents read local text files instead of
fetching pages themselves (Claude's WebFetch cannot extract text from PDFs; this also keeps agent
context small).

    python3 -m hub.fulltext --date 2026-12-16        # fills .cache/fulltext/, records paths in candidates

arXiv: export.arxiv.org (arXiv's endpoint for programmatic access), one request every 3 seconds:
HTML version (math kept as LaTeX from the alttext attributes), else the PDF through pdftotext.
Hexagon, Zenodo, openai/math: the PDF through pdftotext. GitHub repositories: the README.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

from .common import ROOT, read_json, write_json

CACHE = ROOT / ".cache" / "fulltext"
UA = "EnumerativeGeometryHub/0.1 (research news digest; https://github.com/schmittj/EnumerativeGeometryHub)"
_last_arxiv = [0.0]


MAX_DOWNLOAD = 40_000_000


def _get(url: str, timeout: int = 120, headers: dict | None = None) -> tuple[int, bytes, str]:
    from .validate import safe_opener
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
    try:
        with safe_opener().open(req, timeout=timeout) as r:
            body = r.read(MAX_DOWNLOAD + 1)
            if len(body) > MAX_DOWNLOAD:
                return 413, b"", ""
            return r.status, body, r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        return e.code, b"", ""


def _arxiv_get(url: str) -> tuple[int, bytes, str]:
    wait = 3.1 - (time.time() - _last_arxiv[0])
    if wait > 0:
        time.sleep(wait)
    try:
        return _get(url)
    finally:
        _last_arxiv[0] = time.time()


def pdf_text(data: bytes) -> str:
    """pdftotext on an untrusted PDF inside bubblewrap: no network, no home, no capabilities, no
    user namespaces, seccomp filter; output capped while reading. Fails closed without bwrap."""
    import shutil
    import sys
    if not shutil.which("bwrap"):
        raise RuntimeError("bwrap missing: refusing to parse untrusted PDFs unsandboxed")
    ops = Path(__file__).resolve().parents[1] / "ops"
    with tempfile.TemporaryDirectory() as td:
        pdf, filt = Path(td) / "in.pdf", Path(td) / "seccomp.bpf"
        pdf.write_bytes(data)
        subprocess.run([sys.executable, str(ops / "seccomp_filter.py"), str(filt)], check=True)
        cmd = ["bwrap", "--unshare-all", "--unshare-user", "--disable-userns", "--die-with-parent", "--new-session", "--cap-drop", "ALL",
               "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
               "--symlink", "usr/lib64", "/lib64", "--tmpfs", "/tmp", "--proc", "/proc", "--dev", "/dev",
               "--ro-bind", str(pdf), "/tmp/in.pdf", "--clearenv", "--setenv", "PATH", "/usr/bin",
               "--seccomp", "SECCOMP_FD", "pdftotext", "-q", "-layout", "/tmp/in.pdf", "-"]
        import resource
        outf = Path(td) / "out.txt"
        with open(filt, "rb") as fh, open(outf, "wb") as of:
            cmd[cmd.index("SECCOMP_FD")] = str(fh.fileno())
            lim = lambda: resource.setrlimit(resource.RLIMIT_FSIZE, (5_000_000, 5_000_000))  # noqa: E731
            try:
                subprocess.run(cmd, stdout=of, stderr=subprocess.DEVNULL, pass_fds=(fh.fileno(),), timeout=180,
                               preexec_fn=lim)
            except subprocess.TimeoutExpired:
                return ""
        return outf.read_bytes()[:3_000_000].decode("utf-8", "replace")


def html_text(page: str) -> str:
    page = re.sub(r"(?s)<(script|style|nav|header|footer)\b.*?</\1>", " ", page)
    page = re.sub(r'(?s)<math\b[^>]*\balttext="([^"]*)"[^>]*>.*?</math>', lambda m: " $" + html.unescape(m.group(1)) + "$ ", page)
    page = re.sub(r"(?i)<(br|/p|/div|/h[1-6]|/li|/tr)\b[^>]*>", "\n", page)
    page = html.unescape(re.sub(r"<[^>]+>", " ", page))
    page = re.sub(r"[ \t]+", " ", page)
    return re.sub(r"\n\s*\n+", "\n\n", page).strip()


def fetch_text(c: dict) -> tuple[str, str]:
    """(text, how) for a candidate; text empty if unavailable."""
    src = c.get("source", "")
    if src == "arXiv":
        aid = c["arxiv_id"]
        st, body, _ = _arxiv_get(f"https://export.arxiv.org/html/{aid}")
        if st == 200 and len(body) > 20000:
            return html_text(body.decode("utf-8", "replace")), "arXiv HTML"
        st, body, ct = _arxiv_get(f"https://export.arxiv.org/pdf/{aid}")
        if st == 200 and body[:4] == b"%PDF":
            return pdf_text(body), "arXiv PDF"
        return "", f"arXiv unavailable ({st})"
    pdf = c.get("pdf")
    if src == "Hexagon" and not pdf:
        pdf = c["url"].replace("/abs/", "/pdf/")
    if src.startswith("openai/math") and not pdf:
        folder = c["id"].rsplit("/", 1)[1]
        st, body, _ = _get(f"https://api.github.com/repos/openai/math/contents/preprints/{urllib.parse.quote(folder)}")
        if st == 200:
            names = [x["name"] for x in json.loads(body) if x["name"].endswith(".pdf")]
            if names:
                pdf = f"https://raw.githubusercontent.com/openai/math/main/preprints/{folder}/{names[0]}"
    if src == "GitHub":
        repo = c["id"].split(":", 1)[1]
        st, body, _ = _get(f"https://api.github.com/repos/{repo}/readme", headers={"Accept": "application/vnd.github.raw"})
        return (body.decode("utf-8", "replace"), "GitHub README") if st == 200 else ("", f"README unavailable ({st})")
    if pdf:
        time.sleep(1)
        st, body, _ = _get(pdf)
        if st == 200 and body[:4] == b"%PDF":
            return pdf_text(body), f"{src} PDF"
        return "", f"PDF unavailable ({st})"
    if src in ("Web discovery",) and c.get("url", "").startswith("https://"):
        st, body, ct = _get(c["url"])
        if st == 200 and body[:4] == b"%PDF":
            return pdf_text(body), "web PDF"
        if st == 200 and "html" in ct:
            return html_text(body.decode("utf-8", "replace"))[:200000], "web page"
        return "", f"web unavailable ({st})"
    return "", "no full text source"


def safe(cid: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", cid)[:150]


def _one(c: dict) -> None:
    path = CACHE / (safe(c["id"]) + ".txt")
    meta = CACHE / (safe(c["id"]) + ".how")
    if path.exists() and meta.exists():
        return
    try:
        text, how = fetch_text(c)
    except Exception as e:  # noqa: BLE001
        text, how = "", f"error {e!r}"[:200]
    path.write_text(text)
    meta.write_text(how)


def prefetch(cands: dict, threads: int = 8) -> dict:
    """Fill the cache for all candidates (and replacements); record `fulltext` = cache file name or ''.
    arXiv sequentially (rate limit), other sources in parallel."""
    import concurrent.futures as cf
    CACHE.mkdir(parents=True, exist_ok=True)
    allc = cands["candidates"] + cands.get("replacements", [])
    with cf.ThreadPoolExecutor(threads) as pool:
        futs = [pool.submit(_one, c) for c in allc if c.get("source") != "arXiv"]
        for c in allc:
            if c.get("source") == "arXiv":
                _one(c)
        for f in futs:
            f.result()
    stats = {}
    for c in allc:
        path, meta = CACHE / (safe(c["id"]) + ".txt"), CACHE / (safe(c["id"]) + ".how")
        how = meta.read_text() if meta.exists() else ""
        c["fulltext"] = path.name if path.exists() and path.stat().st_size > 2000 else ""
        c["fulltext_source"] = how
        k = how.split(" (")[0]
        stats[k] = stats.get(k, 0) + 1
    cands["fulltext_stats"] = stats
    return cands


def copy_into(job: Path, cands: dict) -> None:
    """Copy the cached texts of the candidates into job/fulltext/."""
    (job / "fulltext").mkdir(exist_ok=True)
    for c in cands["candidates"] + cands.get("replacements", []):
        if c.get("fulltext"):
            (job / "fulltext" / c["fulltext"]).write_text((CACHE / c["fulltext"]).read_text())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True, nargs="+")
    a = ap.parse_args()
    for d in a.date:
        p = ROOT / "data" / "candidates" / f"{d}.json"
        cands = prefetch(read_json(p))
        write_json(p, cands)
        print(d, cands["fulltext_stats"], flush=True)


if __name__ == "__main__":
    main()
