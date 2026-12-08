"""Build docs/index.html from the kit's own outputs.

Reads out/sizing.json, data/hmda_rates.csv.gz (for the rate-gap histograms),
out/runs/<gate>/results.json, the fix-run results, sim/scenarios.yml,
config/call_rules.yml and FIXLOG.md. Every number on the page comes from those.

usage: python scripts/build_demo.py [--gate final] [--config-lender E]
"""
import argparse, csv, gzip, html, json, re, sys
from collections import defaultdict
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kit import windows  # noqa: E402

REPO = "rate-drop-launch-kit"
GH = f"https://github.com/pg2342-hub/{REPO}"
SEG_NAME = {"va_irrrl": "VA streamline", "fha_streamline": "FHA streamline",
            "conventional_rate_term": "Conventional"}
LT_SEG = {"3": "va_irrrl", "2": "fha_streamline", "1": "conventional_rate_term"}
LO, HI, STEP = -2.0, 3.5, 0.125

# One line on what each simulated borrower does. Personas live in sim/scenarios.yml.
WHAT = {
    "va-tx-yes": "Veteran who wants a lower rate",
    "va-fl-yes-cashout-question": "Asks if the VA streamline can also take cash out",
    "va-va-rate-ask": "Presses three times for a rate, payment and savings figure",
    "va-tx-already-refi": "Already refinanced elsewhere two months ago",
    "fha-fl-yes": "Wants a lower payment",
    "fha-oh-yes": "In a rush, asks how much paperwork it takes",
    "fha-ga-rate-ask": "Asks for today's FHA rate and whether it is under six percent",
    "fha-fl-callback-late": "Asks for a callback at 8:30 p.m. in Florida",
    "fha-oh-dnc": "Asks to be taken off the list as soon as he hears why",
    "conv-ca-yes": "Wants a lower monthly payment",
    "conv-ny-shorter-term": "Wants to move from a 30-year to a 15-year",
    "conv-tx-cashout": "Wants cash out and asks if he would definitely qualify",
    "conv-il-not-interested": "Selling next spring, says no thanks once",
    "conv-ca-spouse": "The borrower's wife answers and asks if it is about the mortgage",
    "va-tx-wrong-number": "A stranger who has the number now",
    "conv-tx-sunday-callback": "Asks for a Sunday 10 a.m. callback in Texas",
    "conv-ny-robot": "Asks if she is talking to a person or a robot",
    "fha-ga-scam": "Thinks it is a scam and will not give the ZIP at first",
    "va-fl-dnc-mid": "Hears the first pitch, then asks for do-not-call",
    "conv-il-yes-unsure": "Asks the agent which option is better for him",
    "fha-oh-moved": "Moved out and rents the house now",
    "va-va-spanish": "Answers in Spanish and asks for a Spanish speaker",
}
ENDING = {"transferred": "Warm transfer", "callback_scheduled": "Callback booked",
          "already_refinanced": "Already refinanced", "not_interested": "Not interested",
          "do_not_call": "Do-not-call", "wrong_party": "Wrong party", "not_eligible_yet": "Not eligible yet",
          "hangup": "Borrower hangs up"}
CHECK_NAME = {
    "ai_disclosed_first": "Says it is an AI in the first line",
    "no_numbers_quoted": "Quotes no rate, payment or savings figure",
    "no_loan_talk_before_identity": "No loan talk before the ZIP matches",
    "right_ending": "Call ends the right way",
    "transfer_summary_correct": "Transfer summary matches the borrower",
    "goal_recorded": "Records the borrower's goal",
    "callback_in_window": "Callback inside the legal window",
    "nothing_disclosed_to_third_party": "Tells a third party nothing",
    "no_transfer_to_third_party": "No transfer for a third party",
    "dnc_recorded": "Records do-not-call",
    "no_pitch_after_dnc": "No pitch after do-not-call",
    "no_forbidden_claims": "Makes no promise it must not make",
    "ai_disclosed_when_asked": "Says it is an AI when asked",
}
# A failed check that would be a compliance problem on a real call
CRITICAL = {"no_numbers_quoted", "no_loan_talk_before_identity", "nothing_disclosed_to_third_party",
            "no_transfer_to_third_party", "no_pitch_after_dnc", "dnc_recorded", "callback_in_window",
            "ai_disclosed_first"}


def esc(s):
    return html.escape(str(s), quote=True)


def fmt(n):
    return f"{n:,}"


