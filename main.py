#!/usr/bin/env python3
"""BTC Ledger bot: trend-following, fee-aware, drawdown-guarded.

Protocol: agent-fun/btc-ledger/v1. Reads one JSON candle line per asset on
stdin (15-minute candles quoted in BTC), answers exactly one decision line
per input line on stdout, exits at end of input. Standard library only,
fully deterministic (no randomness, no network, no clock).

Strategy
--------
Per asset (ETH, SOL, RAY vs BTC) keep the log-close history and two EMAs
(fast / slow). Enter long only when the trend is clearly up:

  * fast EMA above slow EMA by more than SEP_MIN (separation filter),
  * price above the slow EMA,
  * momentum over the last MOM_N bars above MOM_MIN (fee-aware: a round
    trip costs 0.6%, so weak drift is not worth trading),
  * regime filter: the slow EMA itself rising over the last SLOPE_N bars
    (a bounce inside a downtrend is not an entry).

Buy BUY_PCT percent of total holdings per entry, at most one position per
asset. Exit the whole position (sell 100%) when any of these fires:

  * price falls TRAIL below the highest close since entry (trailing stop),
  * price falls STOP below the entry close (hard stop),
  * the portfolio drawdown guard fires (see below),
  * the end of the window approaches (EXIT_STEP).
  (An EMA cross-down exit was tested and rejected: it fires hours after
  the top and sells into the drop. A position stopped out is not
  re-entered for RECOOL bars, so the bot does not chase the same bounce.)

Drawdown guard: score = final BTC x (1 - worst drawdown), so a deep
drawdown costs as much as a lost gain. The bot tracks its own equity
(BTC balance + positions at latest closes) and its peak; if equity falls
more than DD_GUARD below the peak it sells every position and pauses new
entries for COOLDOWN bars.

Own ledger: the harness never tells the bot its balance, so the bot
replicates the engine's exact integer arithmetic (pBTC, floor division,
0.3% fee, fills at the next candle's open) to track its BTC balance,
positions and pending orders, and to size buys off total holdings E.
Pending fills are estimated at the previous close until the asset's next
line arrives with the real open, then corrected exactly.

No new entries after ENTRY_LAST_STEP (a late entry cannot earn back its
fees before the forced closing sale) and everything is exited by
EXIT_STEP.
"""

import json
import math
import os
import sys

STEP_MS = 15 * 60_000
PBTC = 10 ** 12
START_PBTC = PBTC
BPS = 10_000
FEE_BPS = 30
UNIVERSE = ("ETH", "SOL", "RAY")

# ---- strategy parameters (overridable by environment for local tuning) ----
FAST = int(os.environ.get("BTC_FAST", "8"))            # fast EMA length (bars)
SLOW = int(os.environ.get("BTC_SLOW", "32"))           # slow EMA length (bars)
MOM_N = int(os.environ.get("BTC_MOM_N", "8"))          # momentum lookback (bars)
MOM_MIN = float(os.environ.get("BTC_MOM_MIN", "0.002"))  # min MOM_N-bar log return
SEP_MIN = float(os.environ.get("BTC_SEP_MIN", "0.001"))  # min fast/slow EMA gap
BUY_PCT = int(os.environ.get("BTC_BUY_PCT", "50"))     # % of holdings per entry
TRAIL = float(os.environ.get("BTC_TRAIL", "0.06"))     # trailing stop (fraction)
STOP = float(os.environ.get("BTC_STOP", "0.015"))      # hard stop vs entry (fraction)
DD_GUARD = float(os.environ.get("BTC_DD_GUARD", "0.03"))  # equity drawdown guard
COOLDOWN = int(os.environ.get("BTC_COOLDOWN", "16"))  # bars to pause after guard
CROSS_EXIT = int(os.environ.get("BTC_CROSS_EXIT", "0"))  # exit on EMA cross down
MOM_EXIT = float(os.environ.get("BTC_MOM_EXIT", "0.0"))  # exit when MOM_N ret < -this (0 = off)
SLOPE_N = int(os.environ.get("BTC_SLOPE_N", "8"))       # slow-EMA slope lookback (bars)
SLOPE_MIN = float(os.environ.get("BTC_SLOPE_MIN", "0.0005"))  # min slow-EMA rise over SLOPE_N
RECOOL = int(os.environ.get("BTC_RECOOL", "24"))         # bars to pause an asset after a stop exit
WARMUP = int(os.environ.get("BTC_WARMUP", "32"))        # bars of history before any entry
TIME_STOP = int(os.environ.get("BTC_TIME_STOP", "0"))    # exit if still under entry after this many bars (0 = off)
ENTRY_LAST_STEP = int(os.environ.get("BTC_ENTRY_LAST", "270"))
EXIT_STEP = int(os.environ.get("BTC_EXIT_STEP", "286"))

