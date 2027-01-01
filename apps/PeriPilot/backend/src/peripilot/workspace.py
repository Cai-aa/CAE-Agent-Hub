"""Workspace mode: the agent's file boundary. Bare names resolve inside DIR; paths outside DIR are refused.

Without a workspace (P1 spec scripts, replay) arguments are plain paths.
"""
from __future__ import annotations

import datetime as _dt
import json
import re
from pathlib import Path

from .errors import PeriError

_NAME = re.compile(r"^[A-Za-z0-9_.@-]+$")


class Workspace:
    def __init__(self, root: str | Path | None):
        self.root = Path(root).resolve() if root else None
        if self.root:
            for d in ("specs", "snapshots", "runs", "evidence", "out"):
                (self.root / d).mkdir(parents=True, exist_ok=True)

    @property
    def active(self) -> bool:
        return self.root is not None

    def _inside(self, p: Path) -> Path:
        p = p.resolve()
        if self.root and not p.is_relative_to(self.root):
            raise PeriError("USAGE", f"path outside the workspace: {p}")
        return p

    def _resolve(self, arg: str | Path, sub: str, suffix: str = "") -> Path:
        s = str(arg)
        if self.root and _NAME.match(s) and "/" not in s:
            return self.root / sub / f"{s}{suffix}"
        return self._inside(Path(s)) if self.root else Path(s)

    def file(self, arg: str | Path) -> Path:
        """A file the caller names by its path. A relative path is looked up in the workspace first."""
        p = Path(arg).expanduser()
        if not self.root:
            return p
        if not p.is_absolute() and (self.root / p).exists():
            p = self.root / p
        try:
            return self._inside(p)
        except PeriError as e:
            raise PeriError("USAGE", f"{e.message}; copy the file, with the files it names, into {self.root}") from None

    def spec(self, arg) -> Path:
        return self._resolve(arg, "specs", ".json")

    def recs(self, spec_path: Path) -> Path:
        return spec_path.with_name(spec_path.name.removesuffix(".json") + ".recs.json")

    def archive(self, spec_path: Path, revision: int) -> Path:
        return spec_path.with_name(f"{spec_path.name.removesuffix('.json').split('@')[0]}@r{revision}.json")

    def snapshot(self, arg) -> Path:
        return self._resolve(arg, "snapshots")

    def run(self, arg) -> Path:
        return self._resolve(arg, "runs")

    def dir(self, arg, sub: str) -> Path:
        return self._resolve(arg, sub)

    def snap_root(self, given=None) -> Path:
        if given is not None:
            return self._inside(Path(given)) if self.root else Path(given)
        if not self.root:
            raise PeriError("USAGE", "--root is required outside a workspace")
        return self.root / "snapshots"

    def store(self, given=None) -> Path:
        if given is not None:
            return self._inside(Path(given)) if self.root else Path(given)
        if not self.root:
            raise PeriError("USAGE", "--store is required outside a workspace")
        return self.root / "runs"

    def evidence(self, run_id: str, given=None) -> Path:
        if given is not None:
            return self._inside(Path(given)) if self.root else Path(given)
        if not self.root:
            raise PeriError("USAGE", "--out is required outside a workspace")
        return self.root / "evidence" / run_id

    def ledger(self) -> Path:
        if not self.root:
            raise PeriError("USAGE", "repairs need a workspace (--ws)")
        return self.root / "repairs.jsonl"

    def dump(self, cmd: str, obj) -> Path:
        ts = _dt.datetime.now().strftime("%Y%m%dT%H%M%S%f")
        base = self.root / "out" if self.root else Path("/tmp")
        p = base / f"{ts}-{cmd.replace(' ', '-')}.json"
        p.write_text(json.dumps(obj, indent=1, default=str) + "\n")
        return p
