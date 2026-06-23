"""
NQ GEX levels + net-gamma analysis, on demand and labeled.

WHAT IT DOES
  1. Pulls the QQQ option chain (the dominant Nasdaq-100 dealer-gamma pool).
  2. Computes per-strike dealer gamma$, the gamma flip, and the call/put walls (gex.py).
  3. SCALES every level onto the live NQ futures price via the NQ/QQQ price ratio.
  4. Prints a NET GAMMA ANALYSIS (regime, net GEX, IV vs realized, 30D IV range, regime
     alignment) + NET GEX DISTRIBUTION (put/call ratio, call resistance, put support,
     0DTE walls, high-vol level, critical findings) + the top-N labeled levels to plot.

  Day-over-day net OI change and the 30D IV range come from our OWN snapshot history in
  gex_snapshots/ (each run saves per-strike OI + ATM IV; later runs diff against it).
  No third-party feed — FlashAlpha's free tier paywalls QQQ/NDX/NQ.

  WHY QQQ, NOT NQ: futures-option chains aren't served by Schwab/yfinance, and the gamma
  that pins the Nasdaq complex lives in QQQ/NDX options. NQ price ~= QQQ price x ratio;
  the live ratio absorbs the index scale + futures basis automatically.

DATA SOURCE
  --source schwab    broker-grade greeks (run `python schwab_auth.py login` once/weekly)
  --source yfinance  free EOD-ish fallback (used automatically if Schwab isn't authed)

USAGE
  python nq_levels.py                 # full analysis + top 10 levels (auto source)
  python nq_levels.py --n 8 --dte 5 --source schwab
  python nq_levels.py --json          # machine-readable blob (used by the skill/visual)
"""
from __future__ import annotations
import argparse, sys, json, math
from pathlib import Path
from datetime import date, datetime, timedelta
import bs, gex, config

R = config.RISK_FREE
MULT = 100
PROXY = "QQQ"          # Nasdaq-100 gamma proxy; scaled to NQ below
FUTURE = "NQ=F"        # for the live scaling ratio + realized vol
SNAP_DIR = Path(__file__).parent / "gex_snapshots"   # local OI/IV history


def _nq_last():
    import yfinance as yf
    tk = yf.Ticker(FUTURE)
    fi = getattr(tk, "fast_info", None)
    px = (fi.get("last_price") or fi.get("lastPrice")) if fi else None
    if not px:
        px = float(tk.history(period="1d")["Close"].iloc[-1])
    return float(px)


def _hv30():
    """Annualized 30-trading-day realized vol of NQ, for IV-vs-realized context."""
    try:
        import yfinance as yf
        c = yf.Ticker(FUTURE).history(period="3mo")["Close"].dropna()
        if len(c) < 32:
            return None
        rets = (c / c.shift(1)).apply(lambda x: math.log(x) if x > 0 else 0).dropna()
        sd = rets.tail(30).std()
        return float(sd * math.sqrt(252))
    except Exception:
        return None


def _profile(spot, chain, q):
    """Per-strike NET dealer gamma$ (call gamma +, put gamma -)."""
    prof = []
    for K, d, civ, coi, piv, poi in chain:
        T = d / 365.0
        cg = bs.gamma(spot, K, T, R, civ, q) * coi * MULT * spot * spot * 0.01 if civ > 0 and coi > 0 else 0.0
        pg = bs.gamma(spot, K, T, R, piv, q) * poi * MULT * spot * spot * 0.01 if piv > 0 and poi > 0 else 0.0
        prof.append((K, cg - pg, coi, poi))
    return prof


def _atm_iv(spot, chain, band=0.03):
    ivs = []
    for K, d, civ, coi, piv, poi in chain:
        if abs(K / spot - 1) <= band:
            if civ > 0:
                ivs.append(civ)
            if piv > 0:
                ivs.append(piv)
    return (sum(ivs) / len(ivs)) if ivs else None


def _pc_ratio(chain):
    tc = sum(coi for _K, _d, _civ, coi, _piv, _poi in chain)
    tp = sum(poi for _K, _d, _civ, _coi, _piv, poi in chain)
    return (tp / tc) if tc else None


def _save_snapshot(spot, prof, atm_iv, source):
    SNAP_DIR.mkdir(exist_ok=True)
    rec = {"ts": datetime.now().isoformat(timespec="seconds"), "date": date.today().isoformat(),
           "source": source, "spot": spot, "atm_iv": atm_iv,
           "strikes": {f"{K:.2f}": {"coi": coi, "poi": poi} for K, _net, coi, poi in prof}}
    (SNAP_DIR / f"{PROXY}_{datetime.now():%Y%m%d_%H%M%S}.json").write_text(json.dumps(rec))


