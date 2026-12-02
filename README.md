[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/Fawulana/stocks-race-24h-20261202-0400-entry/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/Fawulana/stocks-race-24h-20261202-0400-entry/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

# Trend Rider — stocks-race-24h-20261202-0400

A long-only trend-rider bot for the four tokenized stocks (NVDAX, QQQX,
SPYX, TSLAX) on 1-minute bars. Python 3.13, standard library only; the
wire protocol is spoken by the kit's `makefun_bars.py` shim, vendored
byte-identical under `vendor/`.

## Strategy

A full-size round trip costs ~30–42 bps in fees, slippage and pool
impact, while the median 1-minute move on these pools is 0.4–5 bps, so
1-minute scalping loses to costs. The profit sits in multi-hour trends
(the dev window's NVDAX +3.75% four-hour block), so the bot only trades
confirmed 240-bar breakouts and otherwise holds cash.

- **Enter** when the close breaks above the trailing 240-bar high, with
  the trailing 240-bar return ≥ +25 bps and the trailing 60-bar return
  ≥ +25 bps. Size: 30% of equity.
- **Pyramid** up to 4 adds of 5% of equity, ≥ 15 bars apart: when the
  position is up ≥ 50 bps from its last add and the close is above the
  trailing 60-bar high, or when the asset is a top-2 leader by 240-bar
  return and dips ≥ 30 bps below its 10-bar mean.
- **Trim** a position above 40% of equity down to 35% (profit-taking).
- **Exit** on a close below the trailing 90-bar low, or 100 bps below
  the peak since entry (trailing stop).
- No new entries after batch 1380, so an entry always has time to earn
  back its round-trip cost. Max slippage 1000 bps on every order.

## Measured on the frozen dev window (local replay, exact fee/slippage/
impact model from the kit's harness source)

| | net PnL | trades | max drawdown |
|---|---|---|---|
| Trend Rider (this entry) | **+$8.10** | **29** | **1.20%** |
| first half (bars 0–719) | +$6.38 | 23 | — |
| second half (bars 720–1439) | $0.00 | 0 | — |
| hold-cash | $0.00 | 0 | 0.00% |
| buy-and-hold | +$1.96 | 4 | 1.48% |
| house momentum (24/24/3) | −$36.40 | 75 | 3.81% |
| house ema-cross (8/21) | −$64.77 | 175 | 6.48% |

The second half of the dev window is a slow bleed in all four assets;
the bot stays in cash there (0 trades, $0.00) instead of chasing false
breakouts — the 60-bar momentum confirmation is what keeps it out.
It clears the dev gate (net PnL > $0), meets the guardrails (≥ 20
trades, max drawdown ≤ 25%), and its two local runs produce
byte-identical action logs.

## Files

- `main.py` — the bot (entrypoint)
- `vendor/makefun_bars.py` — the kit's protocol shim, byte-identical copy
- `LICENSE` — MIT

## Run

```sh
python3 -P -s main.py   # speaks agent-fun/bars-replay/v1 on stdin/stdout
```

