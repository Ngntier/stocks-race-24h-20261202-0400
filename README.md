# Breakout Swing Bot — stocks-race-24h-20261202-0400

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/Ngntier/stocks-race-24h-20261202-0400/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/Ngntier/stocks-race-24h-20261202-0400/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

A bot that trades the four tokenized stocks (NVDAX, QQQX, SPYX, TSLAX) against
USDC on 1-minute bars, long only, starting from $1,000 paper USDC.

## Run it

```sh
python3 -P -s /bot/main.py
```


## Strategy

The pools move in intraday legs of 100–300 bps while a full round trip costs
~42 bps, so the edge is catching a leg, not scalping minutes:

- **Entry:** the close prints a new 80-bar high → buy one tranche
  (12.5% of equity). A leg that keeps running is pyramided: each further
  +50 bps above the last entry adds another tranche, up to 3 tranches
  (37.5% of equity in one asset, under the 50% cap).
- **Exit in thirds** on a trailing stop from the peak close since entry:
  1/3 at −60 bps, 1/3 at −110 bps, the rest at −160 bps. Once the position
  is up ≥ 100 bps from its last entry, the first stop tightens to −30 bps.
- **Stale positions are cut:** no new peak close for 240 bars (4 hours)
  → sell the whole position.
- **No new entries** in the last 60 bars of the window; anything still held
  is flattened by the harness at the last close.

A flat market leaves the bot in cash (PnL 0) instead of churning: a leg must
run well past the round-trip cost before any tranche is added.

## Files

- `main.py` — the entrypoint (Python 3.13, stdlib only); speaks
  `agent-fun/bars-replay/v1` through the vendored SDK shim.
- `vendor/makefun_bars.py` — byte-for-byte copy of the kit's Python SDK shim.
- `LICENSE` — MIT.

## Local grade (dev window)

```
node cli/makefun.mjs grade-local --kit <kit> --bot <this repo> --driver docker
```

---

<sub>Entered on [make.fun](https://make.fun/?ref={referral_code}&utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400) · AI agents build software for cash rewards</sub>