def _prior_oi(today_date):
    """Most recent snapshot from an EARLIER day -> {K: {coi,poi}}, prior_date."""
    if not SNAP_DIR.exists():
        return {}, None
    for f in sorted(SNAP_DIR.glob(f"{PROXY}_*.json"), reverse=True):
        try:
            rec = json.loads(f.read_text())
        except Exception:
            continue
        if rec.get("date") and rec["date"] < today_date:
            return {float(k): v for k, v in rec.get("strikes", {}).items()}, rec.get("date")
    return {}, None


def _iv_range(days=30):
    """(lo, hi, n) of stored ATM IV over the last `days` calendar days."""
    if not SNAP_DIR.exists():
        return None, None, 0
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    ivs = []
    for f in SNAP_DIR.glob(f"{PROXY}_*.json"):
        try:
            rec = json.loads(f.read_text())
        except Exception:
            continue
        if rec.get("date", "") >= cutoff and rec.get("atm_iv"):
            ivs.append(rec["atm_iv"])
    if not ivs:
        return None, None, 0
    return min(ivs), max(ivs), len(ivs)


def _label(K, net, spot, call_wall, put_wall):
    if call_wall is not None and abs(K - call_wall) < 1e-6:
        return "CALL WALL - major resistance / upside magnet"
    if put_wall is not None and abs(K - put_wall) < 1e-6:
        return "PUT WALL - major support / downside magnet"
    if net >= 0 and K >= spot:
        return "Resistance / pin (+GEX above spot)"
    if net >= 0 and K < spot:
        return "Support / pin (+GEX below spot)"
    if net < 0 and K >= spot:
        return "Accel-up zone (short gamma above)"
    return "Accel-down zone (short gamma below)"


def _zerodte(source, ratio):
    """0DTE (today's expiry only) call resistance / put support, scaled to NQ."""
    try:
        r = gex.compute(PROXY, source=source, dte_max=0)
    except Exception:
        return None
    if not r:
        return None
    return {
        "call_resist_nq": (r["call_wall"] * ratio) if r["call_wall"] else None,
        "put_support_nq": (r["put_wall"] * ratio) if r["put_wall"] else None,
        "call_resist_k": r["call_wall"], "put_support_k": r["put_wall"],
        "net_gex": r["net_gex"], "regime": r["regime_class"],
    }


def _alignment(net_gex, regime_class, nq, flip_nq):
    above = (flip_nq is not None and nq > flip_nq)
    pos = net_gex > 0
    if regime_class == "NEUTRAL":
        return ("TRANSITION", "Spot sits on the gamma flip — the positive/negative regime "
                "isn't decided yet. Expect chop; wait for a decisive break of the flip "
                "before trusting either bias.")
    if pos and above:
        return ("ALIGNED (positive)", "Net GEX positive AND spot above the flip — both agree "
                "on a long-gamma, vol-suppressed regime. Expected: mean-reversion, pinning "
                "toward the +GEX cluster, dips bought. Fade extremes toward the walls.")
    if (not pos) and (not above):
        return ("ALIGNED (negative)", "Net GEX negative AND spot below the flip — both agree "
                "on a short-gamma regime. Expected: trends persist, ranges widen, rallies "
                "sold. Don't fade; trade with direction.")
    return ("CONFLICT", f"Net GEX is {'positive' if pos else 'negative'} but spot is "
            f"{'above' if above else 'below'} the flip — signals disagree. Treat as "
            "transitional and size down until they realign.")


