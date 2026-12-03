"""포착 점수 계산과 과거 데이터 검증(백테스트).

점수는 정해진 규칙으로 계산합니다(0~100점). 상승 확률이 아니라
'상승 신호가 몇 가지나 겹쳤는지'를 나타내는 값입니다.

  추세    30점  주가 > 20일선 > 50일선 (20일선 위에만 있으면 15점)
  MACD    30점  최근 5거래일 안에 골든크로스 (양수이면서 커지는 중이면 15점)
  RSI     20점  50~65 (40~50은 10점, 65~70은 10점)
  거래량  20점  오른 날 거래량이 20일 평균의 1.5배 이상 (1.1배 이상은 10점)
"""

from indicators import sma, rsi, macd, last_cross

MIN_SCORE = 60   # 이 점수 이상만 포착 종목으로 봅니다
TOP_N = 6        # 시장별 하루 최대 포착 종목 수
WARMUP = 60      # 지표가 안정되기 전 구간은 검증에서 제외
HORIZONS = (5, 20)


def prepare(d):
    c = d["closes"]
    return {
        "dates": d["dates"], "close": c, "vol": d["volumes"],
        "sma20": sma(c, 20), "sma50": sma(c, 50),
        "rsi": rsi(c), "hist": macd(c)[2], "vol20": sma(d["volumes"], 20),
        "at": {day: i for i, day in enumerate(d["dates"])},
    }


def score(p, i):
    """i번째 날까지의 데이터만 써서 (점수, 이유 목록, 거래량 배수)를 구합니다."""
    c, s20, s50, r, h = p["close"][i], p["sma20"][i], p["sma50"][i], p["rsi"][i], p["hist"][i]
    if i < WARMUP or None in (s20, s50, r, h, p["hist"][i - 1]):
        return 0, [], 0
    pts, why = 0, []

    if c > s20 > s50:
        pts += 30
        why.append("상승 추세")
    elif c > s20:
        pts += 15
        why.append("20일선 위")

    cross = last_cross(p["hist"][: i + 1], 5)
    if cross and cross[0] == "bull":
        pts += 30
        why.append("MACD 골든크로스")
    elif h > 0 and h > p["hist"][i - 1]:
        pts += 15
        why.append("MACD 강세")

    if 50 <= r <= 65:
        pts += 20
        why.append(f"RSI {r:.0f}")
    elif 40 <= r < 50 or 65 < r < 70:
        pts += 10

    # 평균은 당일을 뺀 직전 20일 기준
    base = p["vol20"][i - 1]
    ratio = p["vol"][i] / base if base else 0
    if c > p["close"][i - 1]:
        if ratio >= 1.5:
            pts += 20
            why.append(f"거래량 {ratio:.1f}배")
        elif ratio >= 1.1:
            pts += 10
    return pts, why, ratio


def picks_on(prepared, day):
    """그날의 포착 종목: 점수 높은 순, 같으면 거래량 배수가 큰 순."""
    found = []
    for slug, p in prepared.items():
        i = p["at"].get(day)
        if i is None:
            continue
        pts, why, ratio = score(p, i)
        if pts >= MIN_SCORE:
            found.append({"slug": slug, "i": i, "score": pts, "why": why, "ratio": ratio})
    found.sort(key=lambda x: (-x["score"], -x["ratio"], x["slug"]))
    return found[:TOP_N]


def future_return(p, i, h):
    if i + h >= len(p["close"]):
        return None
    return (p["close"][i + h] / p["close"][i] - 1) * 100


def backtest(prepared, days):
    """같은 규칙을 과거 매일 적용했을 때의 결과.

    비교 기준(base)은 같은 날 전체 종목을 똑같이 샀을 때의 평균 수익률입니다.
    """
    out = {}
    daily = {day: picks_on(prepared, day) for day in days}
    for h in HORIZONS:
        rets, base_sum, used = [], 0.0, []
        for day, picks in daily.items():
            got = [x for x in (future_return(prepared[k["slug"]], k["i"], h) for k in picks) if x is not None]
            if not got:
                continue
            every = [future_return(p, p["at"][day], h) for p in prepared.values() if day in p["at"]]
            every = [x for x in every if x is not None]
            rets += got
            base_sum += sum(every) / len(every) * len(got)
            used.append(day)
        if rets:
            out[h] = {
                "n": len(rets),
                "win": sum(x > 0 for x in rets) / len(rets) * 100,
                "avg": sum(rets) / len(rets),
                "base": base_sum / len(rets),
                "from": min(used), "to": max(used),
            }
    return out


def run(raw):
    """raw: {slug: fetch 결과}. 오늘의 포착 종목, 검증 통계, 5거래일 전 포착 결과."""
    prepared = {slug: prepare(d) for slug, d in raw.items()}
    # 휴장일에 일부 종목만 찍힌 날을 빼기 위해 절반 이상이 거래된 날만 씁니다.
    count = {}
    for p in prepared.values():
        for day in p["at"]:
            count[day] = count.get(day, 0) + 1
    days = sorted(day for day, n in count.items() if n >= len(prepared) / 2)

    past = []
    past_day = days[-6]
    for k in picks_on(prepared, past_day):
        p = prepared[k["slug"]]
        past.append({**k, "entry": p["close"][k["i"]], "now": p["close"][-1],
                     "ret": (p["close"][-1] / p["close"][k["i"]] - 1) * 100})
    return {
        "day": days[-1],
        "picks": picks_on(prepared, days[-1]),
        "stats": backtest(prepared, days[WARMUP:]),
        "past_day": past_day,
        "past": past,
    }
