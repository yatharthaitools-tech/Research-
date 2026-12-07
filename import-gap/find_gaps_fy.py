"""India import-gap finder on Indian fiscal years (FY26 = Apr 2025 - Mar 2026),
using UN Comtrade MONTHLY data at HS6, for ALL products (no size cutoff).

  pip install requests pandas
  COMTRADE_KEY=your_key python find_gaps_fy.py --fy 2026 --out candidates_fy26.csv

Compares FY<fy> with FY<fy-1>. Values are USD; the INR column uses --usd-inr
(an approximate average rate you can change).
"""
import argparse, os, sys, time
from concurrent.futures import ThreadPoolExecutor
import pandas as pd
import requests

API = "https://comtradeapi.un.org/data/v1/get/C/M/HS"
BASE = "https://comtradeapi.un.org/files/v1/app/reference/"
KEY = os.environ.get("COMTRADE_KEY")
if not KEY:
    sys.exit("Set COMTRADE_KEY first (free key from comtradedeveloper.un.org)")
H = {"Ocp-Apim-Subscription-Key": KEY}
COMMON = {"reporterCode": 699, "partner2Code": 0, "customsCode": "C00", "motCode": 0}


def months(fy):  # Apr (fy-1) .. Mar fy
    return [f"{fy-1}{m:02d}" for m in range(4, 13)] + [f"{fy}{m:02d}" for m in range(1, 4)]


def get(params):
    for attempt in range(6):
        try:
            r = requests.get(API, params={**COMMON, **params}, headers=H, timeout=180)
            if r.status_code == 200:
                time.sleep(1.1)
                return r.json().get("data", [])
            if r.status_code == 403 and "quota" in r.text.lower():
                sys.exit("Comtrade daily call quota used up: " + r.text[:120] + " Re-run after it refills.")
        except requests.RequestException:
            pass
        time.sleep(4 * (attempt + 1))
    print("giving up on", params["cmdCode"][:20], file=sys.stderr)
    return []


def slim(rows, fy_tag):
    if not rows:
        return pd.DataFrame()
    d = pd.DataFrame(rows)[["flowCode", "partnerCode", "cmdCode", "primaryValue", "netWgt"]]
    d["fy"] = fy_tag
    d["cmdCode"] = d["cmdCode"].astype(str)
    return d.groupby(["cmdCode", "flowCode", "partnerCode", "fy"], as_index=False)[
        ["primaryValue", "netWgt"]].sum()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fy", type=int, default=2026)
    ap.add_argument("--out", default="candidates_fy26.csv")
    ap.add_argument("--usd-inr", type=float, default=88.0)
    a = ap.parse_args()
    cur, prev = months(a.fy), months(a.fy - 1)

    ref = requests.get(BASE + "HS.json", timeout=60).json()["results"]
    desc = {str(x["id"]): x["text"].split(" - ", 1)[-1] for x in ref}
    codes = [k for k in desc if len(k) == 6 and k.isdigit()]
    names = {x["PartnerCode"]: x["PartnerDesc"] for x in
             requests.get(BASE + "partnerAreas.json", timeout=60).json()["results"]}

    jobs = []  # (params, tag)
    for i in range(0, len(codes), 25):  # imports with all partners, current FY
        jobs.append(({"flowCode": "M", "period": ",".join(cur),
                      "cmdCode": ",".join(codes[i:i+25])}, "cur"))
    for i in range(0, len(codes), 100):  # world totals: both flows, both FYs
        c = ",".join(codes[i:i+100])
        jobs.append(({"flowCode": "M,X", "period": ",".join(prev), "partnerCode": 0, "cmdCode": c}, "prev"))
        jobs.append(({"flowCode": "X", "period": ",".join(cur), "partnerCode": 0, "cmdCode": c}, "cur"))

    parts, done = [], 0
    os.makedirs(".cache_fy", exist_ok=True)  # finished requests are kept so a re-run resumes

    def run(ij):
        i, j = ij
        f = f".cache_fy/{a.fy}_{i}.pkl"
        if os.path.exists(f):
            return pd.read_pickle(f)
        d = slim(get(j[0]), j[1])
        d.to_pickle(f)
        return d
    with ThreadPoolExecutor(1) as ex:
        for df in ex.map(run, list(enumerate(jobs))):
            parts.append(df)
            done += 1
            if done % 10 == 0:
                print(f"{done}/{len(jobs)} requests", flush=True)
    df = pd.concat([p for p in parts if len(p)], ignore_index=True)

    out = []
    for cmd, g in df.groupby("cmdCode"):
        imp, exp = g[g.flowCode == "M"], g[g.flowCode == "X"]
        c = imp[(imp.fy == "cur") & (imp.partnerCode == 0)]
        if c.empty:
            continue
        total = c.primaryValue.sum()
        p_tot = imp[(imp.fy == "prev") & (imp.partnerCode == 0)].primaryValue.sum()
        growth = (total / p_tot - 1) * 100 if p_tot > 0 else None

        pt = imp[(imp.fy == "cur") & (imp.partnerCode != 0)].copy()
        pt["share"] = pt.primaryValue / total if total else 0
        top = pt.sort_values("primaryValue", ascending=False).head(1)
        top_name = names.get(int(top.partnerCode.iloc[0]), "") if len(top) else ""
        top_share = float(top.share.iloc[0]) if len(top) else 0
        pr = pt[(pt.share >= 0.05) & (pt.netWgt > 0)].copy()
        pr["usd_kg"] = pr.primaryValue / pr.netWgt
        pr = pr.sort_values("usd_kg")
        spread = pr.usd_kg.iloc[-1] / pr.usd_kg.iloc[0] if len(pr) >= 2 else None
        hi = names.get(int(pr.partnerCode.iloc[-1]), "") if len(pr) >= 2 else ""
        lo = names.get(int(pr.partnerCode.iloc[0]), "") if len(pr) >= 2 else ""

        w = c.netWgt.sum()
        imp_kg = total / w if w > 0 else None
        e = exp[(exp.fy == "cur") & (exp.partnerCode == 0)]
        exp_val, ew = e.primaryValue.sum(), e.netWgt.sum()
        exp_kg = exp_val / ew if ew > 0 else None
        e_prev = exp[(exp.fy == "prev") & (exp.partnerCode == 0)].primaryValue.sum()

        score = (min(total / 100e6, 3) + min(max((growth or 0), 0) / 20, 3)
                 + top_share * 2 + min(((spread or 1) - 1) / 10, 3)
                 + (1 if exp_val < total * 0.2 else 0))
        out.append(dict(
            hs6=cmd, product=desc.get(cmd, ""),
            import_usd_m=round(total / 1e6, 2), import_inr_cr=round(total * a.usd_inr / 1e7, 1),
            prev_import_usd_m=round(p_tot / 1e6, 2),
            growth_pct=None if growth is None else round(growth, 1),
            top_supplier=top_name, top_share_pct=round(top_share * 100, 1),
            price_spread_x=None if spread is None else round(spread, 1),
            priciest_source=hi, cheapest_source=lo,
            import_usd_per_kg=None if imp_kg is None else round(imp_kg, 2),
            export_usd_per_kg=None if exp_kg is None else round(exp_kg, 2),
            export_usd_m=round(exp_val / 1e6, 2), prev_export_usd_m=round(e_prev / 1e6, 2),
            score=round(score, 2)))
    res = pd.DataFrame(out).sort_values("score", ascending=False)
    res.to_csv(a.out, index=False)
    print(f"wrote {len(res)} products to {a.out}")


if __name__ == "__main__":
    main()
