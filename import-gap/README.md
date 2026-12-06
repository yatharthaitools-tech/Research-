# Import-gap finder

`find_gaps.py` pulls India's imports/exports at HS6 level from UN Comtrade and ranks products by size, growth, supplier concentration, price spread between source countries, and export-vs-import price.

```bash
pip install requests pandas
COMTRADE_KEY=your_key python find_gaps.py --year 2024 --out candidates.csv
```

`candidates.csv` is the output of a run for 2024 (vs 2023): 2,341 products with imports above $10M.

Caveats
- Comtrade's latest India year can be incomplete, so growth outliers (for example peas at +24,000%) are data gaps, not real. Check TradeStat before using a growth figure.
- The score favours commodities. Filter out chapters such as 26, 27, 71 and 89 by hand, and sanity-check unit prices.
- Price spread uses USD/kg, so it is misleading for items sold by the piece.
- This only makes a shortlist. Retail prices, local makers and setup cost still need manual checks.
