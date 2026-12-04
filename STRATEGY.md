# Strategy

## The game

The bot starts with 1 BTC of paper money and trades ETH, SOL and RAY against BTC on
15-minute candles. Every trade fills at the next candle's open and pays a 0.3% fee
(0.6% a round trip), and every trade must be at least 20% of total holdings. The
score is **final BTC x (1 - worst drawdown)**, so a deep drawdown costs exactly as
much as the same percentage of final BTC. At the end of the window every open
position is force-sold at its latest close with the same fee.

## What the practice window showed

- A 15-minute alt/BTC candle moves about 0.5% (standard deviation). The fee on a
  round trip is 0.6%, so trading every candle — as the house momentum baseline does —
  is a guaranteed bleed: 440 trades, practice score 0.62, final 0.79 BTC, 21% worst
  drawdown.
- Single-candle direction barely persists (about 52–55% of candles continue the
  previous candle's direction). Short-horizon momentum is mostly noise.
- Multi-candle moves do persist a little: a 5-candle (75-minute) rise of 1.5% or more
  is usually the start of a move that runs a few percent further, not a top.
- All three alts drifted down against BTC over the practice window (ETH −2.8%,
  SOL −5.0%, RAY −2.5% in BTC terms), so any strategy that stays exposed to alts
  through chop loses. The bot therefore spends most of the window in BTC and only
  buys on a strong, confirmed move.

## How the bot decides

Per asset, it keeps the close history and its own exact-integer ledger (BTC balance,
quantities, orders waiting to fill), mirroring the engine, so it always knows what
it holds and never asks for a buy it cannot pay for.

**Enter** — buy 40% of total holdings when all of these hold:

1. the close is up more than **1.5% over the last 5 candles** (75 minutes), and
2. the latest candle itself closed up (the move is still going, not already reversing).

**Exit** — sell 100% (the whole position) on the first of:

1. **Trailing stop:** the close falls more than **2%** below the highest close since
   entry — a losing trade is cut at roughly 2% of the position plus fees;
2. **Momentum reversal:** the last 4 candles are down more than **1%**;
3. **Time:** the position has been held **36 steps** (9 hours) — a trend that has not
   paid by then is not going to;
4. **Equity drawdown guard:** total equity falls more than **2.5%** below its running
   peak — everything is flattened.

**Guards on new entries:**

- While equity is more than **1.5%** below its running peak, no new position is
  opened at all.
- No new position is opened from step 280 of the 288-step window on: with fewer
  than 8 candles left, a trend has no time to pay its fee before the forced sale.
- A buy is only attempted when the bot's own ledger says the BTC balance covers
  the spend after orders already waiting to fill — so no order is ever rejected
  for insufficient BTC.

## Why these parameters

They are few, round, and chosen on the practice window as a broad plateau, not a
sharp peak: entry thresholds of 1.5–3% over 4–5 candles, trailing stops of 1.5–2%,
and sizes of 25–40% all score within a few tenths of a percent of each other, and
the chosen set is near the middle of that plateau. The hold cap was shortened from
48 steps (12 h) to 36 steps (9 h) on 2026-12-04 after re-grading: 36 steps scores
1,040,501,642,609 pBTC vs 1,037,442,131,903 at 48 steps, with the first half of the
window unchanged and the second half slightly better — a 15-minute momentum trade
that has not paid in 9 hours is not going to, and the shorter cap cuts exposure to
the late-window drift-down. Hold caps of 30–48 steps all score within ~0.5% of
each other, so 36 is a round point on the plateau, not a fitted peak (42 steps
scores marginally higher still, but 10.5 hours is not a round choice and picking
the sweep maximum would be fitting the practice window). Split-half checks (first
144 steps vs last 144) show the same profile in both halves: roughly flat in choppy
stretches (score ≈ 0.995) and gaining in trending stretches (score ≈ 1.035), with
worst drawdown under 2% in each half. The final window is unseen future data, so
the bot deliberately does not fit the practice window any tighter than this.

## Practice result (house grader, `grade-local`, two runs, identical action logs)

| | Score (pBTC) | Final BTC | Worst drawdown | Trades |
|---|---|---|---|---|
| This bot | 1,040,501,642,609 | 1.058231 | 1.6753% | 11 |
| Momentum baseline | 620,892,344,722 | 0.787967 | 21.2032% | 440 |
| Hold-only | 1,000,000,000,000 | 1.000000 | 0% | 0 (no prize) |

## Implementation notes

- Pure Python 3.13 standard library, run as `python3 -P -s main.py`.
- All comparisons are exact integer arithmetic on the pBTC prices — no floats, no
  wall-clock, no randomness, no network, no unordered iteration — so two runs give
  byte-identical decisions.
- One JSON decision per input line, flushed immediately; exits cleanly at EOF.
  Malformed input lines are answered with a hold, so the bot stays in lockstep.
- Runtime on the 864-line practice window is ~0.1 s with zero stderr, far inside
  the 300 s wall budget.
