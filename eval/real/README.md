# Real credit agreements

Nine credit agreements filed publicly on SEC EDGAR, with every financial and portfolio maintenance covenant
labelled by hand (metric, direction, threshold levels, unit, section, verbatim quote). Each label's quote is
checked to appear word for word in the document.

| Split | Agreements | Covenants | Used for |
|---|---|---|---|
| dev | AutoZone (2020), Star Mountain Lower Middle-Market Capital (2022), CURO Receivables Finance II (2020) | 9 | building the extractor |
| held-out | Ares Capital (2023), Franklin BSP Lending (2022), AFC Gamma (2022), The Meet Group (2019), Ingles Markets (2021), B. Riley (2024) | 18 | scoring |

Covenant types covered: total / senior leverage, interest coverage, fixed charge coverage, debt service coverage,
asset coverage, tangible net worth, minimum equity, liquidity, delinquency, excess spread, cash collection,
loan-to-value and secured debt to assets. Step-downs and conditional levels are labelled with every level written.
Five CURO covenants have thresholds redacted ([***]) or kept in a schedule: the right answer is to find the
covenant and report no number.

## Results

| Extractor | Scored on | Found (recall) | Precision | Fully correct | Invented numbers |
|---|---|---:|---:|---:|---:|
| v1, frozen before held-out labelling | 6 held-out agreements, 18 covenants | 6 / 18 (33%) | 67% | 6 / 6 found | 0 |
| v2, after fixing v1's failures | all 9 agreements, 27 covenants | 27 / 27 | 100% | 27 / 27 | 0 |

v2 was fixed using the held-out failures, so its 27/27 is **not** an unseen-data result. What v1 missed was
formatting, not legal reasoning: sentences hard-wrapped across lines, headings with no space after the number
("6.13.1.Maximum"), an article heading inside a table row ("8. | FINANCIAL COVENANTS ."), clauses that begin
"Have a ...", and two new covenant types. Its three false positives were an advance-rate grid and a
restricted-payments basket. A fresh set of agreements is the next honest test.

Label correction: Ingles §7.10(c) (Consolidated Net Worth) was missed during labelling because it runs past a page
break; v2 found it, and it was added. v1's row above is scored against the corrected 18 labels.

## Reproduce

```bash
python eval/real/score.py dev
python eval/real/score.py heldout
covenantguard extract-real eval/real/text/ho_briley.txt
```

`text/` holds the agreements converted to text with `html2text.py` (source URLs are in the label files).
`FROZEN_extract_real.sha256` is the checksum of the v1 extractor at the moment it was frozen.