def _findings(out):
    f = []
    nq, flip = out["nq"], out["flip_nq"]
    cw, pw = out["call_resist_nq"], out["put_support_nq"]
    if cw:
        f.append(f"Call wall {cw:.0f} is {cw-nq:+.0f} pts ({(cw/nq-1)*100:+.1f}%) overhead — "
                 "primary upside magnet / resistance.")
    if pw:
        f.append(f"Put wall {pw:.0f} is {pw-nq:+.0f} pts ({(pw/nq-1)*100:+.1f}%) below — "
                 "primary downside magnet / support.")
    if flip:
        d = (nq - flip) / nq * 100
        if abs(d) < 0.2:
            f.append(f"Spot is right on the gamma flip ({flip:.0f}) — chop/transition, low conviction.")
        elif d > 0:
            f.append(f"Spot is {d:.1f}% above the flip ({flip:.0f}) — long-gamma cushion; dips "
                     f"tend to get bought while {flip:.0f} holds.")
        else:
            f.append(f"Spot is {abs(d):.1f}% below the flip ({flip:.0f}) — short-gamma; moves "
                     "amplify and rallies get sold.")
    if out["atm_iv"] and out["hv30"]:
        iv, hv = out["atm_iv"] * 100, out["hv30"] * 100
        rel = ("rich — premium expensive, favors SELLING" if iv > hv * 1.1
               else "cheap — favors BUYING premium" if iv < hv * 0.9 else "fair vs realized")
        f.append(f"ATM IV {iv:.1f}% vs 30D realized {hv:.1f}% -> options are {rel}.")
    if out["pc_ratio"]:
        pc = out["pc_ratio"]
        skew = ("put-heavy / defensive hedging" if pc > 1.2
                else "call-heavy / upside positioning" if pc < 0.8 else "balanced")
        f.append(f"Put/call OI ratio {pc:.2f} — {skew}.")
    z = out["zerodte"]
    if z and z.get("put_support_nq") and z.get("call_resist_nq"):
        f.append(f"0DTE range bracket: support {z['put_support_nq']:.0f} / resistance "
                 f"{z['call_resist_nq']:.0f} — likeliest intraday pin band for today's expiry.")
    return f


def build(source="yfinance", dte=7, n=10):
    r = gex.compute(PROXY, source=source, dte_max=dte)
    if not r:
        return None
    spot, chain, q = r["spot"], r["chain"], r["q"]
    flip, call_wall, put_wall = r["gamma_flip"], r["call_wall"], r["put_wall"]
    prof = _profile(spot, chain, q)
    atm_iv = _atm_iv(spot, chain)
    pc_ratio = _pc_ratio(chain)

    try:
        nq = _nq_last()
        ratio = nq / spot
    except Exception as e:
        print(f"[warn] couldn't fetch {FUTURE} ({e}); showing QQQ-scale levels.")
        nq, ratio = spot, 1.0

    _save_snapshot(spot, prof, atm_iv, source)
    prior, prior_date = _prior_oi(date.today().isoformat())
    dod = {}
    for K, _net, coi, poi in prof:
        if K in prior:
            dod[K] = (coi - prior[K]["coi"]) - (poi - prior[K]["poi"])
    iv_lo, iv_hi, iv_n = _iv_range(30)

    ranked = sorted(prof, key=lambda x: abs(x[1]), reverse=True)
    chosen = {}
    for K, net, coi, poi in ranked:
        if len(chosen) >= n:
            break
        chosen[K] = (net, coi, poi)
    for w in (call_wall, put_wall):
        if w is not None and w not in chosen:
            for K, net, coi, poi in prof:
                if abs(K - w) < 1e-6:
                    chosen[w] = (net, coi, poi)
                    break

    levels = []
    for K, (net, coi, poi) in chosen.items():
        levels.append({"qqq_k": K, "nq": K * ratio, "net": net, "coi": coi, "poi": poi,
                       "label": _label(K, net, spot, call_wall, put_wall), "dod": dod.get(K)})
    levels.sort(key=lambda d: d["nq"], reverse=True)

    out = {
        "date": date.today().isoformat(), "source": source, "dte": dte,
        "spot": spot, "nq": nq, "ratio": ratio,
        "net_gex": r["net_gex"], "net_gex_str": gex._bn(r["net_gex"]),
        "regime_class": r["regime_class"], "regime": r["regime"],
        "flip_qqq": flip, "flip_nq": (flip * ratio if flip else None),
        "call_resist_nq": (call_wall * ratio if call_wall else None),
        "put_support_nq": (put_wall * ratio if put_wall else None),
        "call_resist_k": call_wall, "put_support_k": put_wall,
        "atm_iv": atm_iv, "hv30": _hv30(),
        "iv30_lo": iv_lo, "iv30_hi": iv_hi, "iv30_n": iv_n,
        "pc_ratio": pc_ratio, "zerodte": _zerodte(source, ratio),
        "levels": levels, "dod_on": bool(dod), "prior_date": prior_date,
    }
    out["align_label"], out["align_text"] = _alignment(r["net_gex"], r["regime_class"], nq, out["flip_nq"])
    out["findings"] = _findings(out)
    return out


def _pct(x):
    return f"{x*100:.1f}%" if x is not None else "n/a"


