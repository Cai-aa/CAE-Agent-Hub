"""Knowledge-base search over kb/ (frozen-build docs, reviewed cases, rules). Token overlap with IDF; offline."""
from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path

from . import config

KB = config.REPO / "kb"
SUFFIXES = {".md", ".txt", ".json", ".yaml", ".yml"}
SNIPPET = 400
_WORD = re.compile(r"[a-z0-9_]+(?:[.\-][a-z0-9_]+)*")
_CJK = re.compile(r"[\u4e00-\u9fff]+")


def tokens(text: str) -> list[str]:
    t = text.lower()
    out = _WORD.findall(t)
    for run in _CJK.findall(t):
        out += [run[i:i + 2] for i in range(max(1, len(run) - 1))]
    return out


def _chunks(root: Path):
    for f in sorted(root.rglob("*")):
        if f.suffix not in SUFFIXES or not f.is_file():
            continue
        lines = f.read_text(errors="replace").splitlines()
        start, buf = 0, []
        for i, ln in enumerate(lines + [""]):
            if ln.strip() == "" or ln.startswith("#") or len("\n".join(buf)) > 1500:
                if buf:
                    yield f, start + 1, "\n".join(buf)
                buf, start = ([ln], i) if ln.strip() else ([], i + 1)
            else:
                if not buf:
                    start = i
                buf.append(ln)


def search(query: str, k: int = 5, root: Path = KB) -> list[dict]:
    chunks = list(_chunks(root))
    q = set(tokens(query))
    df = Counter()
    toks = []
    for _, _, text in chunks:
        ts = set(tokens(text))
        toks.append(ts)
        df.update(ts & q)
    n = len(chunks) or 1
    scored = []
    for (f, line, text), ts in zip(chunks, toks):
        s = sum(math.log(1 + n / df[t]) for t in q & ts)
        if s > 0:
            scored.append((s, f, line, text))
    scored.sort(key=lambda x: -x[0])
    return [{"file": str(f.relative_to(root.parent)), "line": line, "score": round(s, 3),
             "snippet": text[:SNIPPET] + ("…" if len(text) > SNIPPET else "")} for s, f, line, text in scored[:k]]
