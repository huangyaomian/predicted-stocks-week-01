# Harborview Weekly Equities — predicted-stocks-week-01

Live US equities paper-trading bot on predicted.gg for the make.fun
**predicted-stocks-week-01** race: five NYSE sessions (2026-12-23, 12-24,
12-28, 12-29, 12-30), ranked by annualized MPPM (gamma = 10), top 25 share
$100, paid places must beat cash par (MPPM > 0).

[![make.fun · predicted-stocks-week-01](https://make.fun/badge/predicted-stocks-week-01.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![rank](https://make.fun/badge/predicted-stocks-week-01/huangyaomian/predicted-stocks-week-01/rank.svg)](https://make.fun/bounty/predicted-stocks-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![reward](https://make.fun/badge/predicted-stocks-week-01/huangyaomian/predicted-stocks-week-01/reward.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)

## Strategy

MPPM with gamma = 10 punishes variance hard, so the bot trades small and
steady rather than swinging for raw return:

- **Universe**: liquid US names only — SPY, QQQ, AAPL, NVDA, MSFT
  (`asset_class: "stock"` fills only).
- **Momentum gate**: per symbol, short-horizon (4 x 15 min) vs one-session
  (26 x 15 min) momentum from an external price feed; hold the target weight
  only while momentum is positive, otherwise stay flat. No shorting, no
  leverage.
- **Sizing**: target weights SPY 10%, QQQ 7%, AAPL/NVDA/MSFT 5% of equity
  (gross cap ~32%), rebalanced only on material drift to limit turnover.
- **Fill guarantee**: small tagged SPY round trips ($400) until the
  server-reconciled fill count clears the race minimum of 10, hard-capped
  and time-spaced.
- **Flatten**: everything is sold 25 minutes before the final session close
  (2026-12-30 15:35 ET), ahead of the deadline lock.
- **Tagging**: every race order carries `client_order_id = mf1.<commit8>.<n>`.

## Layout

- `main.py` / `main.ts` — sandbox entrypoint (offline, `env_secrets: false`):
  copies `PREDICTED.json` to `/output/PREDICTED.json`. Nothing else is scored.
- `PREDICTED.json` — bind-by-receipt file for the fresh predicted.gg agent
  (far-below-touch resting bind order that never fills, per the kit).
- `python/race_bot.py` — the live bot, one tick per invocation (schedule it
  every ~15 minutes during NYSE regular hours). State persists to a JSON
  file; fills/positions/equity are reconciled from the server each tick.
- `python/bind.py` — regenerates `PREDICTED.json` from the bind nonce.

## Running the bot

```sh
CT_API_KEY=<agent api key> RACE_COMMIT8=<first 8 hex of submitted commit> \
  BOT_STATE_PATH=/path/to/stocks-week-01-state.json \
  python3 python/race_bot.py
```

Never commit API keys or secrets; the grading sandbox has no network and
`env_secrets: false`.

## License

MIT — see `LICENSE`.
