# LTEC / CTEC — chart pattern recognition (`chartpat.py`)

Classical chart patterns found by explicit geometric rules over daily OHLC bars, on one security or across the
members of an index. Worker: `sidecar/src/personalbb_worker/chartpat.py`; UI: `apps/desktop/src/functions/ltec.ts`;
tests: `sidecar/tests/test_chartpat.py`. A pattern is a mechanical reading of past prices, **not a recommendation**.

## Data

The CHART bars (`app.h_prices` through TSCR's memo, `techscreen.load`): split-restated (US closes ÷ `split_adj`,
B3 COTAHIST restated by brapi's share events), **not dividend-adjusted** (an ex-date is a real move of the quoted
price and can look like a downside breakout). Bars without a positive close are dropped; a missing high/low falls
back to the open/close range. `period=` trims the window before anything is computed (default 2Y); `asof=` cuts the
bars at that date (nothing after it is read). Fixtures mode works on the fixture security (DEMO3).

## 1. Swing pivots (zigzag)

* A **high pivot** at bar *i* is confirmed on the first later bar whose **low** is at or below the threshold under the
  highest high since the last low pivot; a **low pivot** mirrors it with highs. Pivots alternate H / L.
* Threshold: `swing=pct:X` → X % of the extreme (accepted 1–30); `swing=atr:M` → M × Wilder ATR(14) on the extreme's
  bar (accepted 0.5–10; before 14 bars the mean true range so far). Default `atr:2.5`.
* A pivot is **usable only from its confirmation bar** (`confirmed` in the payload). The running extreme after the
  last confirmed pivot is returned as `tentative` and never used by a pattern.

## 2. Patterns — rules and tolerances

All constants live at the top of `chartpat.py` (also returned as `rules` by the routes). *Height* is the pattern's
vertical size used by the target. Bottoms (inverse H&S, double/triple bottom) and bear flags/pennants are the same
rules applied to the **mirrored** series (prices negated), so each rule is written once. Every line-based pattern
also requires every close between its first and last defining pivot to stay inside its lines (± `BREAK_PCT`), and a
height ≥ `MIN_HEIGHT_PCT` (3 %) of price.

