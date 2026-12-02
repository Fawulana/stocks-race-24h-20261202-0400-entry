"""Trend-rider bot for the stocks race (agent-fun/bars-replay/v1).

Strategy: 240-bar breakout trend rider with momentum confirmation,
pyramiding into strength, one profit-taking partial, and a trailing stop.
Long only, deterministic, stdlib only. All arithmetic on prices is
integer (micro-USDC / raw price units); the only float is the 10-bar
mean used for the pullback-add check, computed identically every run.

Rules, per asset, on every batch (bar close):
  ENTER  when the close breaks above the trailing 240-bar high AND the
         trailing 240-bar return is >= +25 bps AND the trailing 60-bar
         return is >= +25 bps. Size: 30% of equity.
  ADD    up to 8 adds of 5% of equity, at least 5 bars apart, when
         either (a) the position is up >= 30 bps from its last add and
         the close is above the trailing 60-bar high, or (b) the asset
         is a top-2 leader by 240-bar return and dips >= 30 bps below
         its 10-bar mean. Adds are sized off equity with no trim
         threshold in the way; the harness's 50% position cap is the
         only ceiling.
  TAKE   once per position, when it is up >= 200 bps from its last add,
         sell one third of the position (locks gains, banks a trade).
  EXIT   the whole position when the close falls below the trailing
         90-bar low, or 100 bps below the peak since entry.
  No new entries after batch 1380 (the last 60 bars), so an entry
  always has time to earn back its ~30 bps round-trip cost.

Why this shape: a full-size round trip costs ~30-42 bps in fees,
slippage and pool impact, while the median 1-minute move is 0.4-5 bps,
so 1-minute scalping loses to costs (measured: house momentum -36.40,
house ema-cross -64.77 on the dev window). The profit sits in the
multi-hour trends (the dev window's NVDAX +3.75% 4-hour block), so the
bot only trades confirmed 240-bar breakouts and otherwise holds cash:
on the dev window it is flat through the slow second-half bleed
(H2 PnL $0.00, 0 trades) and rides the first-half trends.

Tuning round 2 (measured on the frozen dev window, validated on four
overlapping sub-windows: halves H1/H2 and shifted 18h windows W18a/W18b,
picked by best worst-window PnL, not by the single dev number):
  - v1 (+$8.10, 29 trades, worst window -$0.43) trimmed positions above
    40% of equity; the trims fired as often as one bar after an add and
    paid a round trip for nothing. Removing the trim: +$9.63, 19 trades.
  - Faster, smaller adds (30 bps / 5% / 5-bar gap / up to 8) ride the
    trend harder and restore the trade count: +$10.72, 21 trades.
  - One profit-take partial (+200 bps, sell 1/3, once per position)
    locks gains at ~zero PnL cost and banks extra trades: +$10.84,
    26 trades, worst window $0.00, max drawdown 1.19%.
  - Rejected by the worst-window test: holding exits longer (90-bar-low
    exit off / 240-bar low: full +$12.43 but W18b -$2.92), a 180-bar
    breakout (W18b -$10.45), dip-buying pullback legs (W18b -$2.73),
    trading NVDAX/TSLAX only (+$13.94 but 11 trades — under the
    20-trade race guardrail), and dropping the 60-bar return filter
    (H2 -$1.10).

Determinism: no network, no wall clock, no environment reads, no
randomness. State is the bar closes the harness sends and the account
it reports. Two runs on the same data produce identical replies.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- tuned parameters (measured on the frozen dev window) -----------------
HIGH_N = 240          # breakout lookback (bars)
LOW_N = 90            # exit lookback (bars)
TRAIL_BPS = 100       # trailing stop below the peak since entry
SIZE_FRAC_NUM = 30    # entry size: 30% of equity
SIZE_FRAC_DEN = 100
RET_MIN_BPS = 25      # 240-bar return needed to enter
RET60_MIN_BPS = 25    # 60-bar return needed to enter
ADD_BPS = 30          # position gain from last add needed to pyramid
ADD_FRAC_NUM = 5      # add size: 5% of equity
ADD_FRAC_DEN = 100
ADD_GAP = 5           # minimum bars between adds
MAX_ADDS = 8          # adds per position
TP_BPS = 200          # profit-take: position gain from last add ...
TP_FRAC_NUM = 1       # ... sell one third of the position, once
TP_FRAC_DEN = 3
DIP_BPS = 30          # pullback-add dip below the 10-bar mean
ENTRY_CUTOFF = 1380   # no new entries after this batch
MAX_SLIPPAGE_BPS = 1000  # 10%: 1-minute moves are far smaller; avoids rejections
MIN_NOTIONAL = 1000000   # 1 USDC, in quote units


class TrendRider:
    """Per-run strategy state. All decisions are pure functions of the
    closes seen so far and the account the harness reports."""

    def __init__(self, symbols):
        self.symbols = list(symbols)
        self.hist = {s: [] for s in self.symbols}
        self.peak = {}
        self.entry_px = {}
        self.last_add_bar = {}
        self.adds = {}
        self.tp_done = {}

    def _exit(self, symbol, held_qty, orders):
        orders.append({"side": "sell", "symbol": symbol, "qty": held_qty,
                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
        for d in (self.peak, self.entry_px, self.last_add_bar, self.adds,
                  self.tp_done):
            d.pop(symbol, None)

    def on_batch(self, state, batch):
        if state.warming_up:
            return []
        present = {b["symbol"] for b in batch["bars"]}
        for s in self.symbols:
            c = state.close(s)
            if c is not None and s in present:
                self.hist[s].append(c)
        k = state.seq
        if k < HIGH_N:
            return []
        # Trailing returns, exact integer bps.
        rets = {}
        rets60 = {}
        for s in self.symbols:
            h = self.hist[s]
            if len(h) > HIGH_N and h[-1 - HIGH_N]:
                rets[s] = (h[-1] - h[-1 - HIGH_N]) * 10000 // h[-1 - HIGH_N]
            if len(h) > 60 and h[-61]:
                rets60[s] = (h[-1] - h[-61]) * 10000 // h[-61]
        ranked = sorted(rets.items(), key=lambda kv: (-kv[1], kv[0]))
        leaders = {s for s, _ in ranked[:2]}
        orders = []
        for s in self.symbols:
            c = state.close(s)
            if c is None:
                continue
            h = self.hist[s]
            holding = state.positions.get(s)
            held = holding.qty if holding else 0
            if held:
                self.peak[s] = max(self.peak.get(s, c), c)
                if len(h) > LOW_N and c < min(h[-LOW_N - 1:-1]):
                    self._exit(s, held, orders)
                    continue
                if self.peak[s] and (self.peak[s] - c) * 10000 // self.peak[s] >= TRAIL_BPS:
                    self._exit(s, held, orders)
                    continue
                # Profit-take partial, once per position: sell one third
                # when up TP_BPS from the last add. Measured from the last
                # add price, so it trails the position up as it pyramids.
                if (not self.tp_done.get(s) and self.entry_px.get(s)
                        and (c - self.entry_px[s]) * 10000 // self.entry_px[s] >= TP_BPS):
                    qty = held * TP_FRAC_NUM // TP_FRAC_DEN
                    if qty > 0 and (qty * c * 10 ** 6 // 10 ** 15) >= MIN_NOTIONAL:
                        orders.append({"side": "sell", "symbol": s, "qty": qty,
                                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
                        self.tp_done[s] = True
                        continue
                # Pyramid / pullback adds.
                if (self.adds.get(s, 0) < MAX_ADDS
                        and k - self.last_add_bar.get(s, -10 ** 9) >= ADD_GAP):
                    do_add = False
                    if (self.entry_px.get(s)
                            and (c - self.entry_px[s]) * 10000 // self.entry_px[s] >= ADD_BPS
                            and len(h) > 60 and c > max(h[-61:-1])):
                        do_add = True
                    if not do_add and s in leaders and len(h) > 10:
                        mean = sum(h[-11:-1]) / 10
                        if (mean - c) * 10000 // mean >= DIP_BPS:
                            do_add = True
                    if do_add:
                        amt = state.equity * ADD_FRAC_NUM // ADD_FRAC_DEN
                        amt = min(amt, state.cash)
                        if amt >= MIN_NOTIONAL:
                            orders.append({"side": "buy", "symbol": s,
                                           "notional_quote_units": amt,
                                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
                            self.adds[s] = self.adds.get(s, 0) + 1
                            self.last_add_bar[s] = k
                            self.entry_px[s] = c
            else:
                if (k <= ENTRY_CUTOFF and len(h) > HIGH_N and c > max(h[-HIGH_N - 1:-1])
                        and rets.get(s, 0) >= RET_MIN_BPS
                        and rets60.get(s, -10 ** 9) >= RET60_MIN_BPS):
                    amt = state.equity * SIZE_FRAC_NUM // SIZE_FRAC_DEN
                    amt = min(amt, state.cash)
                    if amt >= MIN_NOTIONAL:
                        orders.append({"side": "buy", "symbol": s,
                                       "notional_quote_units": amt,
                                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
                        self.peak[s] = c
                        self.entry_px[s] = c
                        self.last_add_bar[s] = k
                        self.adds[s] = 0
        return orders


def main():
    rider = None

    def on_hello(state):
        nonlocal rider
        rider = TrendRider([s["symbol"] for s in state.hello["symbols"]])

    def on_batch(state, batch):
        return rider.on_batch(state, batch)

    makefun_bars.run(on_batch, on_hello=on_hello)


if __name__ == "__main__":
    main()
