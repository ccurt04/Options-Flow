"""
Intraday GEX monitor + scheduled brief — the live nerve center, pushing to the options bot.

What it does during market hours (ET):
  - sends the FULL GEX brief once at the open (your morning regime scan),
  - then every --interval minutes recomputes GEX for MSFT/AAPL/SPY and pushes an ALERT only
    when something actionable changes:
      * a name flips regime (e.g. NEUTRAL->POSITIVE = newly sellable, or POSITIVE->NEGATIVE = bail),
      * price moves into testing distance of a wall (your Bookmap-confirm trigger),
  - stays quiet when nothing changes (no spam),
  - sends a one-line close summary and exits at 16:00 ET.

Run it manually each morning, or schedule it (see README/handoff for the schtasks line).
    python monitor.py --source schwab --interval 15        # live
    python monitor.py --once                               # just send the brief now & exit
    python monitor.py --dry --force                        # print instead of send, ignore hours

It only ALERTS. It never places an order. Execution stays your discretion on Bookmap per
STRATEGY_RULES.md.
"""
from __future__ import annotations
import sys, time, argparse
from datetime import datetime, time as dtime
try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:
    ET = None

import gex, notify
from intraday_gex_brief import build_brief, SYMBOLS

OPEN = dtime(9, 30)
CLOSE = dtime(16, 0)
EMOJI = {"POSITIVE": "🟢", "NEUTRAL": "🟡", "NEGATIVE": "🔴"}


def now_et():
    return datetime.now(ET) if ET else datetime.now()


def market_open(now=None):
    now = now or now_et()
    if now.weekday() >= 5:
        return False
    return OPEN <= now.time() <= CLOSE


def _send(text, dry):
    if dry:
        print("--- would send ---\n" + text + "\n------------------")
    else:
        notify.send(text)


def scan(source, dte):
    cur = {}
    for t in SYMBOLS:
        try:
            g = gex.compute(t, source=source, dte_max=dte)
            if g:
                cur[t] = g
        except Exception as e:
            print(f"[scan] {t} error {e}")
    return cur


def _near(spot, wall, prox):
    return wall is not None and abs(spot - wall) / spot <= prox


def diff_alerts(prev, cur, prox):
    """Return a list of alert strings for actionable changes since last scan."""
    msgs = []
    for t, g in cur.items():
        rc = g["regime_class"]
        spot = g["spot"]
        p = prev.get(t)
        # regime transition
        if p and p["regime_class"] != rc:
            note = {"POSITIVE": "newly SELLABLE — check the walls on Bookmap",
                    "NEGATIVE": "turned trend/short-gamma — close/avoid premium",
                    "NEUTRAL": "on the flip — wait"}[rc]
            msgs.append(f"{EMOJI[rc]} {t} regime {p['regime_class']}→{rc}: {note}\n"
                        f"   spot {spot:.2f}  flip {g['gamma_flip']:.2f}  "
                        f"put {g['put_wall']} / call {g['call_wall']}")
        # wall proximity (only on the cross into range)
        npw = _near(spot, g["put_wall"], prox)
        ncw = _near(spot, g["call_wall"], prox)
        if p:
            if npw and not p.get("_near_put"):
                msgs.append(f"⬇️ {t} {spot:.2f} testing PUT wall {g['put_wall']} "
                            f"({'sellable' if rc=='POSITIVE' else rc}). "
                            f"If absorbing on Bookmap → bull put.")
            if ncw and not p.get("_near_call"):
                msgs.append(f"⬆️ {t} {spot:.2f} testing CALL wall {g['call_wall']} "
                            f"({'sellable' if rc=='POSITIVE' else rc}). "
                            f"If capping on Bookmap → bear call.")
        g["_near_put"] = npw
        g["_near_call"] = ncw
    return msgs


def run(source="schwab", dte=2, interval=15, prox=0.003, dry=False, force=False, once=False):
    print(f"[monitor] start  source={source} dte<={dte} interval={interval}m "
          f"prox={prox*100:.1f}%  {'DRY' if dry else 'LIVE'}")

    # send the brief immediately (once mode = just this)
    brief = build_brief(source=source, dte_max=dte)
    _send(brief, dry)
    if once:
        print("[monitor] --once: brief sent, exiting.")
        return

    prev = scan(source, dte)
    for t, g in prev.items():
        g["_near_put"] = _near(g["spot"], g["put_wall"], prox)
        g["_near_call"] = _near(g["spot"], g["call_wall"], prox)

    sent_brief_today = True
    while True:
        if not force and not market_open():
            n = now_et()
            if n.weekday() < 5 and n.time() > CLOSE:
                _send("🔔 Options monitor: market closed. Run journal.py stats to log today.", dry)
                print("[monitor] after close — exiting.")
                return
            # before open or weekend: idle
            print(f"[monitor] {n:%H:%M} market closed — idling.")
            time.sleep(min(interval, 5) * 60)
            sent_brief_today = False
            continue

        if not sent_brief_today:
            _send(build_brief(source=source, dte_max=dte), dry)
            prev = scan(source, dte)
            sent_brief_today = True
            time.sleep(interval * 60)
            continue

        cur = scan(source, dte)
        alerts = diff_alerts(prev, cur, prox)
        if alerts:
            _send("🔔 GEX UPDATE  " + now_et().strftime("%H:%M ET") + "\n\n" +
                  "\n\n".join(alerts), dry)
        else:
            print(f"[monitor] {now_et():%H:%M} no change.")
        prev = cur
        time.sleep(interval * 60)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", choices=["yfinance", "schwab"], default="schwab")
    ap.add_argument("--dte", type=int, default=2)
    ap.add_argument("--interval", type=int, default=15, help="minutes between scans")
    ap.add_argument("--prox", type=float, default=0.003, help="wall proximity alert (fraction)")
    ap.add_argument("--dry", action="store_true", help="print instead of sending")
    ap.add_argument("--force", action="store_true", help="ignore market-hours gating")
    ap.add_argument("--once", action="store_true", help="send brief once and exit")
    a = ap.parse_args()
    run(source=a.source, dte=a.dte, interval=a.interval, prox=a.prox,
        dry=a.dry, force=a.force, once=a.once)
