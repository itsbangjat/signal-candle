"""Kaji signal Gold, Bitcoin dan Oil, kemudian simpan ke data/journal.json."""
import json
import os
import urllib.request
from pathlib import Path
import pandas as pd
import yfinance as yf

MARKETS = {"Gold": "GC=F", "Bitcoin": "BTC-USD", "Oil": "CL=F"}
# timeframe: (timeframe besar, jam)
TFS = {"30m": ("4h", .5), "1h": ("4h", 1), "4h": ("1d", 4)}
HOURS = {"30m": .5, "1h": 1, "4h": 4, "1d": 24}
# mod: (skor minimum, gandaan ATR, nisbah TP:SL)
MODES = {"low": (5, 2, 1.5), "mid": (4, 1.5, 2), "high": (3, 1.2, 2.5), "scalp": (3, .8, 1.2)}
FEE = .002
FILE = Path(__file__).resolve().parents[1] / "data" / "journal.json"


def load(ticker, tf):
    interval, period = {"30m": ("30m", "60d"), "1h": ("1h", "730d"),
                        "4h": ("1h", "730d"), "1d": ("1d", "5y")}[tf]
    d = yf.Ticker(ticker).history(period=period, interval=interval)
    d = d[["Open", "High", "Low", "Close", "Volume"]].dropna()
    d.index = d.index.tz_convert("UTC")
    if tf == "4h":
        d = d.resample("4h").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna()
    d["end"] = d.index + pd.Timedelta(hours=HOURS[tf])
    return d[d.end <= pd.Timestamp.now("UTC")].tail(1000)  # candle tutup sahaja


def indicators(d):
    c = d.Close
    ema = lambda s, n: s.ewm(span=n, adjust=False).mean()
    diff = c.diff().fillna(0)
    up, down = ema(diff.clip(lower=0), 27), ema((-diff).clip(lower=0), 27)
    macd = ema(c, 12) - ema(c, 26)
    tr = pd.concat([d.High - d.Low, (d.High - c.shift()).abs(), (d.Low - c.shift()).abs()], axis=1).max(axis=1)
    return d.assign(e20=ema(c, 20), e50=ema(c, 50), e200=ema(c, 200),
                    rsi=100 * up / (up + down).replace(0, 1), hist=macd - ema(macd, 9), atr=ema(tr, 27))


def pattern(o, p, k):
    mid = (o.Open + o.Close) / 2
    small = abs(p.Close - p.Open) < abs(o.Close - o.Open) * .4
    three = (o, p, k)
    if o.Close < o.Open and small and k.Close > k.Open and k.Close > mid:
        return 1
    if o.Close > o.Open and small and k.Close < k.Open and k.Close < mid:
        return -1
    if all(c.Close > c.Open for c in three) and o.Close < p.Close < k.Close:
        return 1
    if all(c.Close < c.Open for c in three) and o.Close > p.Close > k.Close:
        return -1
    body, rng = abs(k.Close - k.Open), k.High - k.Low or 1e-9
    low, high = min(k.Open, k.Close) - k.Low, k.High - max(k.Open, k.Close)
    if k.Close > k.Open and p.Close < p.Open and k.Close >= p.Open and k.Open <= p.Close:
        return 1
    if k.Close < k.Open and p.Close > p.Open and k.Close <= p.Open and k.Open >= p.Close:
        return -1
    if low > body * 2 and high < rng * .25:
        return 1
    if high > body * 2 and low < rng * .25:
        return -1
    return 0


def analyse(rows, i, big, mode, stats=None):
    need, mult, rr = MODES[mode]
    k, p, prev = rows[i], rows[i - 1], rows[i - 20:i]
    htf = 1 if big.Close > big.e50 else -1
    checks = [
        1 if k.e20 > k.e50 and k.Close > k.e200 else -1 if k.e20 < k.e50 and k.Close < k.e200 else 0,
        htf,
        pattern(rows[i - 2], p, k),
        1 if 50 < k.rsi < 70 else -1 if 30 < k.rsi < 50 else 0,
        1 if k.hist > p.hist else -1,
        1 if k.Close > max(r.High for r in prev) else -1 if k.Close < min(r.Low for r in prev) else 0,
    ]
    raw = list(checks)
    for q, (n, w) in enumerate(stats or []):
        if q != 1 and n >= 30 and w / n < .48:  # strategi lemah diketepikan
            checks[q] = 0
    buy, sell = checks.count(1), checks.count(-1)
    side = 1 if buy >= need and buy > sell and htf == 1 else -1 if sell >= need and sell > buy and htf == -1 else 0
    shock = any(r.High - r.Low > rows[i - 3].atr * 2.5 for r in rows[i - 2:i + 1])
    thin = k.Volume < sum(r.Volume for r in prev) / 20 * .8
    if shock or thin:
        side = 0
    near, base, e = rows[i - 9:i + 1], k.atr * mult, k.Close
    swing = e - min(r.Low for r in near) if side > 0 else max(r.High for r in near) - e
    risk = min(max(swing + k.atr * .2, base), base * 2)
    levels = dict(entry=e, golden=e - side * risk * .5, sl=e - side * risk,
                  tp1=e + side * risk * rr * .5, tp2=e + side * risk * rr, tp3=e + side * risk * rr * 1.5)
    return side, max(buy, sell), levels, raw


