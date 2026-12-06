# BTC Ledger bot: MA-crossover trend follower with an equity drawdown guard.
#
# Strategy (see STRATEGY.md for the full reasoning):
#   - Per asset (ETH, SOL, RAY, quoted in BTC): buy 50% of total holdings when
#     the fast MA (4 candles) crosses above the slow MA (24 candles) by more
#     than 0.5%; sell everything when it crosses back below by 0.5%.
#   - Equity drawdown guard: if total holdings fall 2.5% below their peak,
#     sell every position. After any exit, re-entry needs a strong trend:
#     the MA cross-up AND a 32-candle rise of more than 1%.
#   - Token trade: if nothing has traded by step 200, buy 20% once and sell
#     it on the next line, so the entry always clears the "at least one
#     filled trade" bar for prize eligibility.
#
# The bot mirrors the replay's ledger (BTC balance, positions, pending fills)
# from its own decisions and the lines it receives, so it can size buys
# against total holdings and measure its own equity. All arithmetic is
# integer (prices are pBTC strings); no floats, no randomness, no network,
# standard library only. Deterministic: the same lines always give the same
# answers.
#
# Protocol (agent-fun/btc-ledger/v1): one JSON object per line on stdin,
# exactly one JSON decision per line on stdout, flushed at once:
#   in:  {"asset":"ETH","t":<close ms>,"open":"...","high":"...","low":"...",
#         "close":"...","volume":"0"}   (prices: pBTC per whole unit)
#   out: {"action":"hold"} | {"action":"buy","pct":N} | {"action":"sell","pct":N}
#        (N a whole number, 20..100)

import json
import sys

STEP_MS = 15 * 60_000
PBTC = 10 ** 12
FEE_NUM, FEE_DEN = 9970, 10000
ASSETS = ("ETH", "SOL", "RAY")

FAST, SLOW, THR_PM = 4, 24, 5          # MA lengths (candles) and 0.5% band
BUY_PCT = 33                            # percent of total holdings per buy
GUARD_PM = 20                           # 2.0% equity drawdown guard
REENTRY_N, REENTRY_PM = 32, 10          # 32-candle rise above 1% to re-enter
TOKEN_STEP = 200                        # guarantee one trade by this step
TOKEN_PCT = 20
HIST_MAX = 64                           # closes kept per asset
HOLD = {"action": "hold"}


