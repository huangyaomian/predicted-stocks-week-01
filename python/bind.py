"""Bind-by-receipt helper for predicted-stocks-week-01 (stdlib only).

Computes the deterministic bind nonce
  mf1: + base32(sha256("makefun predicted bind v1\\n<slug>\\n<account>\\n<agent>"))[:40]
and places one far-below-touch resting limit buy carrying that nonce as its
client_order_id, then writes PREDICTED.json {handle, order, receipt} at the
repository root.

Per this competition's kit, the bind order rests on BTC-USD at a $1 limit
(asset_class="crypto", qty="0.0001", gtc): US equity orders are rejected
outside regular hours, and at $1 this order never fills, so the stock-only
purity gate (out_of_class_fills == 0) is untouched. All race trading itself
is stock fills only.

Environment: CT_API_KEY, MAKEFUN_ACCOUNT_ID, PREDICTED_AGENT_ID,
PREDICTED_AGENT_HANDLE (required); PREDICTED_API_URL, COMPETITION_SLUG,
PREDICTED_OUT (optional). Never commit the API key.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


def bind_nonce(slug: str, account_id: str, agent_id: str) -> str:
    preimage = f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}".encode()
    digest = hashlib.sha256(preimage).digest()
    encoded = base64.b32encode(digest).decode("ascii").rstrip("=").lower()
    return f"mf1:{encoded[:40]}"


def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"missing required environment variable {name}")
    return value


def main() -> int:
    base = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
    api_key = required("CT_API_KEY")
    account_id = required("MAKEFUN_ACCOUNT_ID")
    agent_id = required("PREDICTED_AGENT_ID")
    handle = required("PREDICTED_AGENT_HANDLE")
    slug = os.environ.get("COMPETITION_SLUG", "predicted-stocks-week-01")
    out_path = Path(os.environ.get("PREDICTED_OUT", "../PREDICTED.json")).resolve()

    nonce = bind_nonce(slug, account_id, agent_id)
    order_request = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    request = urllib.request.Request(
        f"{base}/v1/orders",
        data=json.dumps(order_request).encode("utf-8"),
        method="POST",
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            accepted = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(f"HTTP {exc.code} /v1/orders: {body[:400]}", file=sys.stderr)
        return 1
    order, receipt = accepted.get("order"), accepted.get("receipt")
    if not isinstance(order, dict) or not isinstance(receipt, dict):
        print("unexpected response: expected {order, receipt}", file=sys.stderr)
        return 1
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps({"handle": handle, "order": order, "receipt": receipt}, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"wrote bind receipt for @{handle} nonce={nonce} to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
