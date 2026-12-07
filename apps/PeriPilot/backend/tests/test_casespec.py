import pytest

from peripilot import casespec as cs, profile
from peripilot.errors import PeriError


def minimal():
    s = cs.new("t")
    for path, v in [("protected.geometry.type", "two_point"), ("protected.geometry.L", 1e-3),
                    ("protected.precrack", None), ("protected.material.rho", 2440.0),
                    ("protected.material.E", 72e9), ("protected.material.nu", 0.22),
                    ("protected.material.G0", 3.8), ("protected.model.constitutive", "lps_elastic"),
                    ("protected.model.influence", "one"), ("protected.model.damage", "critical_stretch"),
                    ("protected.model.horizon", 3.015e-3), ("protected.qoi", ["displacement_history"]),
                    ("protected.acceptance", {"damage_reconstruction": False})]:
        s = cs.set_field(s, path, v, "user")
    return cs.set_field(s, "protected.loading[+]", {"name": "a", "region": "x < 0", "type": "initial_displacement",
                                                   "dir": "x", "value": -1e-7}, "user")


def test_new_spec_is_all_unknown_and_valid():
    s = cs.new("x")
    assert s["status"] == "draft" and s["revision"] == 1
    assert {g["path"] for g in cs.gaps(s)} >= {"protected.material.E", "protected.loading", "env.mpi_ranks"}


def test_set_requires_known_source_and_rule_for_derived():
    s = cs.new("x")
    with pytest.raises(PeriError) as e:
        cs.set_field(s, "protected.material.E", 1.0, "llm")
    assert e.value.code == "SPEC_SCHEMA"
    with pytest.raises(PeriError):
        cs.set_field(s, "protected.material.E", 1.0, "derived")
    with pytest.raises(PeriError) as e:
        cs.set_field(s, "protected.material.Young", 1.0, "user")
    assert e.value.code == "SPEC_BAD_PATH"


def test_freeze_refuses_unknown_protected():
    s = minimal()
    s = cs.set_field(s, "protected.material.G0", 3.8, "user")
    s["protected"]["material"]["G0"] = cs.unknown()
    with pytest.raises(PeriError) as e:
        cs.freeze(s)
    assert e.value.code == "SPEC_UNKNOWN_PROTECTED" and "protected.material.G0" in e.value.data["fields"]


def test_freeze_derives_s0_as_assumed_and_hashes():
    f = cs.freeze(minimal())
    s0 = f["protected"]["model"]["s0"]
    assert s0["source"] == "derived" and s0["rule"] == "R-CAL-01" and s0["status"] == "assumed"
    assert s0["value"] == pytest.approx(profile.s0_from_G0(3.8, 72e9, 0.22, 3.015e-3))
    assert f["frozen_hash"] == cs.spec_hash(f)
    cs.require_frozen(f)
    with pytest.raises(PeriError) as e:
        cs.set_field(f, "numerics.h", 1e-3, "user")
    assert e.value.code == "SPEC_NOT_DRAFT"


def test_edit_after_freeze_is_detected():
    f = cs.freeze(minimal())
    f["protected"]["material"]["E"]["value"] = 70e9
    with pytest.raises(PeriError) as e:
        cs.require_frozen(f)
    assert e.value.code == "SPEC_NOT_FROZEN"


def test_revise_links_parent():
    f = cs.freeze(minimal())
    r = cs.revise(f)
    assert (r["status"], r["revision"], r["parent_revision"]) == ("draft", 2, 1)
    r2 = cs.freeze(cs.set_field(r, "protected.material.nu", 0.25, "user"))
    assert r2["frozen_hash"] != f["frozen_hash"]


def test_user_s0_is_kept_not_rederived():
    s = cs.set_field(minimal(), "protected.model.s0", 1e-3, "user")
    assert cs.freeze(s)["protected"]["model"]["s0"]["value"] == 1e-3   # R-CAL-01 will FAIL it later


def test_s0_matches_silling_askari_at_quarter_nu():
    E, d, G0 = 72e9, 1e-3, 3.8
    K, _ = profile.moduli(E, 0.25)
    sa = (5 * G0 / (9 * K * d)) ** 0.5
    assert profile.s0_from_G0(G0, E, 0.25, d) == pytest.approx(sa, rel=1e-12)
