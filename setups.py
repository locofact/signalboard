"""트레이딩 기법(셋업) 감지와 매매 시뮬레이션.

널리 알려진 매매 방식을 코드로 옮긴 단순화 버전입니다. 원래 트레이더의
판단(시장 상황, 분봉 진입, 분할 매도 등)은 들어 있지 않습니다.

모든 감지 함수는 i번째 날까지의 데이터만 보고 손절 가격을 돌려줍니다(없으면 None).
매수는 신호 다음 날 시가입니다.
"""

from indicators import sma

WARMUP = 130
PIVOT = 3  # 앞뒤 3일보다 높은/낮은 날을 고점/저점으로 봅니다
MAX_RISK = 0.15  # 손절까지 15%보다 멀면 거래하지 않습니다


def prepare(b):
    """b: dates, open, high, low, close, volume 리스트를 가진 dict"""
    h, l, n = b["high"], b["low"], len(b["close"])
    p = dict(b)
    p["s20"], p["s50"], p["v20"] = sma(b["close"], 20), sma(b["close"], 50), sma(b["volume"], 20)
    p["ph"] = [j for j in range(PIVOT, n - PIVOT) if h[j] == max(h[j - PIVOT:j + PIVOT + 1])]
    p["pl"] = [j for j in range(PIVOT, n - PIVOT) if l[j] == min(l[j - PIVOT:j + PIVOT + 1])]
    p["at"] = {d: i for i, d in enumerate(b["dates"])}
    return p


def _vol(p, i):
    base = p["v20"][i - 1]
    return p["volume"][i] / base if base else 0


def _recent(pivots, i, back):
    """i일 시점에 이미 확정된(3일이 지난) 고점/저점만 고릅니다."""
    out = []
    for j in reversed(_upto(pivots, i - PIVOT)):
        if j < i - back:
            break
        out.append(j)
    return out[::-1]


def _upto(pivots, last):
    lo, hi = 0, len(pivots)
    while lo < hi:
        mid = (lo + hi) // 2
        if pivots[mid] <= last:
            lo = mid + 1
        else:
            hi = mid
    return pivots[max(0, lo - 60):lo]


def _line(xs, ys):
    n, mx, my = len(xs), sum(xs) / len(xs), sum(ys) / len(ys)
    k = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
    return k, my - k * mx


def momentum_breakout(p, i):
    """쿨라매기식 돌파: 30% 이상 급등 → 10일간 좁은 횡보(저점 상승) → 거래량 실린 돌파. 손절은 당일 저가."""
    h, l, c = p["high"], p["low"], p["close"]
    if not c[i] > max(h[i - 10:i]) or _vol(p, i) < 1.5:
        return None
    if not (c[i] > p["s20"][i] > p["s50"][i]):
        return None
    low, run = l[i - 60], 0
    for j in range(i - 60, i - 5):
        low = min(low, l[j])
        run = max(run, h[j] / low - 1)
    top, bot = max(h[i - 10:i]), min(l[i - 10:i])
    if run < 0.30 or top / bot - 1 > 0.15 or min(l[i - 5:i]) <= min(l[i - 10:i - 5]):
        return None
    return l[i]


def episodic_pivot(p, i):
    """쿨라매기식 갭 상승: 10% 이상 갭, 거래량 3배, 시가 위 마감. 손절은 당일 저가."""
    o, c = p["open"], p["close"]
    if o[i] / c[i - 1] - 1 >= 0.10 and c[i] >= o[i] and _vol(p, i) >= 3:
        return p["low"][i]
    return None


def triangle(p, i):
    """삼각수렴 돌파: 고점은 낮아지고 저점은 높아지며 폭이 좁아지다가 윗선을 돌파. 손절은 아랫선."""
    c = p["close"]
    if c[i] <= c[i - 1] or _vol(p, i) < 1.2:
        return None
    hs, ls = _recent(p["ph"], i, 50), _recent(p["pl"], i, 50)
    if len(hs) < 2 or len(ls) < 2:
        return None
    ku, bu = _line(hs, [p["high"][j] for j in hs])
    kl, bl = _line(ls, [p["low"][j] for j in ls])
    start = min(hs[0], ls[0])
    w0, w1 = (ku - kl) * start + bu - bl, (ku - kl) * i + bu - bl
    if ku > 0 or kl < 0 or i - start < 20 or w1 <= 0 or w1 > 0.6 * w0:
        return None
    if c[i] > ku * i + bu and c[i - 1] <= ku * (i - 1) + bu:
        return kl * i + bl
    return None


