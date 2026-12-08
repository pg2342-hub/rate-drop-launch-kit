"""Re-apply the current code checks to a saved run without new model calls.

usage: python scripts/rescore.py final
"""
import json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "sim"))
import run  # noqa: E402

label = sys.argv[1]
p = ROOT / "out" / "runs" / label / "results.json"
r = json.load(open(p))
changed = 0
for res in r["results"]:
    before = res["passed"]
    run.score(res["rec"], res)
    changed += before != res["passed"]
r["summary"]["passed_calls"] = sum(x["passed"] for x in r["results"])
ids = {x["id"] for x in r["results"]}
r["summary"]["cases_passing_all_runs"] = sum(all(x["passed"] for x in r["results"] if x["id"] == i) for i in ids)
r["summary"]["rescored"] = True
json.dump(r, open(p, "w"), indent=1)
print(label, r["summary"]["passed_calls"], "of", r["summary"]["calls"], "passed;", changed, "changed")