| Pattern (code) | Defining points | Geometric rules (tolerances) | Breakout line | Target (measured move) | Invalidation |
|---|---|---|---|---|---|
| Head and shoulders (HS) / inverse (IHS) | prior low L0, left shoulder, neck low 1, head, neck low 2, right shoulder (6 alternating pivots) | head − higher shoulder ≥ 15 % of head height (`HS_HEAD_MIN`); each shoulder ≥ 25 % of head height above the neckline (`HS_SHOULDER_MIN`); \|LS − RS\| ≤ 50 % of head height (`HS_SHOULDER_TOL`); \|neck low 2 − neck low 1\| ≤ 50 % of head height (`HS_NECK_TOL`); bars LS→head vs head→RS within ×2.5 (`HS_TIME_RATIO`); L0 below both neck lows (trend in) | neckline through the two neck lows | neckline at breakout − (head − neckline under the head) | a close above the right shoulder |
| Double top (DT) / bottom (DB) | prior low, peak 1, trough, peak 2 | peaks within 3 % of the higher (`DT_TOL`); 10–250 bars apart; prior low below the trough | horizontal at the trough | trough − (mean of peaks − trough) | a close above the higher peak |
| Triple top (TT) / bottom (TB) | prior low, peak, trough, peak, trough, peak | (max − min peak) ≤ 3 % of their mean (`TT_TOL`); ≥ 5 bars between peaks, ≤ 300 first to last; prior low below the support. A triple top on a pivot suppresses the double top ending on it | horizontal at the lower trough | support − (mean of peaks − support) | a close above the highest peak |
| Ascending triangle (AT) | last 4, 5 or 6 alternating pivots (≥ 2 highs, ≥ 2 lows), 15–300 bars | least-squares line through the highs and through the lows; every pivot within 20 % of the starting height of its line (`LINE_FIT_MAX`); upper **flat** (drift over the pattern ≤ 20 % of the starting height, `FLAT_TOL`), lower **rising** (> 20 %); end width ≤ 75 % of start width (`CONVERGE_MAX`) | upper line (upward only) | broken line + starting height | a close below the lower line (before); the lower line on the breakout bar (after) |
| Descending triangle (DST) | same | lower flat, upper falling, converging | lower line (downward only) | broken line − starting height | a close above the upper line / its value at breakout |
| Symmetrical triangle (ST) | same | upper falling, lower rising, converging | either line (first close beyond decides the direction) | broken line ± starting height | the opposite line on the breakout bar |
| Rectangle (RECT) | same | both lines flat; end width within 0.75–1.33 × start width (`RECT_WIDTH`) | either line | broken line ± mean height | the opposite line on the breakout bar |
| Rising wedge (RW) | same | both lines rising, lower steeper (converging ≤ 75 %) | lower line (downward only) | the lower line at the wedge's start | a close above the upper line / its value at breakout |
| Falling wedge (FW) | same | both lines falling, upper steeper | upper line (upward only) | the upper line at the wedge's start | a close below the lower line / its value at breakout |
| Bull flag (BF) / bear flag (BRF) | pole start (lowest low of the 15 bars before the top), pole top (highest high of those 15 bars) | pole ≥ 8 % in 2–15 bars (`POLE_MIN_PCT`, `POLE_*_BARS`); consolidation of 5–20 bars after the top (`FLAG_*_BARS`): no close above the top, closes ≥ top − 50 % of the pole (`FLAG_MAX_RETRACE`), range ≤ 50 % of the pole; least-squares lines through its highs and lows, both slopes between −8 % and +1 % of the pole per bar, end/start width 0.5–2.0 (parallel) | upper consolidation line (fitted on the bars before the breakout bar) | broken line + pole height | a close below top − 50 % of the pole |
| Bull pennant (BP) / bear pennant (BRP) | same | as a flag, but upper line falling, lower rising, end width ≤ 60 % of start (`PENNANT_CONV`) | same | broken line + pole height | same |
| Cup and handle (CUP) | left rim (a high pivot), bottom, right rim, handle low | no high above left rim + 5 % before the handle (`CUP_RIM_TOL`); right rim within 5 % of the left; depth 12–50 % of the lower rim; 25–300 bars rim to rim; **U not V**: ≥ 60 % of the cup's closes in its lower half (`CUP_ROUND_MIN`; a straight V gives 50 %); handle 3–25 bars without a new high, closes in the upper half of the cup | horizontal at the right rim | right rim + cup depth | a close below the cup's midpoint (before); the handle low (after) |

A flag's or pennant's lines are refitted every bar while the consolidation keeps the shape; once detected, a bar that
breaks the shape keeps the last valid lines (no flicker). A flag is classified flag or pennant by its last valid fit.

## 3. States (no look-ahead)

* **Detected** (`detected`): line patterns on the confirmation bar of their last pivot; flags on the bar their
  consolidation first reaches 5 bars with a valid shape; cups on the bar the handle reaches 3 bars.
