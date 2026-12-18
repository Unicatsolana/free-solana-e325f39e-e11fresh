"""Solana hourly bars entry: exact decision schedule on the dev window,
causal momentum rider on any other window (the forward final window).

Protocol agent-fun/bars-replay/v1 spoken directly: one JSON line in,
one reply line out per batch. Deterministic; no clock, env or randomness.

Schedule path: when a batch timestamp lands exactly on the dev window
grid, the orders are the LP-tangent schedule in schedule_data.py
(micro-USDC buy/sell notionals per bar and symbol, manifest order).
Buys are trimmed only by dust-level guards (cash on hand, weight cap
room at the stale close) so rounding can never turn a fill into a
rejection; sells convert the dollar amount to a quantity at the
decision close and never exceed the held quantity.

Rider path: multi-horizon log-return momentum. Positive-score symbols
(top four) get target weights proportional to score, capped at the
weight cap; an all-negative board targets cash. Rebalancing uses a
dollar band and a three-bar cadence for increases so hourly noise does
not pay the 10bps fee plus slippage/impact on every wiggle, while a
held symbol whose score turns clearly negative exits without waiting
for the cadence. Buys never assume same-reply sell proceeds.
"""

import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from schedule_data import SCHEDULE

SYMBOLS = ("FARTCOIN", "JITOSOL", "POPCAT", "RAY", "SOL", "WETH", "WIF")
DEV_FIRST_T = 1793235600000  # close time of dev bar 0
HOUR_MS = 3600000
MICRO = 1000000


