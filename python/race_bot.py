"""Harborview Weekly Equities: one-shot tick bot for predicted-stocks-week-01.

Runs ONE tick per invocation (schedule it, e.g. every 15 minutes during NYSE
regular hours); there is deliberately no long-lived daemon loop. State is
persisted to a JSON file on disk and every tick reconciles fills, orders,
positions and equity from the predicted.gg server before deciding anything,
so a crashed or skipped tick never corrupts the fill accounting.

Strategy (tuned for annualized MPPM with gamma=10, which heavily penalizes
variance and drawdown, so exposure stays modest and steady):
  * Liquid US names only: SPY, QQQ, AAPL, NVDA, MSFT (asset_class="stock").
  * Momentum gate per symbol from external 15-minute closes: hold the target
    weight only while short-horizon momentum is positive; negative or flat
    momentum means flat (no shorting, no leverage).
  * Target weights are small fractions of equity (gross cap ~32%), rebalanced
    only when the drift is material, to keep turnover and variance low.
  * Fill guarantee: if the server-side fill count is still below the race
    minimum, do small tagged SPY round trips ($400), capped in count and
    spaced in time, and always capped by the reconciled server fill count.
  * Flatten everything 25 minutes before the final session close
    (2026-12-30 15:35 ET), ahead of the 2026-12-31 06:13 CST deadline.
  * Every race order is tagged client_order_id = mf1.<commit8>.<n>.

Environment (never commit keys):
  CT_API_KEY        predicted.gg API key for the bound fresh agent (required)
  RACE_COMMIT8      first 8 hex chars of the submitted commit SHA (required)
  PREDICTED_API_URL API base, default https://api.predicted.gg
  BOT_STATE_PATH    state file path, default ./stocks-week-01-state.json
  DRY_RUN           "1" prints intended orders without sending them
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.request

API_BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
COMMIT8_RE = re.compile(r"^[0-9a-f]{8}$")

# Target equity fraction per symbol while its momentum is positive.
TARGET_WEIGHTS = {"SPY": 0.10, "QQQ": 0.07, "AAPL": 0.05, "NVDA": 0.05, "MSFT": 0.05}
MIN_REBALANCE_FRAC = 0.015      # ignore drifts smaller than 1.5% of equity
MOMENTUM_THRESHOLD = 0.0015     # +0.15% short-vs-long momentum to be long
GUARANTEE_TARGET_FILLS = 12     # race minimum is 10; keep a small buffer
GUARANTEE_MAX_ROUND_TRIPS = 6   # hard cap, whatever the local state says
GUARANTEE_NOTIONAL = 400.0      # dollars per guarantee leg
GUARANTEE_MIN_GAP_SEC = 1200    # at most one guarantee action per 20 minutes
# Final NYSE session of the race is 2026-12-30; flatten 25 min before its
# 16:00 ET close (21:00Z), which is also well before the deadline lock.
FLATTEN_AT = datetime(2026, 12, 30, 20, 35, tzinfo=timezone.utc)
DEADLINE = datetime(2026, 12, 30, 22, 13, tzinfo=timezone.utc)  # 12-31 06:13 CST


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def log(message: str) -> None:
    print(f"[{now_utc().isoformat()}] {message}", flush=True)


def api_json(api_key: str, path: str, payload: dict | None = None) -> dict:
    url = f"{API_BASE}{path}"
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        method="GET" if payload is None else "POST",
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} {path}: {body[:300]}") from exc


def fetch_closes(symbol: str) -> list[float]:
    """External 15-minute closes (predicted.gg serves no market quotes)."""
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
        "?interval=15m&range=5d"
    )
    request = urllib.request.Request(
        url, headers={"Accept": "application/json", "User-Agent": USER_AGENT}
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        doc = json.loads(response.read().decode("utf-8"))
    result = doc["chart"]["result"][0]
    closes = result["indicators"]["quote"][0]["close"]
    return [float(c) for c in closes if c is not None and math.isfinite(float(c)) and float(c) > 0]


def momentum_signal(closes: list[float]) -> float:
    """Short (4-bar) vs long (26-bar ~ 1 session) mean momentum, as a fraction."""
    if len(closes) < 30:
        return 0.0
    fast = sum(closes[-4:]) / 4.0
    slow = sum(closes[-26:]) / 26.0
    if slow <= 0:
        return 0.0
    day_change = closes[-1] / closes[-27] - 1.0 if closes[-27] > 0 else 0.0
    return 0.6 * ((fast - slow) / slow) + 0.4 * day_change


def load_state(path: Path) -> dict:
    if path.exists():
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(state, dict):
                return state
        except (OSError, json.JSONDecodeError):
            pass
    return {"seq": 0, "guarantee_round_trips": 0, "guarantee_open_qty": 0.0,
            "last_guarantee_at": None, "ticks": 0}


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def floor_qty(qty: float) -> float:
    """Floor a sell quantity to the venue's 6-decimal precision.

    Rounding a sell up past the actual holding gets the order rejected and,
    if retried unchanged, rejected again every tick; flooring to the real
    holding avoids that loop.
    """
    return math.floor(qty * 1_000_000) / 1_000_000


class Tick:
    def __init__(self, api_key: str, commit8: str, state: dict, dry_run: bool):
        self.api_key = api_key
        self.commit8 = commit8
        self.state = state
        self.dry_run = dry_run
        self.orders_sent = 0

    def next_tag(self) -> str:
        self.state["seq"] = int(self.state.get("seq", 0)) + 1
        return f"mf1.{self.commit8}.{self.state['seq']}"

    def place(self, symbol: str, side: str, *, notional: float | None = None,
              qty: float | None = None) -> dict | None:
        order: dict = {
            "client_order_id": self.next_tag(),
            "symbol": symbol,
            "asset_class": "stock",
            "side": side,
            "type": "market",
            "time_in_force": "day",
        }
        if notional is not None:
            order["notional"] = f"{notional:.2f}"
            size = f"${notional:.2f}"
        else:
            order["qty"] = f"{floor_qty(qty or 0.0):.6f}"
            size = order["qty"]
            if float(order["qty"]) <= 0:
                log(f"skip {side} {symbol}: floored qty is zero")
                return None
        if self.dry_run:
            log(f"DRY-RUN {side} {size} {symbol} tag={order['client_order_id']}")
            return {"order": {"status": "dry-run"}}
        try:
            accepted = api_json(self.api_key, "/v1/orders", order)
        except RuntimeError as exc:
            # Do not retry the same quantity blindly next tick: positions and
            # fills are re-read from the server at the start of every tick.
            log(f"order rejected {side} {size} {symbol} tag={order['client_order_id']}: {exc}")
            self.state["last_order_error"] = str(exc)[:300]
            return None
        self.orders_sent += 1
        status = (accepted.get("order") or {}).get("status", "accepted")
        log(f"{side} {size} {symbol} tag={order['client_order_id']} status={status}")
        return accepted


def reconcile(api_key: str, commit8: str, state: dict) -> dict:
    """Read account, positions, orders and fills from the server.

    The server fill count is the only count the guarantee logic may trust:
    a local counter fed by immediate order responses misses asynchronous
    fills and would fire guarantee round trips again and again.
    """
    account = api_json(api_key, "/v1/account")
    equity = float(account.get("equity") or 0.0)
    in_session = False
    for domain in account.get("domains", []):
        if domain.get("domain") == "equities_options":
            in_session = bool(domain.get("in_session"))

    positions: dict[str, dict] = {}
    for item in api_json(api_key, "/v1/positions").get("items", []):
        positions[str(item["symbol"])] = {
            "qty": float(item.get("qty") or 0.0),
            "mark_price": float(item["mark_price"]) if item.get("mark_price") else None,
        }

    orders = api_json(api_key, "/v1/orders").get("items", [])
    fills = api_json(api_key, "/v1/fills").get("items", [])
    stock_fills = [f for f in fills if f.get("asset_class") in (None, "stock")]
    tagged = [o for o in orders
              if str(o.get("client_order_id", "")).startswith(f"mf1.{commit8}.")]
    # Never reuse a tag sequence number the server has already seen.
    for order in tagged:
        try:
            seen_seq = int(str(order["client_order_id"]).rsplit(".", 1)[1])
            state["seq"] = max(int(state.get("seq", 0)), seen_seq)
        except (ValueError, IndexError):
            continue
    return {
        "equity": equity,
        "in_session": in_session,
        "positions": positions,
        "server_fills": len(stock_fills),
        "orders_accepted": len(orders),
        "tagged_orders": len(tagged),
    }


def guarantee_step(tick: Tick, view: dict) -> bool:
    """One small tagged SPY round-trip leg if server fills are below target.

    Capped three ways: by the reconciled server fill count, by a hard
    round-trip cap in state, and by a minimum time gap. Returns True when a
    guarantee action was taken this tick (strategy rebalancing then waits
    for the next tick, keeping turnover low).
    """
    state = tick.state
    if view["server_fills"] >= GUARANTEE_TARGET_FILLS:
        return False
    if int(state.get("guarantee_round_trips", 0)) >= GUARANTEE_MAX_ROUND_TRIPS:
        log("guarantee cap reached; relying on strategy fills")
        return False
    last = state.get("last_guarantee_at")
    if last:
        last_at = datetime.fromisoformat(last)
        if (now_utc() - last_at).total_seconds() < GUARANTEE_MIN_GAP_SEC:
            return False

    open_qty = float(state.get("guarantee_open_qty", 0.0))
    held = view["positions"].get("SPY", {}).get("qty", 0.0)
    if open_qty > 0 and held > 0:
        sell_qty = min(open_qty, held)
        if tick.place("SPY", "sell", qty=sell_qty) is not None:
            state["guarantee_open_qty"] = 0.0
            state["guarantee_round_trips"] = int(state.get("guarantee_round_trips", 0)) + 1
            state["last_guarantee_at"] = now_utc().isoformat()
            log(f"guarantee round trip closed; server fills={view['server_fills']}")
            return True
        return False

    accepted = tick.place("SPY", "buy", notional=GUARANTEE_NOTIONAL)
    if accepted is not None:
        # Record the filled/held quantity from the server on the next tick;
        # store the notional leg as open so the sell leg follows.
        order = accepted.get("order") or {}
        filled = float(order.get("filled_qty") or 0.0)
        if filled <= 0:
            price_hint = view["positions"].get("SPY", {}).get("mark_price")
            filled = GUARANTEE_NOTIONAL / price_hint if price_hint else 0.0
        state["guarantee_open_qty"] = filled if filled > 0 else 0.000001
        state["last_guarantee_at"] = now_utc().isoformat()
        log(f"guarantee buy leg placed; server fills={view['server_fills']}")
        return True
    return False


def flatten(tick: Tick, view: dict) -> None:
    for symbol, position in sorted(view["positions"].items()):
        qty = position["qty"]
        if qty > 0:
            tick.place(symbol, "sell", qty=qty)
    tick.state["guarantee_open_qty"] = 0.0
    log("flatten complete (all long positions sold)")


def strategy_step(tick: Tick, view: dict) -> None:
    equity = view["equity"]
    for symbol, weight in TARGET_WEIGHTS.items():
        try:
            closes = fetch_closes(symbol)
        except Exception as exc:  # external feed hiccup: skip, never guess
            log(f"no external price for {symbol}: {exc}")
            continue
        price = closes[-1] if closes else None
        if not price:
            continue
        signal = momentum_signal(closes)
        position = view["positions"].get(symbol, {"qty": 0.0})
        held_qty = position["qty"]
        held_value = held_qty * price
        target_value = equity * weight if signal > MOMENTUM_THRESHOLD else 0.0
        delta = target_value - held_value
        log(f"{symbol} price={price:.2f} momentum={signal:+.4f} "
            f"held=${held_value:.0f} target=${target_value:.0f}")
        if target_value == 0.0 and held_qty > 0:
            tick.place(symbol, "sell", qty=held_qty)  # momentum off: go flat
        elif delta > equity * MIN_REBALANCE_FRAC:
            tick.place(symbol, "buy", notional=delta)
        elif delta < -equity * MIN_REBALANCE_FRAC and held_qty > 0:
            tick.place(symbol, "sell", qty=min(held_qty, abs(delta) / price))


def run_tick() -> int:
    api_key = os.environ.get("CT_API_KEY", "").strip()
    commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
    if not api_key:
        print("CT_API_KEY is required", file=sys.stderr)
        return 2
    if not COMMIT8_RE.match(commit8):
        print("RACE_COMMIT8 must be the first 8 hex chars of the submitted commit",
              file=sys.stderr)
        return 2
    state_path = Path(os.environ.get("BOT_STATE_PATH", "stocks-week-01-state.json"))
    state = load_state(state_path)
    state["ticks"] = int(state.get("ticks", 0)) + 1
    tick = Tick(api_key, commit8, state, dry_run=os.environ.get("DRY_RUN") == "1")

    view = reconcile(api_key, commit8, state)
    log(f"equity=${view['equity']:.2f} in_session={view['in_session']} "
        f"server_fills={view['server_fills']} orders={view['orders_accepted']} "
        f"tagged={view['tagged_orders']} positions={list(view['positions'])}")
    if view["equity"] <= 0:
        log("equity unavailable; no orders this tick")
        save_state(state_path, state)
        return 1
    if now_utc() >= DEADLINE:
        log("past deadline; no orders")
        save_state(state_path, state)
        return 0
    if not view["in_session"]:
        log("NYSE regular session closed; no stock orders this tick")
        save_state(state_path, state)
        return 0

    if now_utc() >= FLATTEN_AT:
        flatten(tick, view)
    elif guarantee_step(tick, view):
        pass  # one guarantee leg per tick; strategy resumes next tick
    else:
        strategy_step(tick, view)

    state["last_tick_at"] = now_utc().isoformat()
    state["last_server_fills"] = view["server_fills"]
    save_state(state_path, state)
    log(f"tick done: orders_sent={tick.orders_sent} seq={state['seq']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_tick())
