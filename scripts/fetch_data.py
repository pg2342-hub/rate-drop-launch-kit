"""Pull public data for the kit. Runs in GitHub Actions (needs open internet).

1. HMDA Data Browser filers list -> LEI for each candidate lender.
2. Data Browser CSV per lender and year (originated loans only) ->
   aggregated note-rate histograms in data/hmda_rates.csv.
3. Freddie Mac PMMS weekly rates -> data/pmms.csv.

Only aggregates are committed. Raw loan rows are streamed and dropped.
"""
import csv, io, json, re, sys, time, urllib.request, urllib.parse, gzip
from collections import defaultdict
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[1]
API = "https://ffiec.cfpb.gov/v2/data-browser-api/view"
UA = {"User-Agent": "rate-drop-launch-kit (public research build)"}


def get(url, tries=4, timeout=600):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            return urllib.request.urlopen(req, timeout=timeout)
        except Exception as e:  # network hiccups on large streams
            print(f"retry {i+1} {url[:120]}: {e}", flush=True)
            time.sleep(10 * (i + 1))
    raise SystemExit(f"failed: {url}")


def filers(year):
    data = json.load(get(f"{API}/filers?years={year}"))
    return data.get("institutions", data)


def norm(s):
    return re.sub(r"[^A-Z0-9 ]", "", s.upper())


def resolve(cfg, year):
    inst = filers(year)
    out = []
    for c in cfg["candidates"]:
        m = norm(c["match"])
        hits = [i for i in inst if norm(i["name"]).startswith(m)]
        if not hits:
            hits = [i for i in inst if m in norm(i["name"])]
        if not hits:
            print(f"no LEI for {c['match']}", flush=True)
            continue
        h = sorted(hits, key=lambda i: len(i["name"]))[0]
        out.append({"match": c["match"], "lei": h["lei"], "name": h["name"]})
        print(f"{c['match']} -> {h['lei']} {h['name']}", flush=True)
    return out


def bucket(rate):
    return round(round(rate * 8) / 8, 3)


KEEP_COLS = ["activity_year", "lei", "state_code", "loan_type", "loan_purpose",
             "lien_status", "interest_rate", "loan_amount", "occupancy_type",
             "open-end_line_of_credit", "reverse_mortgage",
             "business_or_commercial_purpose", "total_units"]


def stream_lender(lei, year, agg, counts):
    url = f"{API}/csv?leis={lei}&years={year}&actions_taken=1"
    resp = get(url)
    text = io.TextIOWrapper(resp, encoding="utf-8", newline="")
    rd = csv.DictReader(text)
    n = kept = 0
    for row in rd:
        n += 1
        if row.get("lien_status") != "1":
            continue
        if row.get("open-end_line_of_credit") == "1" or row.get("reverse_mortgage") == "1":
            continue
        if row.get("business_or_commercial_purpose") == "1":
            continue
        if row.get("occupancy_type") != "1":
            continue
        if row.get("total_units") not in ("1", "2", "3", "4"):
            continue
        try:
            r = float(row["interest_rate"])
        except (ValueError, KeyError):
            continue
        if not (1.0 <= r <= 15.0):
            continue
        try:
            amt = float(row.get("loan_amount") or 0)
        except ValueError:
            amt = 0.0
        key = (year, lei, row.get("state_code") or "NA", row["loan_type"],
               row["loan_purpose"], bucket(r))
        a = agg[key]
        a[0] += 1
        a[1] += amt
        kept += 1
    counts[(lei, year)] = {"rows": n, "kept": kept}
    print(f"{lei} {year}: {n} originated rows, {kept} kept", flush=True)


def pmms():
    urls = ["https://www.freddiemac.com/pmms/docs/PMMS_history.csv",
            "https://fred.stlouisfed.org/graph/fredgraph.csv?id=MORTGAGE30US,MORTGAGE15US"]
    for u in urls:
        try:
            raw = get(u, tries=2, timeout=120).read().decode("utf-8", "replace")
            (ROOT / "data" / ("pmms_freddie.csv" if "freddiemac" in u else "pmms_fred.csv")).write_text(raw)
            print(f"PMMS from {u}: {len(raw.splitlines())} lines", flush=True)
        except SystemExit as e:
            print(e, flush=True)


def main():
    cfg = yaml.safe_load(open(ROOT / "config" / "lenders.yml"))
    years = cfg["years"]
    latest = max(years)
    (ROOT / "data").mkdir(exist_ok=True)
    pmms()
    lenders = resolve(cfg, latest)
    # size each candidate by latest-year count using the aggregations endpoint
    sized = []
    for l in lenders:
        url = f"{API}/aggregations?leis={l['lei']}&years={latest}&actions_taken=1"
        d = json.load(get(url))
        cnt = sum(a.get("count", 0) for a in d.get("aggregations", []))
        l["originations_latest"] = cnt
        sized.append(l)
        print(f"{l['name']}: {cnt}", flush=True)
    sized.sort(key=lambda l: -l["originations_latest"])
    top = sized[: cfg["keep"]]
    json.dump({"latest_year": latest, "candidates": sized, "top": top},
              open(ROOT / "data" / "lenders_resolved.json", "w"), indent=1)
    agg = defaultdict(lambda: [0, 0.0])
    counts = {}
    for l in top:
        for y in years:
            stream_lender(l["lei"], y, agg, counts)
    with gzip.open(ROOT / "data" / "hmda_rates.csv.gz", "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(["year", "lei", "state", "loan_type", "loan_purpose", "rate", "loans", "amount_k"])
        for k in sorted(agg):
            v = agg[k]
            w.writerow([*k, v[0], round(v[1] / 1000, 1)])
    json.dump({f"{k[0]}|{k[1]}": v for k, v in counts.items()},
              open(ROOT / "data" / "hmda_row_counts.json", "w"), indent=1)
    print("done", flush=True)


if __name__ == "__main__":
    main()
