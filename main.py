# BTC Ledger bot: selective 5-candle momentum with a trailing stop and a drawdown guard.
#
# Protocol (agent-fun/btc-ledger/v1): one JSON candle line on stdin per asset per 15-minute
# step (ETH, SOL, RAY, quoted in BTC), one JSON decision per line on stdout, flushed at once,
# exit cleanly at EOF. Pure Python 3.13 standard library, deterministic: exact integer
# arithmetic only, no floats, no wall-clock, no randomness, no network, no unordered iteration.
#
# Strategy (see STRATEGY.md for the full reasoning):
#   - Enter: an asset's close is up more than 1.5% over the last 5 candles AND the latest
#     candle closed up. Buy 40% of total holdings.
#   - Exit a position on the first of: price more than 2% below its peak since entry
#     (trailing stop), the last 4 candles down more than 1%, held 48 steps (12 h), or total
#     equity more than 2.5% below its running peak. Sell 100% (the whole position).
#   - Guards: open no new position while equity is more than 1.5% below its peak, or after
#     step 280 of the 288-step window (too little time left for a trend to pay its fee).
#   - The bot keeps its own exact-integer ledger (BTC balance, quantities, pending orders)
#     mirroring the engine, so it knows what it holds and never asks for a buy it cannot pay
#     for. A buy is only attempted when the estimated BTC balance covers its spend.
#
# Why this shape: the 0.3% fee per trade (0.6% a round trip) kills the candle-chasing
# baseline (440 trades, practice score 0.62). A 15-minute alt/BTC candle moves ~0.5%, so only
# a sustained multi-candle move is worth paying for, and a tight trailing stop caps what any
# one losing trade can cost. The score multiplies final BTC by (1 - worst drawdown), so the
# drawdown guard matters as much as the entries.

import json
import sys

STEP_MS = 15 * 60_000
START_PBTC = 10 ** 12
QTY_PER_UNIT = 10 ** 12
FEE_NUM = 9970  # 0.3% fee: afterFee(x) = x * 9970 // 10000
FEE_DEN = 10_000
TOTAL_STEPS = 288  # the window's step count (practice and final alike)

# Strategy parameters (few, round, chosen on the practice window; see STRATEGY.md).
K = 5            # momentum lookback, in candles
ENTRY_NUM = 15   # entry needs a K-candle rise over ENTRY_NUM / 1000 = 1.5%
ENTRY_DEN = 1000
BUY_PCT = 40     # percent of total holdings per entry
TRAIL_NUM = 2    # trailing stop: exit when price falls over TRAIL_NUM / 100 = 2% off peak
TRAIL_DEN = 100
EXIT_K = 4       # reversal exit: EXIT_K-candle return under -EXIT_NUM / EXIT_DEN = -1%
EXIT_NUM = 1
EXIT_DEN = 100
MAXHOLD = 48     # maximum hold, in steps (12 hours)
DD_STOP_NUM = 15    # stop opening while equity is over DD_STOP_NUM / 1000 = 1.5% off peak
DD_STOP_DEN = 1000
DD_FLAT_NUM = 25    # flatten positions when equity is over DD_FLAT_NUM / 1000 = 2.5% off peak
DD_FLAT_DEN = 1000
NO_ENTRY_AFTER = 280  # no new entries from this step on (last 8 steps of the window)

HOLD = {"action": "hold"}


class Asset:
    """One asset's view: close history, position state, and any order waiting to fill."""

    __slots__ = ("closes", "peak_close", "entry_step", "pending")

    def __init__(self):
        self.closes = []        # closes, oldest first, capped at 96
        self.peak_close = 0     # highest close since entry (0 when not holding)
        self.entry_step = -1    # step the current position was entered, -1 when not holding
        self.pending = None     # None or (side, amount, t): a buy's spend or a sell's qty


def value(qty, price):
    return qty * price // QTY_PER_UNIT


def after_fee(x):
    return x * FEE_NUM // FEE_DEN