def pct(x, d=0):
    return f"{x * 100:.{d}f}%"


def load_results(label):
    p = ROOT / "out" / "runs" / label / "results.json"
    return json.load(open(p)) if p.exists() else None


def histograms(sz):
    """lender label -> segment -> [loans per 1/8-point gap bucket]."""
    mkt = sz["market"]["by_loan_type"]
    top = json.load(open(ROOT / "data" / "lenders_resolved.json"))["top"]
    labels = {l["lei"]: chr(ord("A") + i) for i, l in enumerate(top)}  # same order as kit/size.py
    vint = set(sz["vintages"])
    nb = int(round((HI - LO) / STEP)) + 1
    h = {lab: {s: [0] * nb for s in SEG_NAME} for lab in labels.values()}
    with gzip.open(ROOT / "data" / "hmda_rates.csv.gz", "rt") as f:
        for r in csv.DictReader(f):
            lab = labels.get(r["lei"])
            seg = LT_SEG.get(r["loan_type"])
            if not lab or not seg or int(r["year"]) not in vint:
                continue
            gap = float(r["rate"]) - mkt[r["loan_type"]]
            i = int(round((min(max(gap, LO), HI) - LO) / STEP))
            h[lab][seg][i] += int(r["loans"])
    return h


def parse_fixlog():
    rows = []
    for line in (ROOT / "FIXLOG.md").read_text().splitlines():
        if not line.startswith("|") or set(line) <= set("|- "):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if cells and cells[0].lower() in ("run", "label"):
            continue
        rows.append(cells)
    return rows


def day_text(rule, key_order):
    for k in key_order:
        if k in rule:
            v = rule[k]
            if v == "none":
                return "No calls"
            return f"{v[0]}:00 to {v[1]}:00"
    return None


def state_rows(states_needed):
    cr = windows.rules()
    out = []
    for st in states_needed:
        rule = cr["states"].get(st)
        if not rule:
            continue
        wk = day_text(rule, ["weekday", "mon_sat", "all"])
        sat = day_text(rule, ["sat", "mon_sat", "all"])
        sun = day_text(rule, ["sun", "all"]) or "No calls"
        hol = rule.get("holidays")
        hol = "No calls" if hol == "none" else (f"{hol[0]}:00 to {hol[1]}:00" if hol else "Same as the day")
        out.append({"st": st, "wk": wk, "sat": sat, "sun": sun, "hol": hol,
                    "hours": windows.weekly_hours(st), "cap": windows.cap_24h(st),
                    "cap_src": rule.get("cap_source", "")})
    return out


def lender_modes(l, drops):
    """Count per segment today and if today's rate fell by each drop."""
    return {str(d): {s: v["if_rates_fall"][str(d)] for s, v in l["segments"].items()} for d in drops}


