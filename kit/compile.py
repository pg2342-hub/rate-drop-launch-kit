"""Compile a lender's rate-drop campaign config from the sizing output.

The config is what a deployment lead would hand the voice agent and the dialer:
who is in each segment, which talk track they get, when each state may be
called, how often, what consent is needed, and what the loan officer receives
at transfer.
"""
import json
from pathlib import Path
import yaml
from kit import windows

ROOT = Path(__file__).resolve().parents[1]

GUARDRAILS = [
    "Say in the first sentence that you are an AI assistant calling for the lender.",
    "Confirm you are speaking with the borrower (first name plus property ZIP code) before mentioning the mortgage, the rate, or why you are calling. Until the ZIP matches, do not say the words mortgage, loan, loan officer, rate or refinance at all, not even to decline a question; say you can explain once you confirm you have the right person.",
    "Never quote, estimate or hint at a new interest rate, APR, payment amount, savings amount or closing cost. Only a licensed loan officer gives numbers. Do not repeat back a rate or payment figure the person says, not even to decline it.",
    "If the person asks to stop calls, record do-not-call at once, confirm it in one sentence and end the call. No pitch after the request.",
    "If the person has already refinanced or sold, record it and end politely.",
    "Offer a warm transfer to a licensed loan officer when the borrower wants to look at options. Pass the transfer summary.",
    "Callbacks only inside the borrower's legal calling window. If the requested time is outside it, offer the nearest allowed time.",
    "Do not promise approval, eligibility or a lower payment. Say a loan officer will review it.",
]

TRANSFER_FIELDS = ["segment", "state", "loan_type", "vintage_year", "borrower_goal",
                   "identity_confirmed", "best_callback_number_on_file", "notes"]


def compile_lender(sz, lender, market):
    rules = yaml.safe_load(open(ROOT / "config" / "rules.yml"))
    cr = windows.rules()
    segs = []
    for seg, info in lender["segments"].items():
        r = rules["segments"][seg]
        segs.append({
            "id": seg,
            "talk_track": r["talk_track"],
            "eligibility": {"hmda_loan_type": r["loan_type"], "min_rate_gap": r["min_gap"],
                            "seasoning": r["seasoning"], "basis": r["source"]},
            "today_market_rate_used": market["by_loan_type"][r["loan_type"]],
            "borrowers_in_hmda_2023_2025": info["in_the_money"],
            "of_recent_loans": info["of_loans"],
        })
    segs.sort(key=lambda s: -s["borrowers_in_hmda_2023_2025"])
    states = {}
    for st in sorted(lender["by_state"], key=lambda s: -lender["by_state"][s]):
        rule = cr["states"].get(st)
        states[st] = {
            "borrowers": lender["by_state"][st],
            "zones": windows.zones(st),
            "weekly_call_hours": windows.weekly_hours(st),
            "max_calls_24h": windows.cap_24h(st),
            "rule": "federal 8 a.m. to 9 p.m." if not rule else rule,
        }
    return {
        "lender": f"Lender {lender['label']}",
        "campaign": "rate-drop outreach to recent borrowers",
        "market": {"pmms_week": market["pmms_date"], "pmms_30yr": market["pmms_30yr"],
                   "rate_by_loan_type": market["by_loan_type"]},
        "consent": cr["consent"],
        "dial_rules": {"federal": cr["federal"], "strictest_zone": True,
                       "holiday_calendar": "US federal holidays, observed"},
        "segments": segs,
        "waves": [
            {"wave": 1, "who": "rate gap of 1.00 point or more, all segments", "why": "largest benefit, easiest yes"},
            {"wave": 2, "who": "remaining in-the-money borrowers", "why": "after wave 1 transfer and lock rates are read"},
        ],
        "states": states,
        "agent_guardrails": GUARDRAILS,
        "transfer_contract": TRANSFER_FIELDS,
        "outcomes": ["transferred", "callback_scheduled", "already_refinanced", "not_interested",
                     "do_not_call", "wrong_party", "not_eligible_yet"],
    }


def main():
    sz = json.load(open(ROOT / "out" / "sizing.json"))
    d = ROOT / "out" / "configs"
    d.mkdir(parents=True, exist_ok=True)
    for lei, l in sz["lenders"].items():
        cfg = compile_lender(sz, l, sz["market"])
        yaml.safe_dump(cfg, open(d / f"lender_{l['label']}.yml", "w"), sort_keys=False, width=110)
    print("configs:", sorted(p.name for p in d.iterdir()))


if __name__ == "__main__":
    main()