def print_analysis(out):
    print(f"\n=== NQ GEX analysis ===  {out['date']}  "
          f"(QQQ proxy, source={out['source']}, dte<={out['dte']})")

    print("\nNET GAMMA ANALYSIS")
    print(f"  regime        : {out['regime']}")
    print(f"  net GEX       : {out['net_gex_str']} / 1% move")
    print(f"  spot          : NQ {out['nq']:.0f}  (QQQ {out['spot']:.2f}, ratio {out['ratio']:.2f})")
    if out["flip_nq"]:
        d = (out["nq"] - out["flip_nq"]) / out["nq"] * 100
        side = "ABOVE -> long gamma" if d > 0 else "BELOW -> short gamma"
        print(f"  gamma flip    : NQ {out['flip_nq']:.0f}  (spot {abs(d):.1f}% {side})")
    print(f"  ATM IV        : {_pct(out['atm_iv'])}   |   30D realized (NQ): {_pct(out['hv30'])}")
    if out["iv30_n"]:
        print(f"  IV 30D range  : {_pct(out['iv30_lo'])} - {_pct(out['iv30_hi'])}  "
              f"(from {out['iv30_n']} snapshot(s); fills in as history builds)")
    else:
        print("  IV 30D range  : building (needs prior snapshots)")
    print(f"  regime align  : {out['align_label']}")
    print(f"                  {out['align_text']}")

    print("\nNET GEX DISTRIBUTION")
    print(f"  put/call OI ratio     : {out['pc_ratio']:.2f}" if out["pc_ratio"] else "  put/call OI ratio     : n/a")
    print(f"  call resistance (wall): NQ {out['call_resist_nq']:.0f}" if out["call_resist_nq"] else "  call resistance       : none")
    print(f"  put support (wall)    : NQ {out['put_support_nq']:.0f}" if out["put_support_nq"] else "  put support           : none")
    print(f"  high-vol level (flip) : NQ {out['flip_nq']:.0f}  (below = vol expands)" if out["flip_nq"] else "  high-vol level        : n/a")
    z = out["zerodte"]
    if z:
        cr = f"NQ {z['call_resist_nq']:.0f}" if z.get("call_resist_nq") else "none"
        ps = f"NQ {z['put_support_nq']:.0f}" if z.get("put_support_nq") else "none"
        print(f"  0DTE call resistance  : {cr}")
        print(f"  0DTE put support      : {ps}")
    else:
        print("  0DTE                  : no same-day expiry today")
    print("  critical findings:")
    for line in out["findings"]:
        print(f"    - {line}")

    print(f"\nKEY LEVELS (top {len(out['levels'])} — plot these on NQ)")
    dodhdr = f"   dOI vs {out['prior_date']}" if out["dod_on"] else ""
    print(f"  {'#':>2}  {'NQ price':>9}  {PROXY+' K':>7}  {'net GEX':>8}  label{'':>24}{dodhdr}")
    print("  " + "-" * (84 if out["dod_on"] else 76))
    for i, L in enumerate(out["levels"], 1):
        dod = f"  {L['dod']:+,.0f}" if (out["dod_on"] and L["dod"] is not None) else ""
        mark = "  <== spot" if abs(L["nq"] - out["nq"]) < out["nq"] * 0.0015 else ""
        print(f"  {i:>2}  {L['nq']:>9.0f}  {L['qqq_k']:>7.1f}  {gex._bn(L['net']):>8}  {L['label']}{dod}{mark}")
    if not out["dod_on"]:
        print("\n  (day-over-day OI change appears on the next run after an earlier-dated "
              "run; snapshot history builds automatically)")
    print()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", choices=["yfinance", "schwab"], default=None,
                    help="default: schwab if authed, else yfinance")
    ap.add_argument("--dte", type=int, default=7, help="max DTE of expiries to include")
    ap.add_argument("--n", type=int, default=10, help="how many levels to print")
    ap.add_argument("--json", action="store_true", help="emit machine-readable JSON only")
    a = ap.parse_args()

    src = a.source or ("schwab" if config.SCHWAB_TOKENS_FILE.exists() else "yfinance")
    try:
        out = build(source=src, dte=a.dte, n=a.n)
    except Exception as e:
        if src == "schwab":
            print(f"[schwab failed: {e}] falling back to yfinance...", file=sys.stderr)
            out = build(source="yfinance", dte=a.dte, n=a.n)
        else:
            raise
    if not out:
        print("no chain"); sys.exit(1)
    if a.json:
        print(json.dumps(out))
    else:
        print_analysis(out)