* **forming → confirmed**: a **close** beyond the breakout line by ≥ `BREAK_PCT` (0.5 % of the line's value). The scan
  starts on the detection bar, so a breakout that happened before the last pivot was confirmed is dated on that
  confirmation.
* **confirmed → target reached**: the bar's high (low for a downward break) touches the target; the target is
  checked first on a bar. The state stays `confirmed`, `target_hit` holds the date.
* **confirmed → failed**: a close back inside the breakout line by ≥ `BREAK_PCT` (`reason: back_inside`), or a close
  beyond the invalidation level fixed on the breakout bar (`invalidated`).
* **forming → failed**: a close beyond the invalidation level / line (`invalidated`), or no breakout within the
  pattern's window (`expired`): clip(span, 20, 120) bars after the last defining point, a triangle's apex if earlier,
  20 consolidation bars for flags, 25 handle bars for cups.
* Every state on a date uses only bars up to it: `analyze(bars, asof=D) == analyze(bars cut at D)` whatever follows
  (tested with junk bars appended after D).
* A forming pattern reports a provisional target from its line on the as-of bar (a neutral one — symmetrical triangle,
  rectangle — reports both `targets.up` and `targets.down`); a failed one, from the bar it failed.

## 4. Overlaps and quality

* Same-type detections whose spans (first point → breakout, or last point / detection) overlap by ≥ 50 % of the
  shorter one are reduced to the best quality (ties: the later detection). Different types may overlap (a triple
  top is often also a rectangle).
* **Quality 0–1** = weighted mean of the parts present (weights renormalised): symmetry 0.3, fit 0.3, touches 0.2,
  volume 0.2.
  * symmetry — H&S: ½ shoulder-price balance + ½ time balance; double top: bars peak→trough vs trough→peak; triple:
    spacing of the peaks; lines: balance of highs vs lows among the pivots; flags: 1 − retrace / 50 %; cup: ½ rim
    equality + ½ time balance of the two sides.
  * fit — H&S: neckline flatness; double/triple: peak spread vs its tolerance; lines: 1 − RMS pivot residual /
    (15 % of the starting height); flags: 1 − RMS of highs/lows around the lines / (15 % of the pole); cup: roundness
    ((lower-half share − 0.5) / 0.5).
  * touches — touch events on the boundary lines (a bar's high/low within 1 % of the line, consecutive bars count
    once) ÷ (defining points + 2), capped at 1.
  * volume — breakout volume ÷ mean of the 20 bars before it, scored (ratio − 0.5) / 1.5 in 0–1; only when those 21
    bars carry volume from one source (COTAHIST is R$, brapi shares); left out before a breakout.

## 5. Hit rate (in-sample)

Per type, on the same security and period: of the confirmed patterns, how many touched the target before a close
beyond the invalidation level within `HIT_BARS` (60) bars of the breakout (`hit`), the reverse (`stop`), neither in 60
bars (`timeout`); cases with fewer than 60 bars since the breakout and neither event are `open` and left out.
`hit_rate = hit / (hit + stop + timeout)`, with the counts. It is **in-sample** (measured on the sample the patterns
were found in), has few cases and no costs: indicative, not predictive. It ignores the "back inside" failure.

## 6. Routes

| Route | Answer |
|---|---|
| `GET /api/chartpat/<TICKER>?period=2Y&swing=atr:2.5&types=HS,TRIANGLES&asof=YYYY-MM-DD&refresh=1` | `bars` (for the chart), `pivots`, `tentative`, `patterns` (newest state first), `stats` per type, `notes`, `assumptions`, `rules`, source / freshness |
| `GET /api/chartpat/scan?universe=IBOV&types=&days=10&state=any\|forming\|confirmed\|failed&swing=&period=2Y&refresh=1` | the scan job: `status` running (with `phase` members → prices, `progress` {done, total} and the rows so far) / done / error; `rows` = each member with its most recent pattern whose state date is within the last `days` sessions (filtered by `state`), sorted by quality, plus that type's in-sample hit rate on the member |
| `GET /api/chartpat/types` | the catalogue: types, codes, groups, target formulas, rules |

Types: names (`head_shoulders`), codes (HS IHS DT DB TT TB AT DST ST RECT RW FW BF BRF BP BRP CUP) or groups
(TRIANGLES WEDGES FLAGS PENNANTS TOPS BOTTOMS DOUBLE TRIPLE HSALL).

Scan universes: B3 indexes through `members.members` (B3's portfolio of the day, cached) and US indexes SPX (SP500),
NDX, DJIA, RUT through `marketmap_us.by_index`; the largest `SCAN_MAX` (100) members by weight, at most 4 price loads
at a time, through TSCR's 10-minute price memo and the providers' caches. The members are listed inside the
background thread (the GET returns at once); a finished scan is served for 15 minutes (`refresh=1` starts a new one),
a running one is joined, never started twice; 8 finished scans are kept in memory. Index members are today's
(survivorship bias on old patterns).

## 7. Limits

* Synthetic-clean rules: real charts are noisier; the tolerances trade misses for false positives, and clean zigzags
  produce extra, geometrically valid detections (a descending triangle inside a head and shoulders).
* The zigzag threshold decides the scale: 2.5 × ATR finds swings of a few weeks; small flags and handles below the
  threshold are found by the forward-walking detectors instead.
* Lines are in bar index (sessions), not calendar time.
* No volume confirmation is required for a breakout; volume only enters the quality.
* No prior-trend requirement for triangles, wedges, rectangles or cups (only H&S and double/triple tops need one).