def outcome(c, t):
    """None = belum selesai. TP dan SL dalam candle sama dikira SL."""
    buy = t["side"] > 0
    if (c.Low <= t["sl"]) if buy else (c.High >= t["sl"]):
        return "SL"
    if (c.High >= t["tp2"]) if buy else (c.Low <= t["tp2"]):
        return "TP"
    return None


def backtest(rows, big, mode):
    n, total, trade, j = 0, 0.0, None, 0
    votes, stats = {}, [[0, 0] for _ in range(6)]
    for i in range(200, len(rows)):
        c = rows[i]
        while j + 1 < len(big) and big[j + 1].end <= c.end:
            j += 1
        for q, v in enumerate(votes.get(i - 5, [])):  # belajar daripada undian lalu
            if v:
                stats[q][0] += 1
                stats[q][1] += v * (c.Close - rows[i - 5].Close) > 0
        now = analyse(rows, i, big[j], mode, stats) if big[j].end <= c.end else None
        if now:
            votes[i] = now[3]
        if trade:
            result = outcome(c, trade)
            if result:
                e, risk = trade["entry"], abs(trade["entry"] - trade["sl"])
                gain = abs(trade["tp2"] - e) / risk if result == "TP" else -1
                total += gain - abs(e) * FEE / risk
                n, trade = n + 1, None
            continue
        if now and now[0]:
            trade = {"side": now[0], **now[2]}
    return n, total / n if n else 0, stats


def main():
    log = json.loads(FILE.read_text()) if FILE.exists() else []
    ok, changed = 0, []
    for name, ticker in MARKETS.items():
        for tf, (higher, _) in TFS.items():
            try:
                rows = list(indicators(load(ticker, tf)).itertuples())
                big = list(indicators(load(ticker, higher)).itertuples())
                if len(rows) < 220 or len(big) < 60:
                    raise ValueError("data tidak cukup")
            except Exception as err:
                print(name, tf, "gagal:", err)
                continue
            ok += 1
            for r in log:  # kemas kini hasil signal terbuka
                if r["market"] == name and r["tf"] == tf and r["side"] and not r["result"] \
                        and rows[0].Index.timestamp() <= r["time"]:
                    for c in rows:
                        if c.Index.timestamp() > r["time"] and outcome(c, r):
                            r["result"] = outcome(c, r)
                            changed.append(r)
                            break
            i = len(rows) - 1
            time = int(rows[i].Index.timestamp())
            for mode in MODES:
                key = f"{name}-{tf}-{mode}-{time}"
                if any(r["id"] == key for r in log):
                    continue
                n, avg, stats = backtest(rows, big, mode)
                side, score, levels, _ = analyse(rows, i, big[-1], mode, stats)
                if n < 15 or avg <= 0:  # tapisan keyakinan
                    side = 0
                changed.append(rec := dict(id=key, time=time, market=name, tf=tf, mode=mode, side=side,
                                   signal={1: "BUY", -1: "SELL", 0: "WAIT"}[side], score=score,
                                   trades=n, avg_r=round(avg, 2), result=None,
                                   **{k: round(float(v), 2) for k, v in levels.items()}))
                log.insert(0, rec)
    if not ok:
        raise SystemExit("Semua data gagal dimuat")
    FILE.write_text(json.dumps(log[:2000], indent=1))
    send(changed)


def send(records):
    """Hantar kajian ke database Netlify."""
    url = os.environ.get("SITE_URL", "").rstrip("/")
    if not url:
        return
    rows = [dict(id=r["id"], t=r["time"], sym=r["market"], tf=r["tf"], mode=r["mode"], signal=r["signal"],
                 e=r["entry"], sl=r["sl"], tp=r["tp2"], result=r["result"]) for r in records]
    for i in range(0, len(rows), 50):
        req = urllib.request.Request(url + "/api/journal", json.dumps(rows[i:i + 50]).encode(),
                                     {"Content-Type": "application/json", "User-Agent": "signal-bot"})
        urllib.request.urlopen(req, timeout=30)


if __name__ == "__main__":
    main()
