"""Support and resistance zones from real candle data (public feeds, no account): Bitstamp for crypto,
Yahoo Finance for stocks and indices. A technical calculation, not trading advice."""
import math
import re
import time

import requests

UA = {"User-Agent": "Mozilla/5.0 (Sill desktop assistant)"}
CRYPTO = {"BTC", "ETH", "SOL", "XRP", "LTC", "BCH", "ADA", "DOGE", "LINK", "DOT", "AVAX", "UNI", "AAVE",
          "XLM", "MATIC", "SHIB", "PEPE"}
YAHOO = {"NIFTY": "^NSEI", "NIFTY50": "^NSEI", "NIFTY1!": "^NSEI", "BANKNIFTY": "^NSEBANK",
         "BANKNIFTY1!": "^NSEBANK", "SENSEX": "^BSESN", "INDIAVIX": "^INDIAVIX", "SPX": "^GSPC",
         "SP500": "^GSPC", "ES1!": "ES=F", "NDX": "^NDX", "NASDAQ": "^IXIC", "DJI": "^DJI", "DXY": "DX-Y.NYB",
         "GOLD": "GC=F", "XAUUSD": "GC=F", "SILVER": "SI=F", "CRUDEOIL": "CL=F", "USOIL": "CL=F",
         "VIX": "^VIX"}
NAMES = {"bitcoin": "BTCUSD", "btc": "BTCUSD", "ethereum": "ETHUSD", "eth": "ETHUSD", "solana": "SOLUSD",
         "nifty 50": "NIFTY", "bank nifty": "BANKNIFTY", "s&p 500": "SPX", "tesla": "TSLA", "nvidia": "NVDA",
         "apple": "AAPL", "microsoft": "MSFT", "gold": "GOLD"}
BITSTAMP_STEPS = [60, 180, 300, 900, 1800, 3600, 7200, 14400, 21600, 43200, 86400, 259200]


class MarketError(ValueError):
    pass


def interval_seconds(text: str) -> int:
    """"15", "15m", "1h", "4H", "D", "1d", "W" (TradingView's own way of writing it too) -> seconds."""
    t = (text or "15").strip().lower().replace(" ", "")
    t = {"d": "1d", "w": "1w", "day": "1d", "daily": "1d", "hourly": "1h", "weekly": "1w"}.get(t, t)
    m = re.fullmatch(r"(\d+)(s|m|min|mins|minutes?|h|hr|hours?|d|days?|w|weeks?)?", t)
    if not m:
        raise MarketError(f"I don't understand the timeframe {text!r} (try 15m, 1h, 4h or 1d)")
    n, unit = int(m.group(1)), (m.group(2) or "m")[0]
    return n * {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[unit]


def source_for(symbol: str):
    """("bitstamp", "btcusd") or ("yahoo", "^NSEI") for a TradingView-style symbol."""
    s = NAMES.get(symbol.strip().lower(), symbol).strip().upper()
    exch, _, name = s.rpartition(":")
    name = name.replace("/", "").replace("-", "").replace(" ", "")
    m = re.fullmatch(r"([A-Z]{2,6})(USDT|USDC|USD|EUR|GBP)(\.P|PERP)?", name)
    if m and m.group(1) in CRYPTO:
        quote = "usd" if m.group(2) in ("USDT", "USDC", "USD") else m.group(2).lower()
        return "bitstamp", m.group(1).lower() + quote
    if name in YAHOO:
        return "yahoo", YAHOO[name]
    if exch in ("NSE",):
        return "yahoo", name + ".NS"
    if exch in ("BSE",):
        return "yahoo", name + ".BO"
    if re.fullmatch(r"[A-Z^][A-Z0-9.=^-]{0,14}", name):
        return "yahoo", name
    raise MarketError(f"I don't know where to get prices for {symbol!r}")


def candles(symbol: str, interval: str = "15m", count: int = 400) -> list[tuple]:
    """[(time, open, high, low, close)], oldest first."""
    src, code = source_for(symbol)
    sec = interval_seconds(interval)
    if src == "bitstamp":
        out = _crypto(code, sec, count)
    else:
        if sec <= 300:
            iv, rng = ("5m" if sec >= 300 else "1m"), "5d"
        elif sec <= 1800:
            iv, rng = ("15m" if sec < 1800 else "30m"), "1mo"
        elif sec < 86400:
            iv, rng = "60m", "3mo"
        elif sec < 604800:
            iv, rng = "1d", "2y"
        else:
            iv, rng = "1wk", "10y"
        data = _get(f"https://query1.finance.yahoo.com/v8/finance/chart/{code}", {"interval": iv, "range": rng})
        res = (data.get("chart", {}).get("result") or [None])[0]
        if not res or not res.get("timestamp"):
            raise MarketError(f"no price data for {symbol} ({code})")
        q = res["indicators"]["quote"][0]
        out = [(t, o, h, l, c) for t, o, h, l, c in zip(res["timestamp"], q["open"], q["high"], q["low"], q["close"])
               if None not in (o, h, l, c)]
    if len(out) < 30:
        raise MarketError(f"too little price data for {symbol} ({len(out)} candles)")
    return out[-count:]


def _get(url, params, tries=3):
    for i in range(tries):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=20)
            if r.status_code < 500:
                r.raise_for_status()
                return r.json()
        except requests.RequestException:
            if i == tries - 1:
                raise
        time.sleep(1.5 * (i + 1))
    raise MarketError(f"the price feed {url.split('/')[2]} isn't answering right now")


