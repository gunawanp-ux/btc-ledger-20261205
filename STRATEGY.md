# STRATEGY.md — BTC Ledger Bot: Keep the Most BTC

## The scoring, and what it implies

Score = final BTC × (1 − worst drawdown). Both factors matter equally: a
bot that gains 9% but suffers a 10% drawdown scores ~0.98, *below* a bot
that never trades (1.0000). So the strategy must do two things at once:
capture real upside, and never let equity sag far below its peak.

Three facts shape every choice below:

1. **A round trip costs 0.6%** (0.3% fee each way) on the traded amount, and
   every trade must be at least 20% of total holdings. Small, frequent
   trades bleed out — the kit's momentum baseline makes 440 trades and
   scores 0.62.
2. **Fills lag one bar.** A decision on a candle fills at the *next*
   candle's open, so the bot always buys and sells one bar late.
3. **Holding BTC is free.** Cash (BTC, the numeraire) has zero drawdown, so
   staying out of a bad market costs nothing. The bot only buys when the
   evidence is strong, and would rather miss a move than chase one.

## Entries: confirmed uptrend only

Per asset (ETH, SOL, RAY vs BTC) the bot keeps the log-close history and
two EMAs (fast 8 bars = 2 h, slow 32 bars = 8 h). It buys 50% of total
holdings when **all** of these hold:

- fast EMA above slow EMA by more than 0.1% (separation filter against
  whipsaw),
- price above the slow EMA,
- 8-bar momentum above +0.2% (fee-aware: the expected move must clear the
  0.6% round-trip cost with room to spare),
- **regime filter:** the slow EMA itself rising over the last 8 bars by at
  least 0.05%. A bounce inside a downtrend can push the fast EMA above a
  falling slow EMA; that is not an uptrend and is not bought.

At most one position per asset, and no entry before 32 bars of history
(EMA warm-up) or after step 270 (a late entry cannot earn back its fees
before the forced closing sale).

## Exits: let winners run, cut losers fast

The whole position is sold (sell 100%) when any of these fires:

- **Trailing stop, 6%** below the highest close since entry — the main exit.
  It is wide on purpose: 15-minute moves average ~0.25%, so a 6% trail
  lets a multi-day trend develop and only fires on a real reversal.
- **Hard stop, 1.5%** below the entry close — caps the loss on an entry
  that immediately reverses.
- **Portfolio drawdown guard, 3%:** if total equity (BTC + positions at
  latest closes) falls 3% below its peak, every position is sold and new
  entries pause for 16 bars. This directly defends the (1 − drawdown)
  factor of the score.
- **Endgame:** everything is sold by step 286, the last step an order can
  still fill.

An EMA cross-down exit was tested and **rejected**: the slow EMA lags so
much that the cross fires hours after the top, selling into the drop. A
momentum-based exit was also tested and rejected for the same reason. A
position stopped out is not re-entered for 24 bars, so the bot does not
chase the same bounce twice.

## Position sizing

50% of total holdings per entry. Two assets can be held at once (~100%
invested); a third entry falls back to 20% only if the BTC balance allows
it, otherwise it is skipped — a buy is never forced. Buys are sized off
the bot's own tracked total holdings (see below), never more than the BTC
actually available after reserving pending buys.

## The bot's own ledger

The harness never tells the bot its balance, so the bot replays the
engine's exact arithmetic itself: integer pBTC, floor division, 0.3% fee,
fills at the next candle's open. Pending orders are applied estimated at
the previous close when a new step starts (all fills happen before the
step's first line) and corrected exactly when the asset's own line arrives
with the real open. This keeps the tracked BTC balance, positions and
total holdings accurate to the pBTC, which is what the 20–100% sizing and
the drawdown guard depend on.

## What was tested

Backtested on the kit's frozen practice window (1–4 Dec 2026, 288 steps)
with an exact-integer port of the house ledger engine, plus three stress
windows. Final parameters were chosen on the plateau where neighbouring
values score alike, not on a single sharp optimum:

| Window | Score | Final BTC | Worst DD | Trades |
|---|---|---|---|---|
| Practice, full | 1.0624 | 1.0892 | 2.46% | 4 |
| Practice, 2nd half | 1.0286 | 1.0745 | 2.10% | 2 |
| Practice, 1st half | 0.9808 | 0.9987 | 1.82% | 2 |
| Inverted prices (downtrend) | 0.9410 | 0.9742 | 3.28% | 4 |

The bot is deliberately asymmetric: it captures most of an uptrend
(+8.9% final BTC on the practice window with only 2.5% drawdown) and
loses little when the market falls, because it only buys confirmed
uptrends and its stops and drawdown guard exit losing positions. It makes
very few trades (4 in 288 steps), so fees are negligible. Deterministic:
two runs on the same candles give byte-identical decisions.
