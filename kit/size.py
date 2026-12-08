"""Size each lender's rate-drop campaign from HMDA note rates."""
import json
from collections import defaultdict
from pathlib import Path
import yaml
from kit import market, windows

ROOT = Path(__file__).resolve().parents[1]
TYPE_TO_SEG = {"3": "va_irrrl", "2": "fha_streamline", "1": "conventional_rate_term"}


def load():
    lenders = json.load(open(ROOT / "data" / "lenders_resolved.json"))
    rules = yaml.safe_load(open(ROOT / "config" / "rules.yml"))
    return lenders, rules


def size_all():
    lenders, rules = load()
    latest = lenders["latest_year"]
    mkt = market.market_rates(latest)
    vint = set(rules["vintages"])
    labels = {l["lei"]: chr(ord("A") + i) for i, l in enumerate(lenders["top"])}
    out = {}
    for l in lenders["top"]:
        lei = l["lei"]
        tot = defaultdict(int)          # (year, loan_type) -> loans
        hit = defaultdict(int)          # (seg, year, state) -> loans in the money
        sens = defaultdict(int)         # (seg, gap) -> loans
        drop = defaultdict(int)         # (seg, market drop) -> loans in the money if rates fell that much
        by_state_all = defaultdict(int)
        amount = defaultdict(float)
        for r in market.loans_by_bucket(leis={lei}):
            y = int(r["year"])
            if y not in vint:
                continue
            lt = r["loan_type"]
            n = int(r["loans"])
            tot[(y, lt)] += n
            seg = TYPE_TO_SEG.get(lt)
            if not seg:
                continue
            gap = float(r["rate"]) - mkt["by_loan_type"][lt]
            for g in rules["sensitivity_gaps"]:
                if gap >= g - 1e-9:
                    sens[(seg, g)] += n
            for d in rules["rate_drops"]:
                if gap + d >= rules["segments"][seg]["min_gap"] - 1e-9:
                    drop[(seg, d)] += n
            if gap >= rules["segments"][seg]["min_gap"] - 1e-9:
                hit[(seg, y, r["state"])] += n
                by_state_all[r["state"]] += n
                amount[seg] += float(r["amount_k"])
        recent = sum(tot.values())
        segs = {}
        for seg in rules["segments"]:
            n = sum(v for (s, _, _), v in hit.items() if s == seg)
            base = sum(v for (y, lt), v in tot.items() if TYPE_TO_SEG.get(lt) == seg)
            by_year = {y: sum(v for (s, yy, _), v in hit.items() if s == seg and yy == y) for y in sorted(vint)}
            segs[seg] = {
                "in_the_money": n, "of_loans": base,
                "share": round(n / base, 4) if base else 0,
                "by_year": by_year,
                "avg_loan_k": round(amount[seg] / n, 1) if n else 0,
                "sensitivity": {str(g): sens[(seg, g)] for g in rules["sensitivity_gaps"]},
                "if_rates_fall": {str(d): drop[(seg, d)] for d in rules["rate_drops"]},
            }
        itm = sum(by_state_all.values())
        # call-rule exposure
        stricter = {s: v for s, v in by_state_all.items() if s in windows.rules()["states"]}
        capped = {s: v for s, v in by_state_all.items() if windows.cap_24h(s)}
        top_states = sorted(by_state_all.items(), key=lambda kv: -kv[1])[:12]
        # keyed by letter; names and LEIs stay in data/lenders_resolved.json
        out[labels[lei]] = {
            "label": labels[lei],
            "recent_loans": recent, "in_the_money": itm,
            "share": round(itm / recent, 4) if recent else 0,
            "segments": segs,
            "stricter_state_share": round(sum(stricter.values()) / itm, 4) if itm else 0,
            "capped_state_share": round(sum(capped.values()) / itm, 4) if itm else 0,
            "top_states": [{"state": s, "loans": v,
                            "weekly_hours": windows.weekly_hours(s),
                            "cap_24h": windows.cap_24h(s)} for s, v in top_states],
            "by_state": dict(by_state_all),
        }
    return {"market": mkt, "latest_year": latest, "vintages": sorted(vint), "lenders": out}


if __name__ == "__main__":
    res = size_all()
    (ROOT / "out").mkdir(exist_ok=True)
    json.dump(res, open(ROOT / "out" / "sizing.json", "w"), indent=1, default=str)
    print(json.dumps(res["market"], indent=1, default=str))
    for v in res["lenders"].values():
        print(v["label"], v["recent_loans"], v["in_the_money"], v["share"],
              {k: s["in_the_money"] for k, s in v["segments"].items()})
