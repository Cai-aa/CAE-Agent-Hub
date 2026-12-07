"""SolverBackend abstraction for PeriPilot Desktop Bridge.

Supports three execution backends behind one uniform interface:
1. `wsl_local`: local WSL Peridigm binary + live `peripilot` M1-M8 kernel.
2. `remote_linux`: transparent HTTP forwarding adapter to a remote Linux node
   running `python -m peripilot.bridge` (e.g., over SSH port-forwarding or LAN).
3. `offline_replay`: read-only replay of persisted verified evidence packs and
   Exodus outputs without requiring a live Peridigm executable.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


VALID_MODES = ("wsl_local", "remote_linux", "offline_replay")


def default_state_dir() -> Path:
    env = os.environ.get("PERI_BRIDGE_HOME")
    return Path(env).expanduser().resolve() if env else (Path.home() / ".peripilot").resolve()


@dataclass
class BackendConfig:
    mode: str = "wsl_local"
    workspaces_root: Path = field(default_factory=lambda: default_state_dir() / "workspaces")
    demo_packs_root: Path = field(default_factory=lambda: default_state_dir() / "demo_packs")
    remote_url: str = ""
    remote_token: str = ""
    ssh_hint: str = "ssh -L 8766:127.0.0.1:8765 user@hpc-node 'cd ~/peridigm-agent && .venv/bin/python -m peripilot.bridge --port 8765'"

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "workspaces_root": str(self.workspaces_root),
            "demo_packs_root": str(self.demo_packs_root),
            "remote_url": self.remote_url,
            "remote_token_set": bool(self.remote_token),
            "ssh_hint": self.ssh_hint,
            "supported_modes": [
                {
                    "id": "wsl_local",
                    "label": "WSL Local Peridigm",
                    "description": "Local WSL Ubuntu Peridigm 1.5.1 solver & live M1-M8 kernel",
                    "writable": True,
                },
                {
                    "id": "remote_linux",
                    "label": "Remote Linux Compute",
                    "description": "Forward kernel & solver requests to a remote Linux/HPC bridge node",
                    "writable": True,
                },
                {
                    "id": "offline_replay",
                    "label": "Offline Evidence Replay",
                    "description": "Deterministic read-only playback of archived Paper 13 evidence packs & Exodus 3D frames",
                    "writable": False,
                },
            ],
        }


class RemoteLinuxClient:
    """Thin stdlib HTTP client forwarding bridge API calls to a remote Linux PeriPilot bridge."""

    def __init__(self, base_url: str, token: str = "", timeout_s: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout_s = timeout_s

    def configured(self) -> bool:
        return bool(self.base_url)

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        h = {"Accept": "application/json", "Content-Type": "application/json"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        if extra:
            h.update(extra)
        return h

    def request_json(self, method: str, path: str, body: dict | None = None, timeout_s: float | None = None) -> tuple[int, dict]:
        if not self.configured():
            return 503, {
                "ok": False,
                "code": "REMOTE_NOT_CONFIGURED",
                "message": "Remote Linux bridge URL is not configured. Start `python -m peripilot.bridge` on the remote host (or via SSH tunnel) and enter its URL.",
            }
        url = f"{self.base_url}{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, headers=self._headers(), method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout_s or self.timeout_s) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, json.loads(raw) if raw else {"ok": True}
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", errors="replace")
            try:
                return e.code, json.loads(raw)
            except json.JSONDecodeError:
                return e.code, {"ok": False, "code": "REMOTE_HTTP_ERROR", "message": raw[-1000:]}
        except Exception as e:
            return 502, {
                "ok": False,
                "code": "REMOTE_UNREACHABLE",
                "message": f"Cannot reach remote Linux bridge at {url}: {e}",
            }

    def probe(self) -> dict[str, Any]:
        status, payload = self.request_json("GET", "/api/health", timeout_s=5.0)
        return {
            "reachable": status == 200 and bool(payload.get("ok")),
            "status_code": status,
            "url": self.base_url,
            "remote_health": payload if status == 200 else None,
            "error": None if status == 200 else payload.get("message"),
        }


class BackendManager:
    """Holds active backend config and resolves workspace directories for WSL local vs offline replay."""

    def __init__(self, config: BackendConfig | None = None):
        self.config = config or BackendConfig()
        self.config.workspaces_root.mkdir(parents=True, exist_ok=True)
        self.config.demo_packs_root.mkdir(parents=True, exist_ok=True)

    @property
    def mode(self) -> str:
        return self.config.mode

    def update(self, mode: str | None = None, remote_url: str | None = None,
               remote_token: str | None = None, ssh_hint: str | None = None) -> dict[str, Any]:
        if mode is not None:
            if mode not in VALID_MODES:
                raise ValueError(f"unsupported backend mode {mode!r}; expected one of {VALID_MODES}")
            self.config.mode = mode
        if remote_url is not None:
            self.config.remote_url = remote_url.strip()
        if remote_token is not None:
            self.config.remote_token = remote_token.strip()
        if ssh_hint is not None:
            self.config.ssh_hint = ssh_hint.strip()
        return self.config.to_public_dict()

    def remote_client(self) -> RemoteLinuxClient:
        return RemoteLinuxClient(self.config.remote_url, self.config.remote_token)

    def resolve_workspace_root(self, ws_id: str) -> tuple[Path, bool]:
        """Return (workspace_dir, is_readonly_pack)."""
        if "/" in ws_id or "\\" in ws_id or ws_id in ("", ".", ".."):
            raise ValueError(f"invalid workspace id: {ws_id!r}")
        pack_dir = self.config.demo_packs_root / ws_id
        ws_dir = self.config.workspaces_root / ws_id
        if self.mode == "offline_replay":
            if pack_dir.exists():
                return pack_dir, True
            if ws_dir.exists():
                return ws_dir, True
            raise FileNotFoundError(f"offline replay pack not found: {ws_id}")
        if ws_dir.exists():
            return ws_dir, False
        if pack_dir.exists():
            return pack_dir, True
        ws_dir.mkdir(parents=True, exist_ok=True)
        return ws_dir, False

    def list_workspaces(self) -> list[dict[str, Any]]:
        seen: dict[str, dict[str, Any]] = {}
        # Persisted demo packs first
        if self.config.demo_packs_root.exists():
            for p in sorted(self.config.demo_packs_root.iterdir()):
                if not p.is_dir():
                    continue
                meta_file = p / "demo_meta.json"
                meta = json.loads(meta_file.read_text()) if meta_file.exists() else {}
                seen[p.name] = {
                    "id": p.name,
                    "title": meta.get("title", p.name),
                    "subtitle": meta.get("subtitle", "Archived Paper 13 Evidence Pack"),
                    "kind": "demo_pack",
                    "readonly": True,
                    "scenario": meta.get("scenario", "replay"),
                    "path": str(p),
                    "has_exodus": any(p.glob("runs/*/out.e")),
                    "verdict": meta.get("verdict"),
                }
        # Writable workspaces (also visible in offline_replay as readonly)
        if self.config.workspaces_root.exists():
            for p in sorted(self.config.workspaces_root.iterdir()):
                if not p.is_dir() or p.name.startswith(("_", ".")):
                    continue
                meta_file = p / "demo_meta.json"
                meta = json.loads(meta_file.read_text()) if meta_file.exists() else {}
                seen[p.name] = {
                    "id": p.name,
                    "title": meta.get("title", p.name),
                    "subtitle": meta.get("subtitle", "Interactive WSL Workspace"),
                    "kind": "workspace",
                    "readonly": self.mode == "offline_replay",
                    "scenario": meta.get("scenario", "interactive"),
                    "path": str(p),
                    "has_exodus": any(p.glob("runs/*/out.e")),
                    "verdict": meta.get("verdict"),
                }
        return list(seen.values())
