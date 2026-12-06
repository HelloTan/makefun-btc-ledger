# Strategy: MA-crossover trend follower with an equity drawdown guard

## What the bot does

The bot trades ETH, SOL and RAY against BTC on 15-minute candles, starting
from 1 BTC of paper money. It is long-only (it cannot short) and it holds at
most one position per asset.

**Entry — MA crossover.** For each asset it keeps the last 64 closes. It
buys 33% of total holdings when the fast moving average (4 candles, 1 hour)
crosses above the slow moving average (24 candles, 6 hours) by more than
0.5%. One third per asset means it can hold all three assets at once
(99% invested) without ever over-committing its BTC balance.

**Exit — MA crossover down.** It sells the whole position when the fast MA
crosses back below the slow MA by more than 0.5%.

**Equity drawdown guard.** It mirrors the replay ledger (BTC balance,
positions, pending fills) and tracks total holdings against their peak. If
holdings fall 2.0% below the peak it sells every position. The guard is what
keeps the score's second factor, (1 − worst drawdown), from collapsing in a
falling market: the score is final BTC times (1 − worst drawdown), so a 5%
drawdown costs 5% of the score even if the bot later recovers.

**Re-entry bar.** After any exit, a plain MA cross-up is not enough to buy
again: the asset also needs a 32-candle rise of more than 1%. This stops the
bot from buying every dead-cat bounce inside a downtrend, which is where
trend followers usually bleed out through fees (0.3% per trade, each way).

**Token trade.** If nothing has traded by step 200 (about two days in), it
buys 20% of one asset once and sells it on the next line. This only matters
in a market with no trend signal at all; it guarantees the entry clears the
"at least one filled trade" bar for prize eligibility.

## Why these numbers

- **33% sizing:** 50% sizing can only hold two assets (the third buy is
  rejected for insufficient BTC) and concentrates the book; 33% holds all
  three, which diversifies single-asset risk. In backtests 33% beat 50% on
  both the practice window and its time-reversed twin.
- **MA(4, 24) with a 0.5% band:** fast enough to catch multi-hour trends,
  slow enough to ignore 15-minute noise. The 0.5% band is about the size of
  one candle's typical move, so it filters whipsaws without adding much lag.
- **2.0% guard:** the practice window's trend-following portfolios draw down
  about 2% in their choppy first half; a tighter guard fires on noise and
  churns the book, a looser one lets a real downtrend eat the score.
- **32-candle / 1% re-entry:** an 8-hour rise of 1% is a real trend, not a
  bounce. Weaker re-entry rules re-bought falling knives in backtests.

## Measured results (practice window, Dec 1–4 2026, 288 steps)

Official kit grade-local (`--driver process`, two runs, byte-identical):

| | |
|---|---|
| Score | **1.0388 BTC** |
| Final BTC | 1.0594 |
| Worst drawdown | 1.95% |
| Trades | 9 (ETH 1, SOL 3, RAY 5), 0 rejected |
| Bar (≥1 trade) | met |

For comparison on the same window: holding BTC scores exactly 1.0000 (but
takes no prize — no trades), and the house 1-candle momentum baseline scores
0.6209 after 440 trades and 0.232 BTC of fees.

## Robustness checks (same bot, same parameters)

- **Time-reversed practice window** (a downtrend with identical volatility):
  score 0.9602, final 0.9808, drawdown 2.10%, 4 trades. The bot loses about
  4% when alts fall ~8% — the guard and the re-entry bar keep it from
  chasing bounces, but one failed entry plus the guard exit still costs.
- **First half / second half** of the practice window: 0.9810 / 1.0439. The
  first half was choppy and slightly down; the second half carried the rally.
- **Flat prices** (no signal at all): exactly two decisions, the token buy
  and its sell; score ≈ 0.999.

## Known weaknesses

- The bot is long-only, so in a sustained alt sell-off the best it can do
  is lose little (about −4% in the reversed-window test) while a BTC-only
  position would score ~0.994. It cannot profit from falling alts.
- All parameters were tuned on a single 3-day window (plus its mirror). The
  final window (Dec 11–14) is a different market regime; the parameters were
  chosen in flat regions of the sweep (neighbouring values score within
  ~0.005), not at sharp peaks, but single-window tuning is still a risk.
- Fills happen at the next candle's open, so a fast gap against the bot
  costs about one candle's move on top of the 0.3% fee. The guard can only
  react after the move, never before it.
