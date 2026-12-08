"""Pull public data for the kit. Runs in GitHub Actions.

1. HMDA snapshot national loan-level files (files.ffiec.cfpb.gov, the bulk
   download behind ffiec.cfpb.gov/data-publication) for each year.
   The transmittal sheet gives each filer's LEI and name.
2. Freddie Mac PMMS weekly rates -> data/pmms_freddie.csv.

Only aggregated note-rate histograms are committed (data/hmda_rates.csv.gz).
Loan rows are streamed from the zip and dropped.
"""
import csv, io, json, os, re, subprocess, sys, time, urllib.request, zipfile, gzip
from collections import defaultdict, Counter
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[1]
FILES = "https://files.ffiec.cfpb.gov/static-data/snapshot"
UA = {"User-Agent": "rate-drop-launch-kit (public research build)"}
TMP = Path(os.environ.get("RUNNER_TEMP", "/tmp"))
csv.field_size_limit(10**7)


def get(url, tries=4, timeout=600):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            return urllib.request.urlopen(req, timeout=timeout)
        except Exception as e:
            print(f"retry {i+1} {url[:120]}: {e}", flush=True)
            time.sleep(10 * (i + 1))
    raise SystemExit(f"failed: {url}")


def download(url, dest):
    """Plain curl download (the HMDA file server refuses Python's urllib client)."""
    if dest.exists():
        return dest
    t0 = time.time()
    subprocess.run(["curl", "-sS", "--fail", "--retry", "4", "--retry-delay", "10", "-o", str(dest), url], check=True)
    print(f"downloaded {url} {dest.stat().st_size/1e6:.0f} MB in {time.time()-t0:.0f}s", flush=True)
    return dest


def rows_from_zip(path):
    z = zipfile.ZipFile(path)
    name = [n for n in z.namelist() if n.lower().endswith((".csv", ".txt"))][0]
    with z.open(name) as fh:
        yield from csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8", newline=""))


def norm(s):
    return re.sub(r"[^A-Z0-9 ]", "", (s or "").upper()).strip()


def resolve(cfg, year):
    ts = download(f"{FILES}/{year}/{year}_public_ts_csv.zip", TMP / f"ts_{year}.zip")
    inst = [{"lei": r["lei"], "name": r["respondent_name"], "agency": r.get("agency_code")} for r in rows_from_zip(ts)]
    out = []
    for c in cfg["candidates"]:
        m = norm(c["match"])
        hits = [i for i in inst if norm(i["name"]).startswith(m)] or [i for i in inst if m in norm(i["name"])]
        if not hits:
            print(f"no LEI for {c['match']}", flush=True)
            continue
        h = sorted(hits, key=lambda i: len(i["name"]))[0]
        out.append({"match": c["match"], **h})
        print(f"{c['match']} -> {h['lei']} {h['name']}", flush=True)
    return out


def bucket(rate):
    return round(round(rate * 8) / 8, 3)


def keep(row):
    if row.get("action_taken") != "1" or row.get("lien_status") != "1":
        return None
    if row.get("open-end_line_of_credit") == "1" or row.get("reverse_mortgage") == "1":
        return None
    if row.get("business_or_commercial_purpose") == "1" or row.get("occupancy_type") != "1":
        return None
    if row.get("total_units") not in ("1", "2", "3", "4"):
        return None
    try:
        r = float(row["interest_rate"])
    except (ValueError, KeyError):
        return None
    return r if 1.0 <= r <= 15.0 else None


def scan_year(year, leis, agg, counts):
    path = download(f"{FILES}/{year}/{year}_public_lar_csv.zip", TMP / f"lar_{year}.zip")
    t0 = time.time()
    seen = Counter()
    n = 0
    for row in rows_from_zip(path):
        n += 1
        lei = row.get("lei")
        if lei not in leis:
            continue
        if row.get("action_taken") == "1":
            seen[lei] += 1
        r = keep(row)
        if r is None:
            continue
        try:
            amt = float(row.get("loan_amount") or 0)
        except ValueError:
            amt = 0.0
        a = agg[(year, lei, row.get("state_code") or "NA", row["loan_type"], row["loan_purpose"], bucket(r))]
        a[0] += 1
        a[1] += amt
        counts[(lei, year)] += 1
    print(f"{year}: scanned {n} rows in {time.time()-t0:.0f}s", flush=True)
    path.unlink()
    return seen


def pmms():
    urls = ["https://www.freddiemac.com/pmms/docs/PMMS_history.csv"]
    for u in urls:
        try:
            dest = TMP / "pmms.csv"
            download(u, dest)
            raw = dest.read_text("utf-8", "replace")
            (ROOT / "data" / ("pmms_freddie.csv" if "freddiemac" in u else "pmms_fred.csv")).write_text(raw)
            print(f"PMMS from {u}: {len(raw.splitlines())} lines", flush=True)
        except (SystemExit, subprocess.CalledProcessError) as e:
            print(e, flush=True)


def main():
    cfg = yaml.safe_load(open(ROOT / "config" / "lenders.yml"))
    years = sorted(cfg["years"])
    latest = max(years)
    (ROOT / "data").mkdir(exist_ok=True)
    pmms()
    cands = resolve(cfg, latest)
    leis = {c["lei"] for c in cands}
    agg = defaultdict(lambda: [0, 0.0])
    counts = Counter()
    seen = scan_year(latest, leis, agg, counts)
    for c in cands:
        c["originations_latest"] = seen.get(c["lei"], 0)
    cands.sort(key=lambda c: -c["originations_latest"])
    top = cands[: cfg["keep"]]
    top_leis = {c["lei"] for c in top}
    for k in [k for k in agg if k[1] not in top_leis]:
        del agg[k]
    for y in years:
        if y != latest:
            scan_year(y, top_leis, agg, counts)
    json.dump({"latest_year": latest, "source": FILES, "candidates": cands, "top": top},
              open(ROOT / "data" / "lenders_resolved.json", "w"), indent=1)
    with gzip.open(ROOT / "data" / "hmda_rates.csv.gz", "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(["year", "lei", "state", "loan_type", "loan_purpose", "rate", "loans", "amount_k"])
        for k in sorted(agg):
            v = agg[k]
            w.writerow([*k, v[0], round(v[1] / 1000, 1)])
    json.dump({f"{k[1]}|{k[0]}": v for k, v in counts.items() if k[0] in top_leis},
              open(ROOT / "data" / "hmda_row_counts.json", "w"), indent=1)
    if not (ROOT / "data" / "hmda_rates.csv.gz").exists():
        sys.exit(1)
    print("done", flush=True)


if __name__ == "__main__":
    main()