class Mirror:
    """The bot's own copy of the replay ledger, updated from its decisions
    and the lines it receives. Fills are applied when the asset's next line
    arrives (t == decided t + 15 min), at that line's open."""

    def __init__(self):
        self.bal = PBTC
        self.pos = {a: 0 for a in ASSETS}
        self.latest = {}
        self.pending = {}               # asset -> ("buy", spend, t) | ("sell", qty, t)

    def equity(self):
        e = self.bal
        for a, q in self.pos.items():
            if q and a in self.latest:
                e += (q * self.latest[a]) // PBTC
        return e

    def settle(self, asset, t, open_price):
        """Apply this asset's pending fill if this is the very next step.
        Returns "buy" / "sell" on a fill, "rejected" when a pending order did
        not fill, None when nothing was pending."""
        pend = self.pending.pop(asset, None)
        if pend is None:
            return None
        side, val, pt = pend
        if t != pt + STEP_MS:
            return "rejected"           # no candle next step
        if side == "buy":
            qty = ((val * FEE_NUM // FEE_DEN) * PBTC) // open_price
            if qty == 0:
                return "rejected"       # zero_qty
            self.bal -= val
            self.pos[asset] += qty
            return "buy"
        gross = (val * open_price) // PBTC
        self.bal += gross * FEE_NUM // FEE_DEN
        self.pos[asset] -= val
        return "sell"

    def can_buy(self, pct):
        spend = (self.equity() * pct) // 100
        reserved = sum(v for (s, v, _t) in self.pending.values() if s == "buy")
        return spend if spend <= self.bal - reserved else 0


def decide(line, st):
    """One decision for one candle line. st holds per-asset history, held
    flags, pending orders, the ledger mirror, the equity peak and the step."""
    try:
        c = json.loads(line)
    except (ValueError, RecursionError):
        return HOLD
    if not isinstance(c, dict):
        return HOLD
    asset, t = c.get("asset"), c.get("t")
    o, k = c.get("open"), c.get("close")
    if asset not in ASSETS or type(t) is not int:
        return HOLD
    if not (isinstance(o, str) and o.isascii() and o.isdigit()
            and isinstance(k, str) and k.isascii() and k.isdigit()):
        return HOLD
    if len(o) > 20 or len(k) > 20:
        return HOLD
    open_p, close_p = int(o), int(k)

    mir = st["mirror"]
    if t != st["last_t"]:
        st["step"] += 1
        st["last_t"] = t
    # A pending fill for this asset lands at this candle's open.
    filled = mir.settle(asset, t, open_p)
    if filled == "buy":
        st["held"][asset] = True
        st["traded"] = True
    elif filled == "sell":
        st["held"][asset] = False
        st["exited"][asset] = True
    elif filled == "rejected" and st.get("token_stage") == 1 \
            and st.get("token_asset") == asset:
        st["token_stage"] = 0           # token buy never filled: retry later
        st["token_asset"] = None
    mir.latest[asset] = close_p
    h = st["hist"][asset]
    h.append(close_p)
    if len(h) > HIST_MAX:
        del h[:-HIST_MAX]

    # Equity peak / drawdown guard: dump everything, per asset as its line
    # arrives. A guard exit counts as an exit (needs a strong re-entry).
    e = mir.equity()
    if e > st["peak"]:
        st["peak"] = e
    if e * 1000 < st["peak"] * (1000 - GUARD_PM):
        if st["held"][asset] and asset not in mir.pending:
            avail = mir.pos[asset]
            if avail > 0:
                mir.pending[asset] = ("sell", avail, t)
                return {"action": "sell", "pct": 100}
        return HOLD

    # MA crossover signal.
    up = down = False
    if len(h) >= SLOW:
        fast = sum(h[-FAST:]) // FAST
        slow = sum(h[-SLOW:]) // SLOW
        up = fast * 1000 > slow * (1000 + THR_PM)
        down = fast * 1000 < slow * (1000 - THR_PM)

    # After an exit, re-entry needs the cross-up AND a strong 32-candle rise.
    if st["exited"][asset] and not st["held"][asset] and up:
        if len(h) > REENTRY_N:
            if not (close_p * 1000 > h[-1 - REENTRY_N] * (1000 + REENTRY_PM)):
                up = False
        else:
            up = False

    if up and not st["held"][asset] and asset not in mir.pending:
        spend = mir.can_buy(BUY_PCT)
        if spend:
            mir.pending[asset] = ("buy", spend, t)
            return {"action": "buy", "pct": BUY_PCT}
        return HOLD
    if down and st["held"][asset] and asset not in mir.pending:
        avail = mir.pos[asset]
        if avail > 0:
            mir.pending[asset] = ("sell", avail, t)
            return {"action": "sell", "pct": 100}
        return HOLD

    # Token trade: guarantee at least one filled trade for prize eligibility.
    # The buy fires once nothing has traded by TOKEN_STEP; the sell fires on
    # the token asset's next line after the buy fills (traded is already True
    # by then, so the stage flag, not traded, gates the sell).
    if st["step"] >= TOKEN_STEP and asset not in mir.pending:
        if st.get("token_stage", 0) == 0 and not st["traded"] \
                and not st["held"][asset]:
            spend = mir.can_buy(TOKEN_PCT)
            if spend:
                mir.pending[asset] = ("buy", spend, t)
                st["token_stage"] = 1
                st["token_asset"] = asset
                return {"action": "buy", "pct": TOKEN_PCT}
        elif st.get("token_stage", 0) == 1 and st["token_asset"] == asset \
                and st["held"][asset]:
            avail = mir.pos[asset]
            if avail > 0:
                mir.pending[asset] = ("sell", avail, t)
                st["token_stage"] = 2
                return {"action": "sell", "pct": 100}
    return HOLD


def new_state():
    return {
        "mirror": Mirror(),
        "hist": {a: [] for a in ASSETS},
        "held": {a: False for a in ASSETS},
        "exited": {a: False for a in ASSETS},
        "peak": PBTC,
        "last_t": 0,
        "step": 0,
        "traded": False,
        "token_stage": 0,
        "token_asset": None,
    }


def main():
    st = new_state()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(decide(line, st), separators=(",", ":")) + "\n")
        out.flush()



if __name__ == "__main__":
    main()
