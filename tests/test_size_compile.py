import json
from pathlib import Path
import pytest
import yaml
from kit import compile as comp

ROOT = Path(__file__).resolve().parents[1]
SZ = ROOT / "out" / "sizing.json"
pytestmark = pytest.mark.skipif(not SZ.exists(), reason="run kit.size first")


def load():
    return json.load(open(SZ))


def test_drops_only_grow_the_list():
    for l in load()["lenders"].values():
        for s in l["segments"].values():
            vals = [s["if_rates_fall"][k] for k in sorted(s["if_rates_fall"], key=float)]
            assert vals == sorted(vals)
            assert vals[0] == s["in_the_money"]
            assert s["in_the_money"] <= s["of_loans"]


def test_lenders_are_letters_only():
    sz = load()
    labels = sorted(l["label"] for l in sz["lenders"].values())
    assert labels == [chr(ord("A") + i) for i in range(len(labels))]


def test_config_has_every_state_and_guardrail():
    sz = load()
    l = next(iter(sz["lenders"].values()))
    cfg = comp.compile_lender(sz, l, sz["market"])
    assert set(cfg["states"]) == set(l["by_state"])
    assert cfg["lender"].startswith("Lender ")
    assert any("AI assistant" in g for g in cfg["agent_guardrails"])
    for st, info in cfg["states"].items():
        assert 0 < info["weekly_call_hours"] <= 91
    yaml.safe_dump(cfg)
