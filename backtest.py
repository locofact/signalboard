"""트레이딩 기법 10년 검증. 사이트 자동 갱신과는 별개로 필요할 때만 직접 실행합니다.

실행: python backtest.py   (numpy 필요)
결과: setup_stats.json (첫 화면의 성적표가 이 파일을 읽습니다)

매수는 신호 다음 날 시가, 왕복 비용은 미국 0.1%, 국내 0.3%로 계산합니다.
합격 기준(결과를 보기 전에 정함): 2025년 6월까지 시장 평균 대비 수익의 90% 신뢰구간
하한이 0보다 크고, 2025년 7월 이후에도 시장 평균보다 높을 것.
"""
import sys, os, json, time, pickle, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import numpy as np
from tickers import US_TICKERS, KR_TICKERS
import setups
HERE = os.path.dirname(os.path.abspath(__file__)); PK = os.path.join(HERE, "ohlc_cache.pkl")
SPLIT, COST = "2025-07-01", {"us": 0.1, "kr": 0.3}

def get(sym):
    u = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.request.quote(sym)}?range=10y&interval=1d"
    for a in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as r:
                res = json.load(r)["chart"]["result"][0]
            q, off = res["indicators"]["quote"][0], res["meta"].get("gmtoffset", 0)
            b = {k: [] for k in ("dates", "open", "high", "low", "close", "volume")}
            for ts, o, h, l, c, v, ac in zip(res["timestamp"], q["open"], q["high"], q["low"], q["close"], q["volume"], res["indicators"]["adjclose"][0]["adjclose"]):
                if not (o and h and l and c and ac and v): continue   # skip halted days
                d = datetime.fromtimestamp(ts + off, timezone.utc).strftime("%Y-%m-%d")
                if b["dates"] and b["dates"][-1] == d: continue
                f = ac / c
                for k, x in zip(b, (d, o * f, max(h, o, c) * f, min(l, o, c) * f, ac, v)): b[k].append(x)
            return b
        except Exception as e: err = e; time.sleep(2 * (a + 1))
    print("fail", sym, err)

if not os.path.exists(PK):
    D = {}
    for mk, syms in (("us", US_TICKERS), ("kr", [s for s, _ in KR_TICKERS])):
        with ThreadPoolExecutor(6) as ex: D[mk] = {s: b for s, b in zip(syms, ex.map(get, syms)) if b and len(b["close"]) > 200}
    pickle.dump(D, open(PK, "wb"))
D = pickle.load(open(PK, "rb"))

def boot(ex, dates):  # resample whole quarters: trades in the same weeks are not independent
    q = np.array([d[:4] + str((int(d[5:7]) - 1) // 3) for d in dates]); u = np.unique(q)
    S = np.array([ex[q == k].sum() for k in u]); N = np.array([(q == k).sum() for k in u])
    ix = np.random.default_rng(0).integers(0, len(u), (5000, len(u)))
    return np.percentile(S[ix].sum(1) / N[ix].sum(1), [5, 95])

OUT = {}
for mk, stocks in D.items():
    OUT[mk] = {}
    P = {s: setups.prepare(b) for s, b in stocks.items()}
    # equal-weight index of all tracked stocks: overnight (close->open) and intraday (open->close) parts
    on, day = {}, {}
    for p in P.values():
        for i in range(1, len(p["close"])):
            d = p["dates"][i]
            on.setdefault(d, []).append(p["open"][i] / p["close"][i - 1]); day.setdefault(d, []).append(p["close"][i] / p["open"][i])
    days = sorted(d for d in on if len(on[d]) > .4 * max(map(len, on.values()))); lvl, O, C = 1.0, {}, {}
    for d in days:
        O[d] = lvl * np.mean(on[d]); C[d] = O[d] * np.mean(day[d]); lvl = C[d]
    # lookahead check: signals must be identical when the future is cut off
    s0 = next(iter(P)); cut = len(P[s0]["close"]) - 300
    pc = setups.prepare({k: stocks[s0][k][:cut] for k in stocks[s0]})
    assert all(f(P[s0], i) == f(pc, i) for f, _ in setups.SETUPS.values() for i in range(cut - 400, cut)), "lookahead!"
    for name in setups.SETUPS:
        T = []
        for p in P.values():
            for i, e, x, a, b in setups.trades(p, name):
                de, dx = p["dates"][e], p["dates"][x]
                if de in O and dx in C:
                    r = (b / a - 1) * 100 - COST[mk]
                    T.append((de, r, r - (C[dx] / O[de] - 1) * 100, x - e + 1))
        al = np.array([t[1] for t in T]); st = OUT[mk][name] = {"n": len(T), "win": float(np.mean(al > 0) * 100), "avg": float(al.mean()),
            "from": min(t[0] for t in T), "to": max(t[0] for t in T), "old": None, "new": None, "new_n": 0, "pass": False}
        lo_old = None
        for lab, sel in (("~2025-06", [t for t in T if t[0] < SPLIT]), ("2025-07~", [t for t in T if t[0] >= SPLIT])):
            if len(sel) < 10: print(f"{mk} {name:10s} {lab} n={len(sel)} too few"); continue
            r, ex = np.array([t[1] for t in sel]), np.array([t[2] for t in sel]); lo, hi = boot(ex, [t[0] for t in sel])
            if lab[0] == "~": st["old"], lo_old = float(ex.mean()), lo
            else: st["new"], st["new_n"] = float(ex.mean()), len(sel)
            print(f"{mk} {name:10s} {lab} n={len(sel):4d} win={np.mean(r>0)*100:3.0f}% avg={r.mean():+.2f}% (win {r[r>0].mean():+.1f} / loss {r[r<=0].mean():+.1f}) hold={np.mean([t[3] for t in sel]):4.1f}d excess={ex.mean():+.2f}%p CI[{lo:+.2f},{hi:+.2f}]")

        st["pass"] = bool(lo_old is not None and lo_old > 0 and st["new"] is not None and st["new"] > 0)
json.dump(OUT, open(os.path.join(HERE, "setup_stats.json"), "w"), indent=1)