COINBASE_STEPS = [60, 300, 900, 3600, 21600, 86400]


def _crypto(code: str, sec: int, count: int) -> list[tuple]:
    """Bitstamp (what TradingView's BITSTAMP charts use); Coinbase if Bitstamp is down."""
    try:
        step = max(s for s in BITSTAMP_STEPS if s <= max(sec, 60))
        rows = _get(f"https://www.bitstamp.net/api/v2/ohlc/{code}/", {"step": step, "limit": min(count, 1000)})
        rows = rows.get("data", {}).get("ohlc", [])
        return [(int(x["timestamp"]), float(x["open"]), float(x["high"]), float(x["low"]), float(x["close"]))
                for x in rows]
    except (requests.RequestException, MarketError, ValueError):
        base, quote = code[:-3].upper(), code[-3:].upper()
        step = max(s for s in COINBASE_STEPS if s <= max(sec, 60))
        rows = _get(f"https://api.exchange.coinbase.com/products/{base}-{quote}/candles", {"granularity": step})
        return sorted((int(t), float(o), float(h), float(l), float(c)) for t, l, h, o, c, *_ in rows)


def atr(bars, n=14) -> float:
    trs = [max(h - l, abs(h - bars[i - 1][4]), abs(l - bars[i - 1][4])) for i, (_, _, h, l, _) in enumerate(bars) if i]
    recent = trs[-n * 5:]
    return sum(recent) / len(recent)


def find_levels(bars, per_side: int = 3, k: int = 4) -> dict:
    """Swing highs and lows (a candle higher/lower than the k candles each side) that cluster together
    make a zone; more touches = stronger. Returns the nearest zones below (support) and above
    (resistance) the last price."""
    a = atr(bars)
    price = bars[-1][4]
    pivots = []  # (price, time, "high"/"low")
    for i in range(k, len(bars) - k):
        hi, lo = bars[i][2], bars[i][3]
        if hi >= max(b[2] for b in bars[i - k:i + k + 1]):
            pivots.append((hi, bars[i][0], "high"))
        if lo <= min(b[3] for b in bars[i - k:i + k + 1]):
            pivots.append((lo, bars[i][0], "low"))
    tol = max(0.4 * a, price * 0.0005)
    pivots.sort()
    clusters: list[list] = []
    max_width = 0.9 * a  # a zone wider than this isn't a level any more: start a new one
    for p in pivots:
        if clusters and p[0] - clusters[-1][-1][0] <= tol and p[0] - clusters[-1][0][0] <= max_width:
            clusters[-1].append(p)
        else:
            clusters.append([p])
    zones = []
    for c in clusters:
        lo, hi = min(p[0] for p in c), max(p[0] for p in c)
        if hi - lo < 0.3 * a:  # give single-touch levels a little thickness
            mid = (lo + hi) / 2
            lo, hi = mid - 0.15 * a, mid + 0.15 * a
        zones.append({"low": lo, "high": hi, "touches": len(c), "first": min(p[1] for p in c),
                      "last": max(p[1] for p in c)})
    strong = [z for z in zones if z["touches"] >= 2] or zones
    support = sorted([z for z in strong if (z["low"] + z["high"]) / 2 < price], key=lambda z: -z["high"])[:per_side]
    resist = sorted([z for z in strong if (z["low"] + z["high"]) / 2 >= price], key=lambda z: z["low"])[:per_side]
    # at a new low (or high) there's nothing tested below (above): use the extreme of the period
    if not support:
        lo_bar = min(bars, key=lambda b: b[3])
        support = [{"low": lo_bar[3], "high": lo_bar[3] + 0.3 * a, "touches": 1, "first": lo_bar[0],
                    "last": lo_bar[0], "note": "the period's low"}]
    if not resist:
        hi_bar = max(bars, key=lambda b: b[2])
        resist = [{"low": hi_bar[2] - 0.3 * a, "high": hi_bar[2], "touches": 1, "first": hi_bar[0],
                   "last": hi_bar[0], "note": "the period's high"}]
    for z in support:
        z["kind"] = "support"
    for z in resist:
        z["kind"] = "resistance"
    return {"price": price, "atr": a, "support": support, "resistance": resist,
            "from": bars[0][0], "to": bars[-1][0]}


def fmt(x: float) -> str:
    if 0 < abs(x) < 1:  # small prices (0.06557, 0.0000123) keep 4 significant digits
        return f"{x:.{max(2, 3 - math.floor(math.log10(abs(x))))}f}"
    return f"{x:,.2f}" if x < 100 else f"{x:,.0f}" if x >= 1000 else f"{x:,.1f}"


def describe(symbol: str, interval: str, lv: dict) -> str:
    def zs(zones):
        return "; ".join(f"{fmt(z['low'])}–{fmt(z['high'])} ({z.get('note') or str(z['touches']) + ' touches'})"
                         for z in zones) or "none found"
    span = time.strftime("%d %b %H:%M", time.localtime(lv["from"]))
    return (f"{symbol} {interval}: last price {fmt(lv['price'])}. Resistance (nearest first): {zs(lv['resistance'])}. "
            f"Support (nearest first): {zs(lv['support'])}. From {len(lv.get('bars', [])) or 'recent'} candles "
            f"since {span}. (A technical calculation from swing highs and lows, not trading advice.)")
