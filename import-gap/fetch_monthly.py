"""Monthly India trade by HS6 (world totals, imports + exports), free Comtrade tier.
Writes monthly_india_hs6.csv: one row per product x flow x month.
Resumable (.cache_monthly/); one request at a time; stops cleanly on quota.
  COMTRADE_KEY=... python fetch_monthly.py --start 202404
"""
import argparse, glob, os, sys, time
import pandas as pd, requests

API = "https://comtradeapi.un.org/data/v1/get/C/M/HS"
REF = "https://comtradeapi.un.org/files/v1/app/reference/HS.json"
KEY = os.environ.get("COMTRADE_KEY") or sys.exit("Set COMTRADE_KEY")
H = {"Ocp-Apim-Subscription-Key": KEY}
BASE = dict(reporterCode=699, partnerCode=0, partner2Code=0, customsCode="C00", motCode=0, flowCode="M,X")


def call(params):
    for k in range(6):
        try:
            r = requests.get(API, params={**BASE, **params}, headers=H, timeout=180)
            if r.status_code == 200:
                time.sleep(1.1)
                return r.json().get("data", [])
            if r.status_code == 403 and "quota" in r.text.lower():
                sys.exit("Quota used up: " + r.text[:100])
        except requests.RequestException:
            pass
        time.sleep(4 * (k + 1))
    sys.exit("request kept failing; re-run to resume")  # never cache a failure


def latest_month(start):
    y, m = 2026, 12
    while (y, m) >= (int(start[:4]), int(start[4:])):
        p = f"{y}{m:02d}"
        if call({"period": p, "cmdCode": "392690", "flowCode": "M"}):
            return p
        m -= 1
        if m == 0: y, m = y - 1, 12
    sys.exit("no months found")


def months(a, b):
    out, y, m = [], int(a[:4]), int(a[4:])
    while f"{y}{m:02d}" <= b:
        out.append(f"{y}{m:02d}"); m += 1
        if m == 13: y, m = y + 1, 1
    return out


a = argparse.ArgumentParser(); a.add_argument("--start", default="202404"); a.add_argument("--out", default="monthly_india_hs6.csv")
a = a.parse_args()
last = latest_month(a.start)
print("latest month with India data:", last, flush=True)
ms = months(a.start, last)
ref = requests.get(REF, timeout=60).json()["results"]
codes = [str(x["id"]) for x in ref if len(str(x["id"])) == 6 and str(x["id"]).isdigit()]
os.makedirs(".cache_monthly", exist_ok=True)
jobs = [(ms[i:i+12], codes[j:j+100]) for i in range(0, len(ms), 12) for j in range(0, len(codes), 100)]
for n, (per, cs) in enumerate(jobs):
    f = f".cache_monthly/{per[0]}_{cs[0]}.pkl"
    if os.path.exists(f): continue
    rows = call({"period": ",".join(per), "cmdCode": ",".join(cs)})
    d = pd.DataFrame(rows)
    if len(d):
        d = d[["period", "flowCode", "cmdCode", "primaryValue", "netWgt"]]
    d.to_pickle(f)
    if n % 10 == 0: print(f"{n}/{len(jobs)}", flush=True)
parts = [pd.read_pickle(f) for f in glob.glob(".cache_monthly/*.pkl")]
df = pd.concat([p for p in parts if len(p)], ignore_index=True)
df.columns = ["month", "flow", "hs6", "value_usd", "net_weight_kg"]
df["flow"] = df["flow"].map({"M": "import", "X": "export"})
df.sort_values(["hs6", "flow", "month"]).to_csv(a.out, index=False)
print("wrote", len(df), "rows to", a.out, "| months", ms[0], "-", last)
