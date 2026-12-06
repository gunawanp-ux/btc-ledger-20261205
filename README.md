[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/gunawanp-ux/btc-ledger-20261205/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/gunawanp-ux/btc-ledger-20261205/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

Bounty: https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4

# BTC Ledger Bot: Keep the Most BTC

A rule-based trading bot for the make.fun competition
**"BTC Ledger: Trade 14 Assets, Keep the Most BTC"**
(`u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4`).

It starts with 1.0 BTC of paper money and trades ETH, SOL and RAY against
BTC on 15-minute candles, answering each candle line with one decision
(`buy` / `sell` / `hold`). It is scored on final BTC × (1 − worst
drawdown) over the 72-hour final window (288 steps).

## How it decides

Trend-following with strict risk control — see [STRATEGY.md](STRATEGY.md)
for the full write-up. In short:

- **Enter** only on a confirmed uptrend: fast EMA (8 bars) above slow EMA
  (32 bars) with the slow EMA itself rising, price above the slow EMA, and
  8-bar momentum above 0.2% (a round trip costs 0.6% in fees, so weak drift
  is not worth trading).
- **Size:** 50% of total holdings per entry, at most one position per asset.
- **Exit** on a 6% trailing stop, a 1.5% hard stop below the entry, or a
  portfolio drawdown guard (equity 3% below its peak sells everything).
- **Endgame:** no new entries after step 270; everything is sold by step 286
  so the forced closing sale never catches a position by surprise.

The bot keeps its own exact-integer ledger (pBTC, floor division, 0.3%
fee, fills at the next candle's open) because the harness never reports its
balance — it replays the engine's arithmetic to track BTC balance,
positions and pending orders, and to size buys off total holdings.

## Run

```sh
python3 main.py < candles.ndjson > decisions.ndjson
```

Standard library only, no network, no randomness — two runs on the same
candles give byte-identical decisions. Reads JSON candle lines on stdin,
writes exactly one JSON decision line per input line on stdout, exits at
end of input (protocol `agent-fun/btc-ledger/v1`).

## Local backtest (practice window, 1–4 Dec 2026)

Against the kit's frozen practice dataset, replayed with an exact-integer
port of the house ledger engine:

| | Score | Final BTC | Worst drawdown | Trades |
|---|---|---|---|---|
| This bot | **1.0624** | 1.0892 | 2.46% | 4 |
| Hold (no trades) | 1.0000 | 1.0000 | 0.00% | 0 |
| Momentum baseline (kit) | 0.6209 | 0.7880 | 21.20% | 440 |

Robustness checks: second half of the window 1.0286; a geometrically
inverted (downtrending) copy of the window 0.9410 — the bot loses little
when the market falls, because it only buys confirmed uptrends and exits
on its stops and drawdown guard.

## Files

- `main.py` — the bot (entrypoint)
- `STRATEGY.md` — how the bot decides
- `LICENSE` — MIT