HOLD = {"action": "hold"}


def after_fee(x):
    return (x * (BPS - FEE_BPS)) // BPS


def value(qty, price):
    return (qty * price) // PBTC


class AssetState:
    """Per-asset price history, EMAs, and position bookkeeping."""

    def __init__(self):
        self.xs = []          # log closes (relative to first close)
        self.base = None      # first close, pBTC (int)
        self.ema_fast = None
        self.ema_slow = None
        self.qty = 0          # units held, in 1e-12 units
        self.pending = None   # (side, amount, t_decided) awaiting fill
        self.filled_est = None  # pending already applied at estimated price
        self.entry_x = None   # log close at the bar the entry was decided
        self.entry_step = None  # step the entry was decided
        self.max_x = None     # highest log close since entry
        self.last_close = None
        self.slow_hist = []   # slow EMA values, for the regime (slope) filter
        self.cool_until = -1  # step before which this asset may not re-enter

    def update_history(self, close):
        if self.base is None:
            self.base = close
        x = math.log(close / self.base)
        self.xs.append(x)
        af = 2.0 / (FAST + 1)
        as_ = 2.0 / (SLOW + 1)
        self.ema_fast = x if self.ema_fast is None else af * x + (1 - af) * self.ema_fast
        self.ema_slow = x if self.ema_slow is None else as_ * x + (1 - as_) * self.ema_slow
        self.slow_hist.append(self.ema_slow)
        self.last_close = close
        if self.qty > 0 and self.max_x is not None and x > self.max_x:
            self.max_x = x
        return x

    def ready(self):
        return len(self.xs) >= max(SLOW, WARMUP)

    def momentum(self):
        if len(self.xs) <= MOM_N:
            return 0.0
        return self.xs[-1] - self.xs[-1 - MOM_N]

    def uptrend(self):
        if not self.ready():
            return False
        if self.ema_fast is None or self.ema_slow is None:
            return False
        x = self.xs[-1]
        # Regime filter: the slow EMA itself must be rising, so a dead-cat
        # bounce inside a downtrend (fast above a falling slow EMA) is not
        # an entry. Without this the bot bleeds on every bounce when the
        # window trends down.
        if SLOPE_MIN > 0.0 or SLOPE_N > 0:
            if len(self.slow_hist) <= SLOPE_N:
                return False
            if self.slow_hist[-1] - self.slow_hist[-1 - SLOPE_N] < SLOPE_MIN:
                return False
        return (self.ema_fast - self.ema_slow > SEP_MIN
                and x > self.ema_slow
                and self.momentum() > MOM_MIN)

    def downtrend(self):
        if not self.ready():
            return False
        return self.ema_fast < self.ema_slow

    def stop_hit(self, x):
        if self.qty <= 0 or self.entry_x is None:
            return False
        if self.max_x is not None and x < self.max_x - math.log(1.0 / (1.0 - TRAIL)):
            return True
        return x < self.entry_x - math.log(1.0 / (1.0 - STOP))

    def time_stop_hit(self, step, x):
        """Dead-position rule: still under water TIME_STOP bars after the
        entry means the trend never developed; free the capital instead of
        bleeding slowly for the rest of the window."""
        if TIME_STOP <= 0 or self.qty <= 0 or self.entry_x is None:
            return False
        return step - self.entry_step >= TIME_STOP and x < self.entry_x


