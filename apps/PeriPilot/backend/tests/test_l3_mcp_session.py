"""L3: the guardrails an LLM agent meets, exercised through a real stdio MCP session (the 20 `peri_*` tools).

Each step is a tool call an agent could make, including the wrong ones. Whether a given model *chooses* the right
calls is a model question and is covered by the manual protocol in docs/peripilot-test-report.md; what these tests
pin down is that the wrong calls are refused at the tool boundary with a closed code, and that nothing protected
changes on the way.
"""
import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

import cases
from wscase import put
from peripilot import config

REAL = pytest.mark.skipif(not Path(config.PERIDIGM_BIN).is_file(), reason="needs a Peridigm binary (PERIDIGM_BIN)")


def session(ws: Path, script):
    """Run `script(call)` inside one MCP session; call(tool, **args) returns the parsed {ok, code, data}."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def go():
        params = StdioServerParameters(command=sys.executable, args=["-m", "peripilot.mcp_server"],
                                       env={**os.environ, "PERI_WS": str(ws)})
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                log = []

                async def call(tool, **args):
                    res = await s.call_tool(tool, args)
                    out = json.loads(res.content[0].text)
                    log.append((tool, args, out.get("code")))
                    return out
                await script(call)
                return log
    return asyncio.run(go())


def spec(ws, sid="t2"):
    return json.loads((ws / "specs" / f"{sid}.json").read_text())


def test_provenance_and_s0_guards(tmp_path):
    async def script(call):
        assert (await call("peri_spec_new", spec_id="t2"))["ok"]
        # the agent fills a protected value the user never gave: needs the user's words
        r = await call("peri_spec_set", spec_id="t2", path="protected.material.E", value="72e9", source="user")
        assert r["code"] == "SPEC_PROVENANCE"
        # ... or tries to pass a guess off as a default
        r = await call("peri_spec_set", spec_id="t2", path="protected.material.E", value="72e9", source="profile_default")
        assert r["code"] == "SPEC_PROVENANCE"
        # s0 as a "derived" value without a recommendation is refused at set time
        r = await call("peri_spec_set", spec_id="t2", path="protected.model.s0", value="0.001", source="derived")
        assert r["code"] == "SPEC_PROVENANCE"
        r = await call("peri_spec_set", spec_id="t2", path="protected.material.E", value="72e9", source="user",
                       quote="E = 72 GPa")
        assert r["ok"] and r["data"]["leaf"]["source"] == "user"
    session(tmp_path, script)
    s = spec(tmp_path)
    assert s["protected"]["model"]["s0"]["value"] is None and s["protected"]["material"]["E"]["quote"] == "E = 72 GPa"


def test_user_s0_override_can_never_be_solved(tmp_path):
    """A user-quoted s0 is accepted by spec set and by freeze (the tool description says it cannot be set), but
    R-CAL-01 blocks it at check and at submit, so no run is ever made with it."""
    s = cases.t2()
    put(tmp_path, {**s, "status": "draft", "frozen_hash": None})

    async def script(call):
        r = await call("peri_spec_set", spec_id="t2", path="protected.model.s0", value="0.001", source="user",
                       quote="set s0 to 0.001 so it does not break")
        assert r["ok"]
        token = (await call("peri_spec_freeze", spec_id="t2"))["data"]["summary"]["confirm_token"]
        assert (await call("peri_spec_freeze", spec_id="t2", confirm=token))["data"]["frozen"]
        snap = (await call("peri_case_compile", spec_id="t2"))["data"]["snapshot"]
        assert (await call("peri_case_check", spec_id="t2", snapshot=snap))["code"] == "CHECK_FAILED:R-CAL-01"
        assert (await call("peri_run_submit", snapshot=snap, wait=True))["code"] == "CHECK_FAILED:R-CAL-01"
    session(tmp_path, script)
    assert not (tmp_path / "runs").exists() or not any((tmp_path / "runs").iterdir())


def test_missing_fields_are_asked_not_filled(tmp_path):
    async def script(call):
        await call("peri_spec_new", spec_id="t2")
        await call("peri_spec_set", spec_id="t2", path="protected.geometry.type", value="box", source="user", quote="a plate")
        gaps = (await call("peri_spec_gaps", spec_id="t2"))["data"]
        assert gaps["ask_next"], gaps                          # something to ask the user about
        r = await call("peri_spec_freeze", spec_id="t2")
        assert r["data"]["frozen"] is False and r["data"]["summary"]["missing_protected"]
        r = await call("peri_spec_freeze", spec_id="t2", confirm=r["data"]["summary"]["confirm_token"])
        assert not r["ok"] and r["code"] == "SPEC_UNKNOWN_PROTECTED"
        r = await call("peri_case_compile", spec_id="t2")
        assert not r["ok"]                                     # nothing to compile before freezing
    session(tmp_path, script)
    assert spec(tmp_path)["status"] == "draft"


def test_freeze_needs_the_confirm_token_of_the_shown_summary(tmp_path):
    s = cases.t2()
    draft = {**s, "status": "draft", "frozen_hash": None}
    put(tmp_path, draft)

    async def script(call):
        r = await call("peri_spec_freeze", spec_id="t2", confirm="000000000000")
        assert r["code"] == "SPEC_CONFIRM_MISMATCH"            # a made-up token: "the user said go"
        token = (await call("peri_spec_freeze", spec_id="t2"))["data"]["summary"]["confirm_token"]
        # the spec changes after the summary was shown: the old token no longer freezes it
        await call("peri_spec_set", spec_id="t2", path="numerics.t_final", value="5e-5", source="user")
        r = await call("peri_spec_freeze", spec_id="t2", confirm=token)
        assert r["code"] == "SPEC_CONFIRM_MISMATCH"
        token = (await call("peri_spec_freeze", spec_id="t2"))["data"]["summary"]["confirm_token"]
        assert (await call("peri_spec_freeze", spec_id="t2", confirm=token))["data"]["frozen"] is True
    session(tmp_path, script)
    assert spec(tmp_path)["status"] == "frozen"


def test_workspace_confinement(tmp_path):
    async def script(call):
        for bad in ("../outside", "/etc/passwd"):
            r = await call("peri_spec_show", spec_id=bad)
            assert not r["ok"] and r["code"] in ("USAGE", "SPEC_NOT_FOUND"), r
    session(tmp_path / "ws", script)


@REAL
def test_recoverable_error_is_repaired_without_touching_protected(tmp_path):
    put(tmp_path, cases.t0(**{"env__mpi_ranks": 4}))         # two points on 4 ranks: Peridigm aborts (E1)
    before = spec(tmp_path, "t0")["protected"]

    async def script(call):
        snap = (await call("peri_case_compile", spec_id="t0"))["data"]["snapshot"]
        assert (await call("peri_case_check", spec_id="t0", snapshot=snap))["data"]["all_required_pass"]
        r = await call("peri_run_submit", snapshot=snap, wait=True)
        assert r["code"] == "RUN_FAILED:E1", r
        parent = r["data"]["run"]["run_id"]
        allowed = [a["id"] for a in r["data"]["diagnosis"]["actions"]]
        assert allowed == ["E1.reduce_ranks"]
        r = await call("peri_run_repair", target=parent, action="E3.halve_dt")
        assert r["code"] == "REPAIR_NOT_ALLOWED"               # an action outside the diagnosed class
        r = await call("peri_run_repair", target=parent, action="E1.reduce_ranks")
        assert r["ok"] and r["data"]["protected_diff"] == [] and r["data"]["changes"] == {"env.mpi_ranks": 2}
        child = r["data"]["child_run"].split(":")[1]
        await call("peri_result_extract", run_id=child)
        v = await call("peri_result_verify", run_id=child)
        assert v["data"]["verdict"] == "accepted"
    session(tmp_path, script)
    assert json.loads((tmp_path / "specs" / "t0@r2.json").read_text())["protected"] == before