class Bot:
    def __init__(self):
        self.assets = {}
        self.btc = START_PBTC
        self.qty = {}           # asset -> quantity in 1e-12 units
        self.latest = {}        # asset -> latest close (pBTC per unit)
        self.step = -1
        self.last_t = None
        self.peak_eq = START_PBTC

    def asset(self, name):
        a = self.assets.get(name)
        if a is None:
            a = Asset()
            self.assets[name] = a
            self.qty[name] = 0
        return a

    def equity(self):
        e = self.btc
        for name, q in self.qty.items():
            if q > 0:
                e += value(q, self.latest[name])
        return e

    def decide(self, line):
        try:
            c = json.loads(line)
        except (ValueError, RecursionError):
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset, t = c.get("asset"), c.get("t")
        open_, close = c.get("open"), c.get("close")
        if not isinstance(asset, str) or type(t) is not int:
            return HOLD
        if not (isinstance(open_, str) and open_.isascii() and open_.isdigit()
                and isinstance(close, str) and close.isascii() and close.isdigit()):
            return HOLD
        if len(open_) > 20 or len(close) > 20:
            return HOLD
        o, k = int(open_), int(close)

        if self.last_t != t:
            self.last_t = t
            self.step += 1
        a = self.asset(asset)

        # An order decided on this asset's previous line filled at this candle's open only
        # when this is the very next step; a later line means the order was rejected
        # (no candle at the next step) and nothing changed.
        if a.pending is not None:
            side, amount, pt = a.pending
            a.pending = None
            if t == pt + STEP_MS:
                if side == "buy":
                    q = after_fee(amount) * QTY_PER_UNIT // o
                    if q > 0:
                        self.qty[asset] += q
                        self.btc -= amount
                        a.peak_close = k
                        a.entry_step = self.step
                else:
                    q = amount if amount <= self.qty[asset] else self.qty[asset]
                    if q > 0:
                        self.btc += after_fee(value(q, o))
                        self.qty[asset] -= q
                        a.peak_close = 0
                        a.entry_step = -1
            else:
                a.peak_close = 0
                a.entry_step = -1

        self.latest[asset] = k
        a.closes.append(k)
        if len(a.closes) > 96:
            a.closes.pop(0)
        closes = a.closes
        n = len(closes)
        holding = self.qty[asset] > 0
        if holding and k > a.peak_close:
            a.peak_close = k

        e = self.equity()
        if e > self.peak_eq:
            self.peak_eq = e
        peak = self.peak_eq

        # --- exits ---
        if holding:
            if (a.peak_close - k) * TRAIL_DEN > a.peak_close * TRAIL_NUM:
                pass  # trailing stop hit
            elif n > EXIT_K and closes[-1] * EXIT_DEN < closes[-1 - EXIT_K] * (EXIT_DEN - EXIT_NUM):
                pass  # momentum reversed over the last EXIT_K candles
            elif self.step - a.entry_step >= MAXHOLD:
                pass  # held long enough
            elif e * DD_FLAT_DEN < peak * (DD_FLAT_DEN - DD_FLAT_NUM):
                pass  # equity drawdown guard: flatten
            else:
                return HOLD
            a.pending = ("sell", self.qty[asset], t)
            a.peak_close = 0
            a.entry_step = -1
            return {"action": "sell", "pct": 100}

        # --- entries ---
        if e * DD_STOP_DEN < peak * (DD_STOP_DEN - DD_STOP_NUM):
            return HOLD  # equity too far off its peak: open nothing new
        if self.step >= NO_ENTRY_AFTER:
            return HOLD  # too little window left for a trend to pay its fee
        if n > K and closes[-1] * ENTRY_DEN > closes[-1 - K] * (ENTRY_DEN + ENTRY_NUM) \
                and closes[-1] > closes[-2]:
            spend = e * BUY_PCT // 100
            waiting = 0
            for other in self.assets.values():
                if other.pending is not None and other.pending[0] == "buy":
                    waiting += other.pending[1]
            if spend > 0 and spend <= self.btc - waiting:
                a.pending = ("buy", spend, t)
                return {"action": "buy", "pct": BUY_PCT}
        return HOLD


def main():
    """Answer every line on stdin with one decision line on stdout, flushed at once,
    until end of input."""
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
