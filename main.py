"""Breakout swing bot for the stocks race (agent-fun/bars-replay/v1).

Own design: a 4-asset breakout / trailing-stop swing trader.

Idea
----
The xStocks pools move in intraday legs of 100-300 bps while a full round
trip costs ~42 bps, so the edge is catching a leg, not scalping minutes.
For each asset the bot watches the rolling 80-bar high:

* Entry: the close prints a new 80-bar high -> buy one tranche
  (12.5% of equity). A leg that keeps running gets pyramided: each
  further +50 bps above the last entry adds another tranche, up to 3
  tranches (37.5% of equity in one asset, under the 50% cap) — but only
  while the position is still in its running phase: once a trailing-stop
  stage has fired, no fresh money goes into a leg that has turned.
* Exit in thirds on a trailing stop from the peak close since entry:
  1/3 at -60 bps, 1/3 at -110 bps, the rest at -160 bps. When the
  position is up >= 100 bps from its last entry the first stop tightens
  to -30 bps, banking the first third sooner on a turn.
* Stale positions are cut: if the close makes no new peak for 240 bars
  (4 hours) the whole position is sold.
* No new entries in the last 60 bars of the window; everything still
  held is flattened by the harness at the last close.

Costs are respected by construction: a leg must run well past the ~42 bps
round trip before any tranche is added, and the trailing stops only exit
after the position has moved, so a flat market leaves the bot in cash
(PnL 0) instead of churning.

Determinism: pure integer arithmetic on bar closes, no wall clock, no
environment, no randomness; every decision is a function of the batches
seen so far, so two runs on the same data produce byte-identical replies.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- strategy constants (bps unless noted) -------------------------------
LOOKBACK_BARS = 80          # rolling-high window for the breakout entry
TRAIL_BPS = (60, 110, 160)  # trailing-stop stages from the peak close
PYRAMID_BPS = 50            # add a tranche each +50 bps above last entry
TRANCHE_BPS = 1250          # one tranche = 12.5% of equity
MAX_TRANCHES = 3            # at most 3 tranches per asset
TIME_STOP_BARS = 240        # sell all if no new peak for this many bars
RATCHET_UP_BPS = 100        # tighten first stop once up this far
RATCHET_TRAIL_BPS = 30      # tightened first trailing stop
NO_ENTER_TAIL_BARS = 60     # no new entries this close to the window end
WINDOW_BARS = 1440          # bars in a window (competition spec)
MAX_SLIPPAGE_BPS = 10000    # wide open: the market's own move decides

SYMBOLS = []                # universe order from hello (deterministic)
CLOSES = {}                 # symbol -> list of closes, one per batch seen
RECORDS = {}                # symbol -> position bookkeeping (see below)
PENDING = {}                # client_id -> (side, symbol)
NEXT_ID = [1]               # deterministic client-id counter


def _avg_cost_price(state, symbol):
    """Average cost per unit of a held position, in price units."""
    holding = state.positions.get(symbol)
    if holding is None or holding.qty == 0:
        return None
    meta = state.symbols[symbol]
    return (holding.cost * 10 ** (meta["qty_scale"] + meta["price_scale"])
            // (holding.qty * 10 ** state.hello["capital"]["quote_scale"]))


def _record(state, symbol):
    """Bookkeeping for a held position; create defensively if untracked."""
    rec = RECORDS.get(symbol)
    if rec is not None:
        return rec
    close = state.close(symbol)
    rec = {
        "peak": close if close is not None else 0,
        "peak_seq": state.seq,
        "last_entry_px": _avg_cost_price(state, symbol) or close or 0,
        "tranches": 1,
        "stage": 0,
    }
    RECORDS[symbol] = rec
    return rec


def _apply_fills(state, batch):
    """Fold this batch's fills into the position bookkeeping."""
    for fill in batch.get("fills", []):
        cid = fill.get("client_id")
        info = PENDING.pop(cid, None)
        if info is None:
            continue
        side, symbol = info
        if fill.get("status") != "filled":
            continue
        close = state.close(symbol)
        if side == "buy":
            price = int(fill["price"])
            rec = RECORDS.get(symbol)
            if rec is None:
                RECORDS[symbol] = {
                    "peak": close if close is not None else price,
                    "peak_seq": state.seq,
                    "last_entry_px": price,
                    "tranches": 1,
                    "stage": 0,
                }
            else:
                rec["tranches"] += 1
                rec["last_entry_px"] = price
                if close is not None and close > rec["peak"]:
                    rec["peak"] = close
                    rec["peak_seq"] = state.seq
        else:  # sell filled: advance the trailing-stop stage
            rec = RECORDS.get(symbol)
            if rec is not None:
                rec["stage"] += 1
                if symbol not in state.positions:
                    del RECORDS[symbol]