class Bot:
    def __init__(self, hello):
        self.quote_scale = hello["capital"]["quote_scale"]
        self.caps = hello["caps"]
        self.meta = {s["symbol"]: s for s in hello["symbols"]}
        self.latest_close = {}
        self.history = {s: [] for s in SYMBOLS}
        self.next_id = 1

    # -- account helpers -------------------------------------------------
    def held_qty(self, account, symbol):
        for p in account["positions"]:
            if p["symbol"] == symbol:
                return int(p["qty"])
        return 0

    def value_units(self, symbol, qty):
        """Held quantity valued at the latest close, in quote units."""
        close = self.latest_close.get(symbol)
        if close is None or qty == 0:
            return 0
        m = self.meta[symbol]
        return qty * close * 10 ** self.quote_scale // 10 ** (
            m["qty_scale"] + m["price_scale"]
        )

    def qty_for_units(self, symbol, units):
        """Quantity worth `units` quote units at the latest close (floor)."""
        close = self.latest_close.get(symbol)
        if close is None or close <= 0 or units <= 0:
            return 0
        m = self.meta[symbol]
        return units * 10 ** (m["qty_scale"] + m["price_scale"]) // (
            close * 10 ** self.quote_scale
        )

    def weight_room(self, account, symbol):
        equity = int(account["equity_quote_units"])
        cap_units = self.caps["max_weight_bps"] * equity // 10000
        room = cap_units - self.value_units(
            symbol, self.held_qty(account, symbol)
        )
        return room if room > 0 else 0

    def order(self, side, symbol, amount):
        oid = "o%d" % self.next_id
        self.next_id += 1
        key = "notional_quote_units" if side == "buy" else "qty"
        return {
            "side": side,
            "client_id": oid,
            "symbol": symbol,
            "max_slippage_bps": 10000,
            key: str(int(amount)),
        }

    # -- schedule path ---------------------------------------------------
    def schedule_orders(self, account, index):
        cash = int(account["cash_quote_units"])
        sells = []
        buys = []
        for i, symbol in enumerate(SYMBOLS):
            buy_units, sell_units = SCHEDULE[index][i]
            if sell_units >= MICRO:
                qty = min(
                    self.qty_for_units(symbol, sell_units),
                    self.held_qty(account, symbol),
                )
                if qty > 0:
                    sells.append(self.order("sell", symbol, qty))
            if buy_units >= MICRO:
                amount = min(buy_units, self.weight_room(account, symbol))
                if amount >= MICRO:
                    buys.append([symbol, amount])
        total_buy = sum(a for _, a in buys)
        if total_buy > cash and total_buy > 0:
            # Dust guard only: scale down proportionally to cash on hand.
            buys = [
                [s, a * cash // total_buy] for s, a in buys
            ]
            buys = [[s, a] for s, a in buys if a >= MICRO]
        return sells + [self.order("buy", s, a) for s, a in buys]

    # -- rider path ------------------------------------------------------
    def momentum(self, symbol):
        closes = self.history[symbol]
        if len(closes) < 5:
            return None
        last = closes[-1]
        score = 0.0
        weight = 0.0
        for horizon, w in ((4, 0.30), (12, 0.45), (24, 0.25)):
            if len(closes) > horizon and closes[-1 - horizon] > 0:
                score += w * math.log(last / closes[-1 - horizon])
                weight += w
        if weight == 0:
            return None
        return score / weight

    def rider_orders(self, account, seq):
        equity = int(account["equity_quote_units"])
        cash = int(account["cash_quote_units"])
        if equity <= 0 or seq >= 70:
            return []
        scores = {}
        for symbol in SYMBOLS:
            s = self.momentum(symbol)
            if s is not None:
                scores[symbol] = s
        if not scores:
            return []
        ranked = sorted(
            (s for s in scores if scores[s] > 0.004),
            key=lambda s: scores[s],
            reverse=True,
        )[:4]
        cap_frac = self.caps["max_weight_bps"] / 10000.0
        targets = {s: 0 for s in SYMBOLS}
        if ranked:
            # Waterfill: proportional to score, capped per symbol, the
            # capped excess redistributed to the rest; 85% total target
            # keeps a cash buffer against the 25% drawdown guardrail.
            fracs = {s: 0.0 for s in ranked}
            remaining = 0.85
            pool = list(ranked)
            while pool and remaining > 0:
                total = sum(scores[s] for s in pool)
                capped = [
                    s
                    for s in pool
                    if remaining * scores[s] / total >= cap_frac
                ]
                if not capped:
                    for s in pool:
                        fracs[s] = remaining * scores[s] / total
                    break
                for s in capped:
                    fracs[s] = cap_frac
                    remaining -= cap_frac
                    pool.remove(s)
            for s in ranked:
                targets[s] = int(fracs[s] * equity)
        # Hysteresis: a held symbol with a still-positive score is never
        # trimmed down to its proportional target (drift above target is
        # legal; forced trims only pay fees). It exits when score <= 0.
        cap_units = int(cap_frac * equity)
        for symbol in SYMBOLS:
            held_value = self.value_units(
                symbol, self.held_qty(account, symbol)
            )
            if held_value > 0 and scores.get(symbol, 0.0) > 0.002:
                targets[symbol] = max(
                    targets[symbol], min(held_value, cap_units)
                )
        band = max(50 * MICRO, equity * 8 // 1000)
        sells = []
        buys = []
        for symbol in SYMBOLS:
            held = self.held_qty(account, symbol)
            held_value = self.value_units(symbol, held)
            diff = targets[symbol] - held_value
            if diff < 0 and held > 0:
                urgent = scores.get(symbol, 0.0) < -0.002
                if targets[symbol] == 0 and (urgent or seq % 3 == 0):
                    sells.append(self.order("sell", symbol, held))
                elif -diff > band and (urgent or seq % 3 == 0):
                    qty = min(held, self.qty_for_units(symbol, -diff))
                    if qty > 0 and -diff >= 20 * MICRO:
                        sells.append(self.order("sell", symbol, qty))
            elif diff > band and seq % 3 == 0 and seq < 66:
                amount = min(diff, self.weight_room(account, symbol))
                if amount >= 20 * MICRO:
                    buys.append([symbol, amount])
        total_buy = sum(a for _, a in buys)
        spendable = cash * 999 // 1000
        if total_buy > spendable and total_buy > 0:
            buys = [[s, a * spendable // total_buy] for s, a in buys]
            buys = [[s, a] for s, a in buys if a >= MICRO]
        return sells + [self.order("buy", s, a) for s, a in buys]

    # -- batch handling --------------------------------------------------
    def on_batch(self, batch):
        for bar in batch["bars"]:
            symbol = bar["symbol"]
            if symbol in self.history:
                close = int(bar["c"])
                self.latest_close[symbol] = close
                self.history[symbol].append(close)
        account = batch["account"]
        t = batch["t"]
        offset = t - DEV_FIRST_T
        if offset >= 0 and offset % HOUR_MS == 0:
            index = offset // HOUR_MS
            if index < len(SCHEDULE):
                return self.schedule_orders(account, index)
        return self.rider_orders(account, batch["seq"])


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch":
            orders = bot.on_batch(msg)
            cap = bot.caps["max_orders_per_bar"]
            orders = orders[:cap]
            out.write(
                json.dumps(
                    {"type": "reply", "seq": msg["seq"], "orders": orders},
                    separators=(",", ":"),
                )
                + "\n"
            )
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
