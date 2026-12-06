"""Rank products by "import gap" potential using UN Comtrade data for India.

Setup:
  pip install requests pandas
  export COMTRADE_KEY=your_free_key      # https://comtradedeveloper.un.org (free tier)
Run:
  python find_gaps.py --year 2024 --out candidates.csv

What it does: pulls India's imports and exports at HS6 level for `year` and
`year-1`, then scores each product on size, growth, supplier concentration,
price spread between source countries, and export-vs-import price mismatch.
Output is a ranked CSV for you to shortlist by hand.
"""
import argparse, os, sys, time
import pandas as pd
import requests

API = "https://comtradeapi.un.org/data/v1/get/C/A/HS"
REF = "https://comtradeapi.un.org/files/v1/app/reference/HS.json"
INDIA = 699
KEY = os.environ.get("COMTRADE_KEY")
if not KEY:
    sys.exit("Set COMTRADE_KEY first (free key from comtradedeveloper.un.org)")
H = {"Ocp-Apim-Subscription-Key": KEY}


PARTNERS = "https://comtradeapi.un.org/files/v1/app/reference/partnerAreas.json"
DESC = {}


def hs6_codes():
    r = requests.get(REF, timeout=60).json()["results"]
    for x in r:
        DESC[str(x["id"])] = x["text"].split(" - ", 1)[-1]
    return [x["id"] for x in r if len(str(x["id"])) == 6 and str(x["id"]).isdigit()]


def fetch(codes, years):
    params = {"reporterCode": INDIA, "period": ",".join(map(str, years)),
              "flowCode": "M,X", "cmdCode": ",".join(codes),
              "partner2Code": 0, "customsCode": "C00", "motCode": 0}
    for attempt in range(4):
        r = requests.get(API, params=params, headers=H, timeout=120)
        if r.status_code == 200:
            return r.json().get("data", [])
        time.sleep(5 * (attempt + 1))  # rate limit / transient errors
    print("giving up on batch", codes[0], r.status_code, file=sys.stderr)
    return []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, default=2024)
    ap.add_argument("--out", default="candidates.csv")
    ap.add_argument("--min-import-usd", type=float, default=10e6)
    a = ap.parse_args()

    codes = hs6_codes()
    rows = []
    names = {x["PartnerCode"]: x["PartnerDesc"] for x in
             requests.get(PARTNERS, timeout=60).json()["results"]}
    step = 25  # ~115 rows per code per flow-year, keep batches under the row cap
    for i in range(0, len(codes), step):
        rows += fetch(codes[i:i + step], [a.year, a.year - 1])
        print(f"{min(i + step, len(codes))}/{len(codes)} codes, {len(rows)} rows", flush=True)
    df = pd.DataFrame(rows)
    df["partnerDesc"] = df["partnerCode"].map(names).fillna(df["partnerCode"].astype(str))
    df["cmdDesc"] = df["cmdCode"].astype(str).map(DESC)
    df = df[["period", "flowCode", "partnerCode", "partnerDesc", "cmdCode",
             "cmdDesc", "primaryValue", "netWgt"]].copy()
    df["period"] = df["period"].astype(int)

    out = []
    for cmd, g in df.groupby("cmdCode"):
        imp = g[g.flowCode == "M"]
        exp = g[g.flowCode == "X"]
        cur = imp[(imp.period == a.year) & (imp.partnerCode == 0)]
        prev = imp[(imp.period == a.year - 1) & (imp.partnerCode == 0)]
        if cur.empty or cur.primaryValue.sum() < a.min_import_usd:
            continue
        total = cur.primaryValue.sum()
        prev_total = prev.primaryValue.sum()
        growth = total / prev_total - 1 if prev_total else None

        partners = imp[(imp.period == a.year) & (imp.partnerCode != 0)].copy()
        partners["share"] = partners.primaryValue / total
        top = partners.sort_values("primaryValue", ascending=False).head(1)
        top_name = top.partnerDesc.iloc[0] if len(top) else ""
        top_share = top.share.iloc[0] if len(top) else 0

        # unit price per partner, only partners with >=5% share and weight data
        p = partners[(partners.share >= 0.05) & (partners.netWgt > 0)].copy()
        p["usd_kg"] = p.primaryValue / p.netWgt
        spread = p.usd_kg.max() / p.usd_kg.min() if len(p) >= 2 else None
        hi_src = p.sort_values("usd_kg").partnerDesc.iloc[-1] if len(p) >= 2 else ""
        lo_src = p.sort_values("usd_kg").partnerDesc.iloc[0] if len(p) >= 2 else ""

        imp_kg = (cur.primaryValue.sum() / cur.netWgt.sum()) if cur.netWgt.sum() > 0 else None
        e = exp[(exp.period == a.year) & (exp.partnerCode == 0)]
        exp_val = e.primaryValue.sum()
        exp_kg = (e.primaryValue.sum() / e.netWgt.sum()) if e.netWgt.sum() > 0 else None

        # score: log-ish blend, each part capped so nothing dominates
        score = 0
        score += min(total / 100e6, 3)                       # size (up to $300M)
        score += min(max(growth or 0, 0) * 5, 3)             # growth (up to +60%)
        score += top_share * 2                               # concentration
        score += min(((spread or 1) - 1) / 10, 3)            # price spread
        if exp_val < total * 0.2:                            # barely exported
            score += 1
        out.append(dict(hs6=cmd, product=g.cmdDesc.iloc[0],
                        import_usd_m=round(total / 1e6, 1),
                        growth_pct=None if growth is None else round(growth * 100, 1),
                        top_supplier=top_name, top_share_pct=round(top_share * 100, 1),
                        price_spread_x=None if spread is None else round(spread, 1),
                        priciest_source=hi_src, cheapest_source=lo_src,
                        import_usd_per_kg=None if imp_kg is None else round(imp_kg, 2),
                        export_usd_per_kg=None if exp_kg is None else round(exp_kg, 2),
                        export_usd_m=round(exp_val / 1e6, 1), score=round(score, 2)))

    res = pd.DataFrame(out).sort_values("score", ascending=False)
    res.to_csv(a.out, index=False)
    print(f"wrote {len(res)} rows to {a.out}")
    print(res.head(25).to_string(index=False))


if __name__ == "__main__":
    main()
