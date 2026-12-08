"""Today's market rate per loan type.

Conventional: latest Freddie Mac PMMS 30-year fixed average.
FHA and VA: PMMS plus the median gap between FHA (or VA) and conventional
note rates on the same lenders' purchase loans in the latest HMDA year.
"""
import csv, gzip, statistics
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def latest_pmms():
    """(date, rate30) from whichever PMMS file was fetched."""
    f = ROOT / "data" / "pmms_freddie.csv"
    rows = []
    if f.exists():
        rd = csv.reader(f.read_text().splitlines())
        head = next(rd)
        hl = [h.strip().lower() for h in head]
        di = 0
        ri = next(i for i, h in enumerate(hl) if h.startswith("pmms30") or h == "pmms30")
        for r in rd:
            try:
                rows.append((r[di], float(r[ri])))
            except (ValueError, IndexError):
                continue
    if not rows:
        f = ROOT / "data" / "pmms_fred.csv"
        rd = csv.reader(f.read_text().splitlines())
        head = next(rd)
        for r in rd:
            try:
                rows.append((r[0], float(r[1])))
            except (ValueError, IndexError):
                continue
    return rows[-1], rows


def loans_by_bucket(year=None, purpose=None, loan_type=None, leis=None):
    with gzip.open(ROOT / "data" / "hmda_rates.csv.gz", "rt") as f:
        for r in csv.DictReader(f):
            if year and int(r["year"]) != year:
                continue
            if purpose and r["loan_purpose"] != purpose:
                continue
            if loan_type and r["loan_type"] != loan_type:
                continue
            if leis and r["lei"] not in leis:
                continue
            yield r


def weighted_median(pairs):
    pairs = sorted(pairs)
    total = sum(w for _, w in pairs)
    acc = 0
    for v, w in pairs:
        acc += w
        if acc >= total / 2:
            return v
    return None


def type_spreads(year):
    med = {}
    for lt in ("1", "2", "3"):
        pairs = [(float(r["rate"]), int(r["loans"])) for r in loans_by_bucket(year=year, purpose="1", loan_type=lt)]
        med[lt] = weighted_median(pairs)
    return {lt: round(med[lt] - med["1"], 3) for lt in med}, med


def market_rates(latest_year):
    (d, r30), _ = latest_pmms()
    spreads, med = type_spreads(latest_year)
    return {
        "pmms_date": d,
        "pmms_30yr": r30,
        "hmda_purchase_medians": med,
        "spreads_vs_conventional": spreads,
        "by_loan_type": {lt: round(r30 + spreads[lt], 3) for lt in spreads},
    }