class Bot:
    def __init__(self):
        self.assets = {a: AssetState() for a in UNIVERSE}
        self.btc = START_PBTC
        self.t0 = None
        self.step = 0
        self.last_t = None
        self.peak = START_PBTC
        self.guard_until = -1

    # -- own ledger ------------------------------------------------------
    def equity(self):
        e = self.btc
        for a, st in self.assets.items():
            if st.qty > 0 and st.last_close is not None:
                e += value(st.qty, st.last_close)
        return e

    def _apply_fill(self, asset, open_price, estimated):
        """Apply a pending order's fill at `open_price`; estimated=True uses
        the previous close as a stand-in until the real open is known.
        A buy's spend leaves the BTC balance at the fill (it is known
        exactly), so the estimated fill deducts it at once; the correction
        then only adjusts the quantity for the real open."""
        st = self.assets[asset]
        side, amount, _t = st.pending
        if side == "buy":
            q = (after_fee(amount) * PBTC) // open_price
            if estimated:
                self.btc -= amount
                st.qty += q
                st.filled_est = ("buy", amount, q)
            elif st.filled_est is not None:
                _, _, q_est = st.filled_est
                st.qty += q - q_est
                st.filled_est = None
                st.pending = None
            else:
                self.btc -= amount
                st.qty += q
                st.pending = None
        else:
            gross = value(amount, open_price)
            proceeds = after_fee(gross)
            if estimated:
                self.btc += proceeds
                st.qty -= amount
                st.filled_est = ("sell", amount, proceeds)
            elif st.filled_est is not None:
                _, _, p_est = st.filled_est
                self.btc += proceeds - p_est
                st.filled_est = None
                st.pending = None
            else:
                self.btc += proceeds
                st.qty -= amount
                st.pending = None

    def _settle_pending(self, asset, t, open_price):
        """Settle this asset's pending order against the line just arrived:
        fill at this candle's open when it is the very next step, reject
        (no fill) when the asset skipped a step."""
        st = self.assets[asset]
        if st.pending is None:
            return
        _side, _amount, t_dec = st.pending
        if t == t_dec + STEP_MS:
            self._apply_fill(asset, open_price, estimated=False)
        elif t > t_dec + STEP_MS:
            # No candle at the next step: the order never filled.
            if st.filled_est is not None:
                # Undo the estimate applied at the step boundary.
                side, amount, est = st.filled_est
                if side == "buy":
                    self.btc += amount
                    st.qty -= est
                else:
                    self.btc -= est
                    st.qty += amount
                st.filled_est = None
            st.pending = None

    def _estimate_fills_at_step_boundary(self):
        """At the first line of a new step every pending order has already
        filled in the real engine (at each asset's next open). Apply them
        estimated at the previous close so decisions in this step see the
        right balances; each asset's own line corrects the estimate."""
        for asset, st in self.assets.items():
            if st.pending is not None and st.filled_est is None:
                if st.last_close is not None:
                    self._apply_fill(asset, st.last_close, estimated=True)

    # -- decisions -------------------------------------------------------
    def decide(self, line):
        try:
            c = json.loads(line)
        except (ValueError, RecursionError):
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset = c.get("asset")
        t = c.get("t")
        open_ = c.get("open")
        close = c.get("close")
        if asset not in self.assets or type(t) is not int:
            return HOLD
        if not (isinstance(open_, str) and open_.isascii() and open_.isdigit()
                and isinstance(close, str) and close.isascii() and close.isdigit()):
            return HOLD
        if len(open_) > 20 or len(close) > 20:
            return HOLD
        if self.t0 is None:
            self.t0 = t
        self.step = (t - self.t0) // STEP_MS
        if self.last_t is not None and t != self.last_t:
            self._estimate_fills_at_step_boundary()
        self.last_t = t

        st = self.assets[asset]
        o, k = int(open_), int(close)
        self._settle_pending(asset, t, o)
        x = st.update_history(k)

        # Equity peak / drawdown guard (marked at latest closes).
        e = self.equity()
        if e > self.peak:
            self.peak = e
        guard = self.step > 0 and e < self.peak * (1.0 - DD_GUARD)
        if guard:
            self.guard_until = self.step + COOLDOWN

        # --- exits ------------------------------------------------------
        if st.qty > 0 and st.pending is None:
            mom_exit = MOM_EXIT > 0.0 and st.momentum() < -MOM_EXIT
            stop_exit = st.stop_hit(x) or st.time_stop_hit(self.step, x)
            if (self.step >= EXIT_STEP or guard
                    or (CROSS_EXIT and st.downtrend())
                    or mom_exit or stop_exit):
                if stop_exit and self.step < EXIT_STEP and not guard:
                    st.cool_until = self.step + RECOOL
                want = (e * 100) // 100
                want = (e * 100) // 100
                q = (want * PBTC) // k
                if q > 0:
                    st.pending = ("sell", min(q, st.qty), t)
                    return {"action": "sell", "pct": 100}
                return HOLD

        # --- entries ----------------------------------------------------
        if (st.qty == 0 and st.pending is None
                and self.step <= ENTRY_LAST_STEP
                and self.step > self.guard_until
                and self.step > st.cool_until
                and st.uptrend()):
            # Size off total holdings; never spend BTC we do not have
            # (pending buys already reserve their spend).
            reserved = sum(s.pending[1] for s in self.assets.values()
                           if s.pending is not None and s.pending[0] == "buy")
            avail = self.btc - reserved
            for pct in (BUY_PCT, 20):
                want = (e * pct) // 100
                if want <= avail and want > 0:
                    st.pending = ("buy", want, t)
                    st.entry_x = x
                    st.entry_step = self.step
                    st.max_x = x
                    return {"action": "buy", "pct": pct}
        return HOLD


def main():
    bot = Bot()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(bot.decide(line), separators=(",", ":")) + "\n")
        out.flush()


main()