def _level(prices, tol=0.02):
    """2% 안에 두 번 이상 닿은 가격대. 가장 최근 것부터 찾습니다."""
    for a in range(len(prices) - 1, 0, -1):
        near = [x for x in prices[:a] if abs(x / prices[a] - 1) <= tol]
        if near:
            return near + [prices[a]]
    return None


def support_candle(p, i):
    """지지선 반전 캔들: 두 번 이상 지지된 가격대에서 망치형 또는 상승 장악형. 손절은 캔들 저가 아래."""
    o, h, l, c = p["open"], p["high"], p["low"], p["close"]
    if c[i - 1] >= c[i - 6]:
        return None
    body, rng = abs(c[i] - o[i]), h[i] - l[i]
    if rng <= 0:
        return None
    hammer = min(o[i], c[i]) - l[i] >= 2 * body and h[i] - max(o[i], c[i]) <= max(body, 0.1 * rng) and c[i] >= l[i] + rng * 2 / 3
    engulf = c[i - 1] < o[i - 1] and c[i] > o[i] and o[i] <= c[i - 1] and c[i] >= o[i - 1]
    if not (hammer or engulf):
        return None
    lv = _level([p["low"][j] for j in _recent(p["pl"], i, 120)])
    low = min(l[i], l[i - 1])
    if not lv:
        return None
    level = sum(lv) / len(lv)
    return low * 0.995 if abs(low / level - 1) <= 0.02 and c[i] > level else None


def resistance_breakout(p, i):
    """저항선 돌파: 두 번 이상 막힌 가격대를 거래량과 함께 넘어섬. 손절은 저항선 3% 아래."""
    c = p["close"]
    if c[i] <= c[i - 1] or _vol(p, i) < 1.5:
        return None
    lv = _level([p["high"][j] for j in _recent(p["ph"], i, 120)])
    if lv and c[i - 1] <= max(lv) < c[i]:
        return max(lv) * 0.97
    return None


# 이름: (감지 함수, 청산 방식). trail = 종가가 20일선 아래로 내려가면 매도, target = 손실폭의 2배 이익 또는 20일
SETUPS = {
    "momentum": (momentum_breakout, "trail"),
    "gap": (episodic_pivot, "trail"),
    "triangle": (triangle, "trail"),
    "support": (support_candle, "target"),
    "resistance": (resistance_breakout, "trail"),
}


def simulate(p, i, stop, how):
    """신호일 i 다음 날 시가에 매수. (청산일 번호, 청산 가격) 또는 아직 안 끝났으면 None.
    거래하지 않는 경우(시가가 이미 손절 아래이거나 너무 멂)는 False."""
    o, h, l, c = p["open"], p["high"], p["low"], p["close"]
    e = i + 1
    if e >= len(c):
        return None
    entry = o[e]
    if stop >= entry or 1 - stop / entry > MAX_RISK:
        return False
    target = entry + 2 * (entry - stop)
    for j in range(e, len(c)):
        # 같은 날 손절과 목표에 모두 닿으면 불리한 쪽(손절)으로 봅니다
        if l[j] <= stop:
            return j, min(stop, o[j])
        if how == "target":
            if h[j] >= target:
                return j, max(target, o[j])
            if j - e >= 19:
                return j, c[j]
        elif c[j] < p["s20"][j] or j - e >= 59:
            return j, c[j]
    return None


def trades(p, name):
    """한 종목의 과거 거래 목록: (신호일, 매수일, 청산일, 매수가, 청산가). 보유 중에는 새로 사지 않습니다."""
    find, how = SETUPS[name]
    out, i = [], WARMUP
    while i < len(p["close"]) - 1:
        stop = find(p, i)
        if stop is not None:
            r = simulate(p, i, stop, how)
            if r is None:
                break
            if r:
                out.append((i, i + 1, r[0], p["open"][i + 1], r[1]))
                i = r[0]
                continue
        i += 1
    return out