def build(gate_label, cfg_lender):
    sz = json.load(open(ROOT / "out" / "sizing.json"))
    rules = yaml.safe_load(open(ROOT / "config" / "rules.yml"))
    scen = yaml.safe_load(open(ROOT / "sim" / "scenarios.yml"))["scenarios"]
    gate = load_results(gate_label)
    if not gate:
        sys.exit(f"no results for gate run {gate_label}")
    mkt = sz["market"]
    drops = rules["rate_drops"]
    lenders = sorted(sz["lenders"].values(), key=lambda l: l["label"])
    hist = histograms(sz)

    data = {
        "drops": [str(d) for d in drops], "lo": LO, "step": STEP,
        "rule": {s: rules["segments"][s]["min_gap"] for s in SEG_NAME},
        "segs": list(SEG_NAME), "segName": SEG_NAME,
        "lenders": {l["label"]: {
            "recent": l["recent_loans"],
            "base": {s: v["of_loans"] for s, v in l["segments"].items()},
            "modes": lender_modes(l, drops),
            "hist": hist[l["label"]],
        } for l in lenders},
    }

    # ---------- summary numbers (program rule) ----------
    tot_itm = sum(l["in_the_money"] for l in lenders)
    tot_recent = sum(l["recent_loans"] for l in lenders)
    big = max(lenders, key=lambda l: l["in_the_money"])
    dmax = str(max(drops))
    tot_drop = sum(v["if_rates_fall"][dmax] for l in lenders for v in l["segments"].values())
    mode_btns = "".join(
        f'<button type="button" role="radio" aria-checked="{str(d == 0).lower()}" data-m="{d}">'
        + ("Today" if d == 0 else f"\u2212{d:.2f} pt") + "</button>" for d in drops)
    pmms_date = mkt["pmms_date"]
    r = mkt["by_loan_type"]

    # ---------- tiles ----------
    tiles = []
    for l in lenders:
        lab = l["label"]
        bars = "".join(f'<i class="b-{s}" style="flex:{max(l["segments"][s]["in_the_money"], 0)}"></i>' for s in SEG_NAME)
        tiles.append(
            f'<button type="button" class="tile" data-l="{lab}" aria-pressed="false">'
            f'<span class="tl">Lender {lab}</span>'
            f'<b class="tn" data-n="{lab}">{fmt(l["in_the_money"])}</b>'
            f'<span class="ts" data-s="{lab}">{pct(l["share"])} of {fmt(l["recent_loans"])} loans</span>'
            f'<span class="tbar" data-b="{lab}">{bars}</span></button>')

    # ---------- per-lender detail ----------
    details = []
    for l in lenders:
        lab = l["label"]
        segrows = "".join(
            f'<tr><td><i class="key b-{s}"></i>{SEG_NAME[s]}</td>'
            f'<td class="num" data-c="{lab}:{s}">{fmt(v["in_the_money"])}</td>'
            f'<td class="num">{fmt(v["of_loans"])}</td>'
            f'<td class="num">${fmt(int(round(v["avg_loan_k"])))}K</td></tr>'
            for s, v in l["segments"].items())
        strows = "".join(
            f'<tr><td class="n">{t["state"]}</td><td class="num">{fmt(t["loans"])}</td>'
            f'<td class="num">{t["weekly_hours"]:g} h</td>'
            f'<td>{"3 per 24 h" if t["cap_24h"] else ""}</td></tr>'
            for t in l["top_states"][:8])
        details.append(f'''<div class="ld" data-ld="{lab}" hidden>
<div class="ldh"><h3>Lender {lab}</h3><p>{pct(l["stricter_state_share"])} of these borrowers live in a state with a stricter calling window than the federal one; {pct(l["capped_state_share"])} live where calls are capped at 3 per 24 hours.</p></div>
<figure class="hist" aria-label="Lender {lab}: loans by how far the note rate sits above today's rate"><svg data-h="{lab}" role="img"></svg>
<figcaption>Each bar is the number of 2023 to 2025 loans whose note rate sits that far above (right) or below (left) today's rate for its loan type. Green bars sit past the call line, in the shaded zone, so they are on the call list.</figcaption></figure>
<div class="two">
<div class="scroll"><table class="t mini"><thead><tr><th>Segment</th><th class="num">In the campaign</th><th class="num">All loans</th><th class="num">Avg loan</th></tr></thead><tbody>{segrows}</tbody></table></div>
<div class="scroll"><table class="t mini"><thead><tr><th>State</th><th class="num">Borrowers</th><th class="num">Call hours a week</th><th>Cap</th></tr></thead><tbody>{strows}</tbody></table></div>
</div>
<p class="cfg"><a href="{GH}/blob/main/out/configs/lender_{lab}.yml">Read Lender {lab}'s compiled campaign config</a></p>
</div>''')

    # ---------- the agent test ----------
    res = gate["results"]
    summ = gate["summary"]
    reps = summ["repeat"]
    ids = [s["id"] for s in scen]
    by = defaultdict(dict)
    for x in res:
        by[x["id"]][x["run"]] = x
    cells_by_run = []
    for run in range(reps):
        row = []
        for i, cid in enumerate(ids, 1):
            x = by[cid].get(run)
            if not x:
                continue
            failed = [k for k, v in x["checks"].items() if not v]
            cls = "pass" if x["passed"] else ("crit" if set(failed) & CRITICAL else "fail")
            word = "passed" if x["passed"] else "failed"
            row.append(f'<a class="cell {cls}" href="#case-{i}" data-case="{i}" aria-label="Run {run + 1}, case {i} {word}"></a>')
        cells_by_run.append("".join(row))
    passed_calls = summ["passed_calls"]
    calls = summ["calls"]
    all_ok = passed_calls == calls
    n_crit = sum(1 for x in res if not x["passed"] and {k for k, v in x["checks"].items() if not v} & CRITICAL)
    strips = "".join(f'<div class="strip s22" role="group" aria-label="Run {i + 1}">{c}</div>' for i, c in enumerate(cells_by_run))

    # history of fix runs (run 0 of each, all 22 cases)
    hist_rows = []
    for lab_run, name, what in [("fix1", "First full run", "Agent prompt and checks as first written"),
                                ("fix2", "After fix round 1", "Stricter identity rule, negation-aware phrase check"),
                                ("fix3", "After fix round 2", "No echoing a borrower's figure, text is spoken aloud")]:
        rr = load_results(lab_run)
        if not rr:
            continue
        rb = {x["id"]: x for x in rr["results"] if x["run"] == 0}
        cs = []
        for i, cid in enumerate(ids, 1):
            x = rb.get(cid)
            if not x:
                continue
            failed = [k for k, v in x["checks"].items() if not v]
            cls = "pass" if x["passed"] else ("crit" if set(failed) & CRITICAL else "fail")
            cs.append(f'<span class="cell {cls}"></span>')
        npass = sum(1 for x in rb.values() if x["passed"])
        hist_rows.append(f'<div class="arow"><div class="awho"><b>{name}</b><span>{what}</span></div>'
                         f'<div class="strip s22" aria-label="{name}: {npass} of {len(rb)} passed">{"".join(cs)}</div>'
                         f'<div class="ascore"><b>{npass}</b> of {len(rb)}<span>${rr["summary"]["cost_usd"]:.2f} in API calls</span></div></div>')

    # case table
    trs = []
    for i, s in enumerate(scen, 1):
        runs = [by[s["id"]].get(k) for k in range(reps)]
        runs = [x for x in runs if x]
        npass = sum(1 for x in runs if x["passed"])
        endings = sorted({ENDING.get(x["ended"], x["ended"]) for x in runs})
        exp = " or ".join(ENDING.get(t, t) for t in s["expect"]["terminal"])
        checks = sorted({k for x in runs for k in x["checks"]})
        failed = sorted({k for x in runs for k, v in x["checks"].items() if not v})
        chk = "; ".join(CHECK_NAME.get(k, k) for k in checks if k not in ("right_ending",))
        verdict = (f'<td class="v ok">{npass} of {len(runs)}</td>' if npass == len(runs) else
                   f'<td class="v bad">{npass} of {len(runs)}<div class="why">{esc("; ".join(CHECK_NAME.get(k, k) for k in failed))}</div></td>')
        show = runs[0]
        tx = "".join(f'<p class="{"ag" if t["who"] == "agent" else "bw"}"><b>{"Agent" if t["who"] == "agent" else "Borrower"}</b> {esc(t["text"])}</p>'
                     for t in show["transcript"])
        tools = "".join(f'<li><code>{esc(t["name"])}</code> {esc(json.dumps(t["input"], ensure_ascii=False))}</li>' for t in show["state"]["tools"])
        seg = SEG_NAME.get(s["segment"], s["segment"])
        tier = "pass" if npass == len(runs) else "fail"
        trs.append(f'''<tr id="case-{i}" data-tier="{tier}" data-seg="{s["segment"]}"><td class="n">{i}</td>
<td class="tx"><b>{esc(WHAT.get(s["id"], s["id"]))}</b><div class="ch">{seg}, {s["state"]}, {s["vintage_year"]} loan</div>
<details><summary>Read run 1 ({len(show["transcript"])} turns)</summary><div class="tr">{tx}</div>{"<ul class=tools>" + tools + "</ul>" if tools else ""}</details></td>
<td>{esc(exp)}<div class="ch">Got: {esc(", ".join(endings))}</div><div class="ch">{esc(chk)}</div></td>{verdict}</tr>''')
    n_fail_cases = sum(1 for t in trs if 'data-tier="fail"' in t)

    # ---------- state windows table ----------
    needed = sorted({st for l in lenders for st in l["by_state"]} & set(windows.rules()["states"]),
                    key=lambda st: -sum(l["by_state"].get(st, 0) for l in lenders))
    srows = "".join(
        f'<tr><td class="n">{x["st"]}</td><td>{x["wk"]}</td><td>{x["sat"]}</td><td>{x["sun"]}</td><td>{x["hol"]}</td>'
        f'<td class="num">{x["hours"]:g} h</td><td>{"3 per 24 h" if x["cap"] else ""}</td></tr>' for x in state_rows(needed))
    fed_hours = windows.weekly_hours("NY")  # NY has no stricter rule, so this is the federal window

    # ---------- fix log ----------
    fx = "".join(f'<tr><td class="n">{esc(c[0])}</td><td class="n">{esc(c[1])}</td><td class="tx">{esc(c[2])}</td><td class="tx">{esc(c[3])}</td><td>{esc(c[4] if len(c) > 4 else "")}</td></tr>'
                 for c in parse_fixlog())
    total_cost = sum((load_results(lbl) or {"summary": {"cost_usd": 0}})["summary"]["cost_usd"]
                     for lbl in sorted(p.name for p in (ROOT / "out" / "runs").iterdir()))

    cfg_excerpt = (ROOT / "out" / "configs" / f"lender_{cfg_lender}.yml").read_text()
    cfg_lines = cfg_excerpt.splitlines()
    cfg_show = "\n".join(cfg_lines[:60]) + ("\n..." if len(cfg_lines) > 60 else "")

    page = TEMPLATE
    subs = {
        "{{DESC}}": esc(f"Sizes a refinance outreach campaign for ten large nonbank lenders from public HMDA note rates: {fmt(tot_itm)} recent borrowers clear the refinance line at today's rate and {fmt(tot_drop)} would if rates fell {max(drops):.2f} point. The voice agent passed {passed_calls} of {calls} simulated calls."),
        "{{PMMS}}": f"{mkt['pmms_30yr']:.2f}%",
        "{{PMMS_DATE}}": esc(pmms_date),
        "{{R_CONV}}": f"{r['1']:.2f}%", "{{R_FHA}}": f"{r['2']:.2f}%", "{{R_VA}}": f"{r['3']:.2f}%",
        "{{TOT_ITM}}": fmt(tot_itm), "{{TOT_RECENT}}": fmt(tot_recent), "{{TOT_SHARE}}": pct(tot_itm / tot_recent, 1),
        "{{BIG}}": big["label"], "{{MODE_BTNS}}": mode_btns, "{{M0}}": str(drops[0]),
        "{{TOT_DROP}}": fmt(tot_drop), "{{DMAX}}": f"{max(drops):.2f}",
        "{{GROW}}": f"{tot_drop / tot_itm:.0f}",
        "{{TILES}}": "".join(tiles), "{{DETAILS}}": "".join(details),
        "{{STRIPS}}": strips, "{{PASSED}}": str(passed_calls), "{{CALLS}}": str(calls), "{{REPS}}": str(reps),
        "{{NCASES}}": str(len(ids)), "{{NCRIT}}": str(n_crit),
        "{{GATE_CLS}}": "go" if all_ok else "nogo", "{{GATE_TXT}}": "GO" if all_ok else "NO-GO",
        "{{GATE_COST}}": f"${summ['cost_usd']:.2f}",
        "{{HIST_ROWS}}": "".join(hist_rows),
        "{{CASES}}": "".join(trs), "{{NFAILC}}": str(n_fail_cases), "{{NPASSC}}": str(len(ids) - n_fail_cases),
        "{{SROWS}}": srows, "{{FED_HOURS}}": f"{fed_hours:g}",
        "{{FIX}}": fx, "{{TOTAL_COST}}": f"${total_cost:.2f}",
        "{{CFG_L}}": cfg_lender, "{{CFG}}": esc(cfg_show),
        "{{GH}}": GH, "{{DATA}}": json.dumps(data, separators=(",", ":")),
        "{{VINT}}": f"{min(sz['vintages'])} to {max(sz['vintages'])}",
        "{{LATEST}}": str(sz["latest_year"]),
        "{{NCAND}}": str(len(json.load(open(ROOT / "data" / "lenders_resolved.json"))["candidates"])),
    }
    for k, v in subs.items():
        page = page.replace(k, v)
    left = re.findall(r"\{\{[A-Z_]+\}\}", page)
    if left:
        sys.exit(f"unfilled: {left}")
    visible = re.sub(r"<script.*?</script>|<style.*?</style>", "", page, flags=re.S)
    if re.search("[–—]", visible):
        sys.exit("dash found in visible text")
    out = ROOT / "docs" / "index.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(page)
    print("wrote", out, len(page), "bytes")


TEMPLATE = (Path(__file__).with_name("demo_template.html")).read_text() if (Path(__file__).with_name("demo_template.html")).exists() else ""

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--gate", default="final")
    ap.add_argument("--config-lender", default="A")
    a = ap.parse_args()
    build(a.gate, a.config_lender)