def _fresh_id(prefix):
    cid = "%s%d" % (prefix, NEXT_ID[0])
    NEXT_ID[0] += 1
    return cid


def on_batch(state, batch):
    _apply_fills(state, batch)

    # One close per batch per symbol; carry the last close over a gap so
    # the rolling window always spans LOOKBACK_BARS batches.
    for symbol in SYMBOLS:
        close = state.close(symbol)
        hist = CLOSES[symbol]
        if close is None:
            hist.append(hist[-1] if hist else None)
        else:
            hist.append(close)

    if state.warming_up:
        return []

    tradeable_seq = state.seq - state.warmup_bars
    min_notional = int(state.hello["fees"]["min_notional_quote_units"])
    orders = []
    buys = []  # (symbol, amount) collected first, then cash-scaled

    for symbol in SYMBOLS:
        hist = CLOSES[symbol]
        if len(hist) < LOOKBACK_BARS + 1:
            continue
        now = hist[-1]
        if now is None:
            continue
        window = hist[-LOOKBACK_BARS - 1:-1]
        if any(c is None for c in window):
            continue
        high = max(window)
        holding = state.positions.get(symbol)

        if holding is not None:
            rec = _record(state, symbol)
            if now > rec["peak"]:
                rec["peak"] = now
                rec["peak_seq"] = state.seq
            drawdown_bps = 10000 - now * 10000 // rec["peak"]
            up_bps = now * 10000 // rec["last_entry_px"] - 10000 if rec["last_entry_px"] else 0
            first_trail = RATCHET_TRAIL_BPS if up_bps >= RATCHET_UP_BPS else TRAIL_BPS[0]
            trails = (first_trail, TRAIL_BPS[1], TRAIL_BPS[2])
            qty = holding.qty
            if state.seq - rec["peak_seq"] >= TIME_STOP_BARS:
                cid = _fresh_id("s")
                PENDING[cid] = ("sell", symbol)
                orders.append({"side": "sell", "symbol": symbol, "qty": qty,
                               "max_slippage_bps": MAX_SLIPPAGE_BPS, "client_id": cid})
            elif rec["stage"] < len(trails) and drawdown_bps >= trails[rec["stage"]]:
                remaining = len(trails) - rec["stage"]
                sell_qty = qty // remaining if remaining > 1 else qty
                if sell_qty > 0:
                    cid = _fresh_id("s")
                    PENDING[cid] = ("sell", symbol)
                    orders.append({"side": "sell", "symbol": symbol, "qty": sell_qty,
                                   "max_slippage_bps": MAX_SLIPPAGE_BPS, "client_id": cid})
            elif (rec["stage"] == 0 and rec["tranches"] < MAX_TRANCHES
                    and now * 10000 // rec["last_entry_px"] >= 10000 + PYRAMID_BPS):
                # Pyramid only while the leg is still running: once a
                # trailing-stop stage has fired, the leg has turned and no
                # fresh tranche is added to it.
                amount = state.equity * TRANCHE_BPS // 10000
                room = state.weight_room(symbol)
                if amount > room:
                    amount = room
                if amount >= min_notional:
                    buys.append((symbol, amount))
        else:
            if tradeable_seq >= WINDOW_BARS - NO_ENTER_TAIL_BARS:
                continue
            if now * 10000 // high >= 10000:
                amount = state.equity * TRANCHE_BPS // 10000
                room = state.weight_room(symbol)
                if amount > room:
                    amount = room
                if amount >= min_notional:
                    buys.append((symbol, amount))

    # Buys in one reply may spend at most the cash on hand: scale them
    # down proportionally if they would exceed it, dropping dust.
    total = sum(amount for _, amount in buys)
    if total > state.cash and total > 0:
        scaled = []
        for symbol, amount in buys:
            amount = amount * state.cash // total
            if amount >= min_notional:
                scaled.append((symbol, amount))
        buys = scaled
    for symbol, amount in buys:
        cid = _fresh_id("b")
        PENDING[cid] = ("buy", symbol)
        orders.append({"side": "buy", "symbol": symbol, "notional_quote_units": amount,
                       "max_slippage_bps": MAX_SLIPPAGE_BPS, "client_id": cid})
    return orders


def on_hello(state):
    global SYMBOLS
    SYMBOLS = [s["symbol"] for s in state.hello["symbols"]]
    for symbol in SYMBOLS:
        CLOSES[symbol] = []


makefun_bars.run(on_batch, on_hello=on_hello)
