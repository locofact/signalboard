"""주식 시그널 사이트 생성기 (시제품).

장 마감 데이터를 받아 RSI, MACD, 이동평균을 계산하고
site/ 폴더에 정적 HTML 페이지를 만듭니다.

실행: python generate.py
결과: site/index.html, site/us/..., site/kr/...

주의: 시제품용으로 야후 파이낸스의 공개 차트 데이터를 씁니다.
광고 수익이 나는 공개 사이트에서는 상업용 데이터로 바꿔야 합니다.
"""

import html
import json
import os
import shutil
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta

import setups
from config import SITE_URL, ADSENSE_CLIENT, CONTACT_URL
from indicators import sma, rsi, macd, last_cross, pct
from tickers import US_INDEXES, US_TICKERS, KR_INDEXES, KR_TICKERS

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "site")
SITE_NAME = "SignalBoard"
PAGES = []  # sitemap.xml에 넣을 페이지 경로

# ---------------------------------------------------------------- 데이터


def fetch(symbol):
    url = (
        "https://query1.finance.yahoo.com/v8/finance/chart/"
        f"{urllib.request.quote(symbol)}?range=1y&interval=1d"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        d = None
        for attempt in range(3):  # 일시적 오류나 요청 제한(429)이면 잠깐 쉬고 재시도
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    d = json.load(r)
                break
            except urllib.error.HTTPError as e:
                if e.code == 404 or attempt == 2:
                    raise
                time.sleep(2 * (attempt + 1))
            except (urllib.error.URLError, TimeoutError):
                if attempt == 2:
                    raise
                time.sleep(2 * (attempt + 1))
        res = d["chart"]["result"][0]
        q = res["indicators"]["quote"][0]
        off = res["meta"].get("gmtoffset", 0)
        rows = [
            (ts, c, v)
            for ts, c, v in zip(res["timestamp"], q["close"], q["volume"])
            if c is not None
        ]
        if len(rows) < 60:
            return None
        # 트레이딩 기법 감지용 시가·고가·저가 (거래가 없던 날은 제외)
        bars = {k: [] for k in ("dates", "open", "high", "low", "close", "volume")}
        for ts, o, h, l, c, v in zip(res["timestamp"], q["open"], q["high"], q["low"], q["close"], q["volume"]):
            if o and h and l and c and v:
                day = datetime.fromtimestamp(ts + off, timezone.utc).strftime("%Y-%m-%d")
                for k, x in zip(bars, (day, o, max(h, o, c), min(l, o, c), c, v)):
                    bars[k].append(x)
        return {
            "symbol": symbol,
            "name": res["meta"].get("longName") or res["meta"].get("shortName") or symbol,
            "dates": [
                datetime.fromtimestamp(ts + off, timezone.utc).strftime("%Y-%m-%d")
                for ts, _, _ in rows
            ],
            "closes": [c for _, c, _ in rows],
            "volumes": [v or 0 for _, _, v in rows],
            "bars": bars,
        }
    except Exception as e:  # 네트워크 오류, 상장폐지 등
        print(f"  ! {symbol} 데이터 실패: {e}")
        return None


def fetch_all(symbols):
    with ThreadPoolExecutor(max_workers=8) as ex:
        return dict(zip(symbols, ex.map(fetch, symbols)))


def analyze(d, slug, name=None):
    c = d["closes"]
    r = rsi(c)
    _, _, h = macd(c)
    s20, s50 = sma(c, 20), sma(c, 50)
    price = c[-1]
    trend = "flat"
    if s20[-1] and s50[-1]:
        if price > s20[-1] > s50[-1]:
            trend = "up"
        elif price < s20[-1] < s50[-1]:
            trend = "down"
    return {
        "slug": slug,
        "symbol": d["symbol"],
        "name": name or d["name"],
        "date": d["dates"][-1],
        "price": price,
        "chg1d": pct(c[-1], c[-2]),
        "chg5d": pct(c[-1], c[-6]) if len(c) > 6 else None,
        "chg1m": pct(c[-1], c[-22]) if len(c) > 22 else None,
        "high52": max(c),
        "rsi": r[-1],
        "hist": h[-1],
        "cross": last_cross(h, 5),
        "sma20": s20[-1],
        "sma50": s50[-1],
        "trend": trend,
        "series": {
            "dates": d["dates"][-120:],
            "close": c[-120:],
            "sma20": s20[-120:],
            "sma50": s50[-120:],
            "rsi": r[-120:],
            "hist": h[-120:],
        },
    }


def build_lists(stocks):
    ok = [s for s in stocks if s["rsi"] is not None and s["chg1d"] is not None]
    by_chg = sorted(ok, key=lambda s: s["chg1d"], reverse=True)
    return {
        "gainers": by_chg[:5],
        "losers": by_chg[::-1][:5],
        "oversold": sorted([s for s in ok if s["rsi"] < 40], key=lambda s: s["rsi"])[:8],
        "bullcross": sorted(
            [s for s in ok if s["cross"] and s["cross"][0] == "bull"],
            key=lambda s: s["cross"][1],
        )[:8],
        "rising": sorted(
            [s for s in ok if s["trend"] == "up" and 50 <= s["rsi"] < 70 and s["chg1m"] is not None],
            key=lambda s: s["chg1m"],
            reverse=True,
        )[:8],
        "overbought": sorted([s for s in ok if s["rsi"] >= 70], key=lambda s: -s["rsi"])[:8],
    }


# ---------------------------------------------------------------- 문구

T = {
    "us": {
        "lang": "en",
        "market": "US Stocks",
        "title": "US Stock Signals Today: RSI, MACD & Momentum Screens",
        "desc": "Daily US stock dashboard: oversold RSI stocks, MACD bullish crossovers, momentum leaders and top movers, updated after market close.",
        "updated": "Data as of market close",
        "indexes": "Market overview",
        "gainers": "Top gainers today",
        "losers": "Top losers today",
        "oversold": "Oversold watch (lowest RSI)",
        "oversold_d": "14-day RSI below 40. Below 30 is commonly called oversold.",
        "bullcross": "MACD bullish crossover (last 5 days)",
        "bullcross_d": "MACD line crossed above its signal line, a common trend-reversal signal.",
        "rising": "Uptrend, not yet overbought",
        "rising_d": "Price above 20-day and 50-day averages, RSI between 50 and 70. Sorted by 1-month return.",
        "overbought": "Overbought (RSI 70+)",
        "overbought_d": "Strong recent run. Pullbacks are more common from these levels.",
        "all": "All tracked stocks",
        "none": "No stocks match this screen today.",
        "cols": ["Symbol", "Name", "Price", "1D", "5D", "1M", "RSI", "MACD", "Trend"],
        "trend": {"up": "Uptrend", "down": "Downtrend", "flat": "Sideways"},
        "macd": {"pos": "Bullish", "neg": "Bearish"},
        "days": lambda n: "today" if n == 0 else f"{n}d ago",
        "disclaimer": "For informational and educational purposes only. Not financial advice. Signals are generated automatically from past price data and do not predict future returns. Do your own research before investing.",
        "back": "← All US signals",
        "chart": "Price, RSI and MACD (last 120 trading days)",
        "similar": "Other stocks with signals today",
        "ad": "Ad space",
        "home_us": "US Stocks",
        "home_kr": "Korean Stocks",
    },
    "kr": {
        "lang": "ko",
        "market": "국내주식",
        "title": "오늘의 국내주식 시그널: RSI·MACD 과매도·추세전환 종목",
        "desc": "코스피·코스닥 주요 종목의 RSI 과매도, MACD 골든크로스, 상승 추세 종목을 장 마감 후 매일 정리합니다.",
        "updated": "장 마감 기준 데이터",
        "indexes": "시장 현황",
        "gainers": "오늘 상승률 상위",
        "losers": "오늘 하락률 상위",
        "oversold": "과매도 관찰 (RSI 낮은 순)",
        "oversold_d": "14일 RSI 40 미만 종목입니다. 보통 30 미만을 과매도로 봅니다.",
        "bullcross": "MACD 골든크로스 (최근 5거래일)",
        "bullcross_d": "MACD선이 시그널선을 위로 돌파한 종목으로, 대표적인 추세전환 신호입니다.",
        "rising": "상승 추세, 아직 과열 전",
        "rising_d": "주가가 20일·50일 이동평균 위에 있고 RSI가 50~70인 종목입니다. 1개월 수익률 순.",
        "overbought": "과열 (RSI 70 이상)",
        "overbought_d": "최근 급등한 종목입니다. 이 구간에서는 조정이 나오는 경우가 많습니다.",
        "all": "전체 종목",
        "none": "오늘은 해당 종목이 없습니다.",
        "cols": ["코드", "종목명", "현재가", "1일", "5일", "1개월", "RSI", "MACD", "추세"],
        "trend": {"up": "상승", "down": "하락", "flat": "횡보"},
        "macd": {"pos": "강세", "neg": "약세"},
        "days": lambda n: "오늘" if n == 0 else f"{n}일 전",
        "disclaimer": "이 페이지는 정보 제공 목적이며 투자 권유가 아닙니다. 모든 신호는 과거 주가로 자동 계산된 것으로 미래 수익을 보장하지 않습니다. 투자 판단과 책임은 본인에게 있습니다.",
        "back": "← 국내주식 시그널 전체",
        "chart": "주가·RSI·MACD (최근 120거래일)",
        "similar": "오늘 신호가 나온 다른 종목",
        "ad": "광고 영역",
        "home_us": "US Stocks",
        "home_kr": "국내주식",
    },
}


def fmt_price(v, mk):
    if v is None:
        return "-"
    return f"{v:,.0f}원" if mk == "kr" else f"${v:,.2f}"


def fmt_pct(v):
    if v is None:
        return '<span class="mute">-</span>'
    cls = "up" if v > 0 else "down" if v < 0 else "mute"
    return f'<span class="{cls}">{v:+.2f}%</span>'


def rsi_badge(v):
    if v is None:
        return "-"
    cls = "b-low" if v < 30 else "b-high" if v >= 70 else "b-mid"
    return f'<span class="badge {cls}">{v:.1f}</span>'


def esc(s):
    return html.escape(str(s))


def describe(s, mk):
    """종목 페이지용 자동 해설문 (검색 노출과 애드센스 승인에 도움)."""
    r, t = s["rsi"], T[mk]
    if mk == "us":
        if r < 30:
            rz = "in oversold territory (below 30), which some traders watch for a potential rebound"
        elif r >= 70:
            rz = "in overbought territory (above 70), suggesting the recent rally may be stretched"
        else:
            rz = "in neutral territory between 30 and 70"
        txt = [f"{esc(s['name'])} ({esc(s['slug'])}) closed at {fmt_price(s['price'], mk)} on {s['date']}. "
               f"Its 14-day RSI is {r:.1f}, {rz}."]
        if s["cross"]:
            kind, n = s["cross"]
            word = "bullish" if kind == "bull" else "bearish"
            txt.append(f"The MACD line crossed {'above' if kind=='bull' else 'below'} its signal line {t['days'](n)}, a {word} crossover.")
        else:
            txt.append(f"MACD momentum is currently {'positive' if s['hist'] and s['hist']>0 else 'negative'}.")
        txt.append({
            "up": "The stock is trading above both its 20-day and 50-day moving averages, a typical uptrend structure.",
            "down": "The stock is trading below both its 20-day and 50-day moving averages, a typical downtrend structure.",
            "flat": "The moving averages show no clear trend right now.",
        }[s["trend"]])
    else:
        if r < 30:
            rz = "과매도 구간(30 미만)으로, 반등을 노리는 투자자들이 주목하는 구간입니다"
        elif r >= 70:
            rz = "과열 구간(70 이상)으로, 단기 급등 이후 조정 가능성을 염두에 둘 만한 구간입니다"
        else:
            rz = "30~70 사이의 중립 구간입니다"
        txt = [f"{esc(s['name'])}({esc(s['slug'])})의 {s['date']} 종가는 {fmt_price(s['price'], mk)}입니다. "
               f"14일 RSI는 {r:.1f}로 {rz}."]
        if s["cross"]:
            kind, n = s["cross"]
            txt.append(f"{t['days'](n)} MACD선이 시그널선을 {'상향' if kind=='bull' else '하향'} 돌파하는 "
                       f"{'골든크로스' if kind=='bull' else '데드크로스'}가 발생했습니다.")
        else:
            txt.append(f"현재 MACD 모멘텀은 {'양(+)' if s['hist'] and s['hist']>0 else '음(-)'}의 상태입니다.")
        txt.append({
            "up": "주가가 20일·50일 이동평균선 위에 있어 전형적인 상승 추세 모양입니다.",
            "down": "주가가 20일·50일 이동평균선 아래에 있어 전형적인 하락 추세 모양입니다.",
            "flat": "이동평균선 기준으로는 뚜렷한 추세가 없습니다.",
        }[s["trend"]])
    return " ".join(txt)


# ---------------------------------------------------------------- 차트 (SVG)


def chart_svg(s):
    S = s["series"]
    n = len(S["close"])
    W, L, R = 760, 8, 56
    pw = W - L - R
    x = lambda i: L + pw * i / (n - 1)

    def path(vals, y):
        pts, cmd = [], "M"
        for i, v in enumerate(vals):
            if v is None:
                cmd = "M"
                continue
            pts.append(f"{cmd}{x(i):.1f},{y(v):.1f}")
            cmd = "L"
        return " ".join(pts)

    parts = []
    # 가격 패널
    top, h = 10, 220
    vals = [v for v in S["close"] + S["sma20"] + S["sma50"] if v is not None]
    lo, hi = min(vals), max(vals)
    pad = (hi - lo) * 0.05 or 1
    lo, hi = lo - pad, hi + pad
    yp = lambda v: top + h * (1 - (v - lo) / (hi - lo))
    for k in range(5):
        v = lo + (hi - lo) * k / 4
        parts.append(f'<line class="grid" x1="{L}" x2="{W-R}" y1="{yp(v):.1f}" y2="{yp(v):.1f}"/>'
                     f'<text class="ax" x="{W-R+6}" y="{yp(v)+4:.1f}">{v:,.0f}</text>')
    parts.append(f'<path class="sma50" d="{path(S["sma50"], yp)}"/>')
    parts.append(f'<path class="sma20" d="{path(S["sma20"], yp)}"/>')
    parts.append(f'<path class="price" d="{path(S["close"], yp)}"/>')
    parts.append(f'<text class="lbl" x="{L+4}" y="{top+14}">Price</text>'
                 f'<text class="lbl l20" x="{L+48}" y="{top+14}">MA20</text>'
                 f'<text class="lbl l50" x="{L+92}" y="{top+14}">MA50</text>')

    # RSI 패널
    top2, h2 = top + h + 24, 80
    yr = lambda v: top2 + h2 * (1 - v / 100)
    parts.append(f'<rect class="zone" x="{L}" y="{yr(70):.1f}" width="{pw}" height="{yr(30)-yr(70):.1f}"/>')
    for v in (30, 70):
        parts.append(f'<line class="grid dash" x1="{L}" x2="{W-R}" y1="{yr(v):.1f}" y2="{yr(v):.1f}"/>'
                     f'<text class="ax" x="{W-R+6}" y="{yr(v)+4:.1f}">{v}</text>')
    parts.append(f'<path class="rsi" d="{path(S["rsi"], yr)}"/>')
    parts.append(f'<text class="lbl" x="{L+4}" y="{top2+12}">RSI 14</text>')

    # MACD 히스토그램
    top3, h3 = top2 + h2 + 24, 70
    hv = [v for v in S["hist"] if v is not None] or [0]
    m = max(abs(min(hv)), abs(max(hv))) or 1
    mid = top3 + h3 / 2
    bw = max(pw / n - 1, 1)
    for i, v in enumerate(S["hist"]):
        if v is None:
            continue
        hh = (h3 / 2) * abs(v) / m
        y0 = mid - hh if v > 0 else mid
        parts.append(f'<rect class="{"hp" if v > 0 else "hn"}" x="{x(i)-bw/2:.1f}" y="{y0:.1f}" width="{bw:.1f}" height="{max(hh,0.5):.1f}"/>')
    parts.append(f'<line class="grid" x1="{L}" x2="{W-R}" y1="{mid}" y2="{mid}"/>')
    parts.append(f'<text class="lbl" x="{L+4}" y="{top3+12}">MACD histogram</text>')

    # 날짜 축
    yb = top3 + h3 + 16
    for i in (0, n // 2, n - 1):
        anchor = "start" if i == 0 else "end" if i == n - 1 else "middle"
        parts.append(f'<text class="ax" x="{x(i):.1f}" y="{yb}" text-anchor="{anchor}">{S["dates"][i]}</text>')

    return f'<svg class="chart" viewBox="0 0 {W} {yb+6}" role="img" aria-label="price chart">{"".join(parts)}</svg>'


# ---------------------------------------------------------------- HTML


def page(mk, title, desc, body, depth, path, lang_mk="us", cls=""):
    # 시장이 없는 페이지(홈, 안내)는 lang_mk로 언어를 고릅니다.
    t = T[mk or lang_mk]
    up = "../" * depth
    lang = t["lang"]
    PAGES.append(path)
    canonical = f"{SITE_URL}/{path}".replace("/index.html", "/")
    adsense = (
        f'<script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client={ADSENSE_CLIENT}" crossorigin="anonymous"></script>'
        if ADSENSE_CLIENT else ""
    )
    return f"""<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(desc)}">
<link rel="canonical" href="{esc(canonical)}">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(desc)}">
<meta property="og:url" content="{esc(canonical)}">
<link rel="stylesheet" href="{up}style.css">
{adsense}
</head>
<body class="mk-{mk or lang_mk} {cls}">
<header class="top">
  <a class="logo" href="{up}index.html"><i></i>{SITE_NAME}</a>
  <nav>
    <a href="{up}index.html" class="{'on' if cls=='home' else ''}">오늘의 포착</a>
    <a href="{up}us/index.html" class="{'on' if mk=='us' else ''}">US Stocks</a>
    <a href="{up}kr/index.html" class="{'on' if mk=='kr' else ''}">국내주식</a>
  </nav>
</header>
<main>
{body}
</main>
<footer>
  <p>{esc(t['disclaimer'])}</p>
  <p class="links"><a href="{up}about.html">About</a> · <a href="{up}privacy.html">Privacy Policy</a> · <a href="{up}contact.html">Contact</a></p>
  <p class="mute">© {datetime.now().year} {SITE_NAME}</p>
</footer>
<script>
document.querySelectorAll('.tabs button').forEach(b => b.addEventListener('click', () => {{
  document.querySelectorAll('.tabs button').forEach(x => x.setAttribute('aria-pressed', x === b));
  document.querySelectorAll('[data-mk]').forEach(x => x.hidden = x.dataset.mk !== b.dataset.show);
}}));
document.querySelectorAll('table.sortable th').forEach((th, idx) => {{
  th.addEventListener('click', () => {{
    const tb = th.closest('table').tBodies[0];
    const asc = th.dataset.asc !== '1';
    th.closest('tr').querySelectorAll('th').forEach(x => delete x.dataset.asc);
    th.dataset.asc = asc ? '1' : '0';
    const rows = [...tb.rows];
    rows.sort((a, b) => {{
      const va = a.cells[idx].dataset.v, vb = b.cells[idx].dataset.v;
      const na = parseFloat(va), nb = parseFloat(vb);
      const r = (!isNaN(na) && !isNaN(nb)) ? na - nb : String(va).localeCompare(String(vb));
      return asc ? r : -r;
    }});
    rows.forEach(r => tb.appendChild(r));
  }});
}});
</script>
</body>
</html>"""


def ad_slot(mk):
    # 애드센스 자동 광고를 쓰면 구글이 위치를 알아서 정하므로 자리 표시는 숨깁니다.
    if ADSENSE_CLIENT:
        return ""
    return f'<div class="ad">{esc(T[mk]["ad"])}</div>'


def mini_table(items, mk, extra=None):
    t = T[mk]
    if not items:
        return f'<p class="mute small">{esc(t["none"])}</p>'
    rows = []
    for s in items:
        ex = extra(s) if extra else fmt_pct(s["chg1d"])
        rows.append(
            f'<tr><td><a href="{esc(s["slug"])}.html"><b>{esc(s["slug"] if mk=="us" else s["name"])}</b></a>'
            f'<div class="mute small">{esc(s["name"] if mk=="us" else s["slug"])}</div></td>'
            f'<td class="r">{fmt_price(s["price"], mk)}</td><td class="r">{ex}</td></tr>'
        )
    return f'<table class="mini">{"".join(rows)}</table>'


def card(key, items, mk, extra=None):
    t = T[mk]
    d = t.get(key + "_d", "")
    return (f'<section class="card"><h2>{esc(t[key])}</h2>'
            + (f'<p class="mute small">{esc(d)}</p>' if d else "")
            + mini_table(items, mk, extra) + "</section>")


def market_page(mk, stocks, indexes, lists):
    t = T[mk]
    date = max(s["date"] for s in stocks)
    idx_html = "".join(
        f'<div class="idx"><div class="mute small">{esc(nm)}</div>'
        f'<div class="big">{i["price"]:,.2f}</div>{fmt_pct(i["chg1d"])}</div>'
        for nm, i in indexes
    )
    rsi_extra = lambda s: rsi_badge(s["rsi"])
    cross_extra = lambda s: f'<span class="badge b-low">{esc(t["days"](s["cross"][1]))}</span>'
    m1_extra = lambda s: fmt_pct(s["chg1m"])

    head = "".join(f"<th>{esc(c)}</th>" for c in t["cols"])
    rows = []
    for s in sorted(stocks, key=lambda s: s["slug"]):
        macd_txt = t["macd"]["pos"] if (s["hist"] or 0) > 0 else t["macd"]["neg"]
        rows.append(
            "<tr>"
            f'<td data-v="{esc(s["slug"])}"><a href="{esc(s["slug"])}.html"><b>{esc(s["slug"])}</b></a></td>'
            f'<td data-v="{esc(s["name"])}">{esc(s["name"])}</td>'
            f'<td class="r" data-v="{s["price"]}">{fmt_price(s["price"], mk)}</td>'
            f'<td class="r" data-v="{s["chg1d"] or 0}">{fmt_pct(s["chg1d"])}</td>'
            f'<td class="r" data-v="{s["chg5d"] or 0}">{fmt_pct(s["chg5d"])}</td>'
            f'<td class="r" data-v="{s["chg1m"] or 0}">{fmt_pct(s["chg1m"])}</td>'
            f'<td class="r" data-v="{s["rsi"] or 0}">{rsi_badge(s["rsi"])}</td>'
            f'<td data-v="{s["hist"] or 0}">{esc(macd_txt)}</td>'
            f'<td data-v="{s["trend"]}">{esc(t["trend"][s["trend"]])}</td>'
            "</tr>"
        )

    body = f"""
<div class="hero">
  <h1>{esc(t['title'])}</h1>
  <p class="mute">{esc(t['updated'])}: <b>{date}</b> · {len(stocks)}{' stocks' if mk == 'us' else '개 종목'}</p>
</div>
<h2 class="sec">{esc(t['indexes'])}</h2>
<div class="idxrow">{idx_html}</div>
{ad_slot(mk)}
<div class="grid">
  {card('oversold', lists['oversold'], mk, rsi_extra)}
  {card('bullcross', lists['bullcross'], mk, cross_extra)}
  {card('rising', lists['rising'], mk, m1_extra)}
  {card('overbought', lists['overbought'], mk, rsi_extra)}
  {card('gainers', lists['gainers'], mk)}
  {card('losers', lists['losers'], mk)}
</div>
{ad_slot(mk)}
<h2 class="sec">{esc(t['all'])}</h2>
<div class="tablewrap"><table class="full sortable"><thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>
"""
    return page(mk, t["title"], t["desc"], body, 1, f"{mk}/index.html")


def stock_page(mk, s, lists):
    t = T[mk]
    label = s["slug"] if mk == "us" else s["name"]
    if mk == "us":
        title = f"{s['slug']} RSI & MACD Today: {s['name']} Technical Signals"
        desc = f"{s['slug']} 14-day RSI is {s['rsi']:.1f}. See MACD, moving-average trend and chart for {s['name']}, updated daily."
    else:
        title = f"{s['name']} RSI·MACD 오늘 시그널 ({s['slug']})"
        desc = f"{s['name']} 14일 RSI {s['rsi']:.1f}. MACD, 이동평균 추세와 차트를 매일 업데이트합니다."

    macd_txt = t["macd"]["pos"] if (s["hist"] or 0) > 0 else t["macd"]["neg"]
    if s["cross"]:
        kind, n = s["cross"]
        cross_txt = (("Bullish cross " if kind == "bull" else "Bearish cross ") + t["days"](n)) if mk == "us" \
            else (("골든크로스 " if kind == "bull" else "데드크로스 ") + t["days"](n))
    else:
        cross_txt = macd_txt

    seen = {s["slug"]}
    sim = []
    for key in ("oversold", "bullcross", "rising", "overbought"):
        for o in lists[key]:
            if o["slug"] not in seen and len(sim) < 8:
                seen.add(o["slug"])
                sim.append(o)

    body = f"""
<p><a href="index.html" class="small">{esc(t['back'])}</a></p>
<div class="hero">
  <h1>{esc(label)} <span class="mute">{esc(s['name'] if mk=='us' else s['slug'])}</span></h1>
  <p class="price">{fmt_price(s['price'], mk)} {fmt_pct(s['chg1d'])} <span class="mute small">· {s['date']}</span></p>
</div>
<div class="stats">
  <div class="stat"><div class="mute small">RSI (14)</div><div class="big">{rsi_badge(s['rsi'])}</div></div>
  <div class="stat"><div class="mute small">MACD</div><div class="big">{esc(cross_txt)}</div></div>
  <div class="stat"><div class="mute small">{'Trend' if mk=='us' else '추세'}</div><div class="big">{esc(t['trend'][s['trend']])}</div></div>
  <div class="stat"><div class="mute small">{'1 month' if mk=='us' else '1개월'}</div><div class="big">{fmt_pct(s['chg1m'])}</div></div>
</div>
<p class="desc">{describe(s, mk)}</p>
{ad_slot(mk)}
<section class="card"><h2>{esc(t['chart'])}</h2>{chart_svg(s)}</section>
<section class="card"><h2>{esc(t['similar'])}</h2>{mini_table(sim, mk, lambda o: rsi_badge(o['rsi']))}</section>
"""
    return page(mk, title, desc, body, 1, f"{mk}/{s['slug']}.html")


def spark_svg(closes):
    """포착 카드용 작은 주가선 (최근 60거래일)."""
    v = closes[-60:]
    lo, hi = min(v), max(v)
    span = (hi - lo) or 1
    pts = " ".join(f"{i * 240 / (len(v) - 1):.1f},{50 - 44 * (x - lo) / span:.1f}" for i, x in enumerate(v))
    return (f'<svg class="spark" viewBox="0 0 240 56" preserveAspectRatio="none" aria-hidden="true">'
            f'<polygon points="0,56 {pts} 240,56"/><polyline points="{pts}"/></svg>')


SETUP_INFO = {
    # 이름, 설명, 그림(주가선, 보조선들)
    "gap": ("갭 상승", "전날보다 10% 이상 높게 시작하고, 거래량이 평소의 3배 이상 터지면서 시가 위에서 마감",
            "0,60 14,56 28,61 42,57 56,59 M 62,24 76,18 90,22 104,12 120,8", ["M56,59 L62,24"]),
    "momentum": ("급등 후 돌파", "30% 이상 오른 뒤 10일간 좁게 쉬면서 저점을 높이다가 거래량과 함께 고점을 돌파",
                 "0,66 16,58 30,36 42,22 52,32 62,24 72,31 82,23 92,28 104,14 120,6", ["M38,21 L98,21"]),
    "triangle": ("삼각수렴 돌파", "고점은 낮아지고 저점은 높아지며 폭이 좁아지다가 윗선을 돌파",
                 "0,52 12,14 28,60 44,22 60,53 74,29 86,46 98,30 108,18 120,8", ["M8,12 L104,35", "M24,63 L104,42"]),
    "support": ("지지선 반전 캔들", "두 번 이상 버틴 가격대까지 내려온 뒤 망치형이나 상승 장악형 캔들이 나옴",
                "0,16 16,36 28,58 42,34 54,30 68,58 82,38 94,42 106,58 120,40", ["M4,61 L118,61"]),
    "resistance": ("저항선 돌파", "두 번 이상 막혔던 가격대를 평소 1.5배 이상의 거래량으로 넘어섬",
                   "0,62 18,26 32,50 46,42 60,26 74,48 90,34 104,16 120,8", ["M6,23 L114,23"]),
}
RECENT_DAYS = 3    # 최근 며칠 안에 나온 신호를 보여줄지
MAX_CARDS = 9
with open(os.path.join(ROOT, "setup_stats.json"), encoding="utf-8") as _f:
    SETUP_STATS = json.load(_f)  # backtest.py가 만든 10년 검증 결과


def find_setups(raw):
    """최근 거래일에 나온 기법 신호와, 최근에 끝난 거래 결과."""
    P = {slug: setups.prepare(d["bars"]) for slug, d in raw.items() if len(d["bars"]["close"]) > setups.WARMUP + 5}
    count = {}
    for p in P.values():
        for day in p["dates"]:
            count[day] = count.get(day, 0) + 1
    days = sorted(day for day, n in count.items() if n >= len(P) / 2)
    live, closed = [], []
    for slug, p in P.items():
        last = len(p["close"]) - 1
        for name, (find, how) in setups.SETUPS.items():
            for day in reversed(days[-RECENT_DAYS:]):
                i = p["at"].get(day)
                stop = find(p, i) if i is not None else None
                if stop is None or stop >= p["close"][i] or 1 - stop / p["close"][i] > setups.MAX_RISK:
                    continue
                if i < last and not setups.simulate(p, i, stop, how) is None:
                    continue  # 그새 손절·청산됐거나 거래 조건에 안 맞음
                live.append({"slug": slug, "setup": name, "day": day, "close": p["close"][i], "stop": stop,
                             "vol": p["volume"][i] / (p["v20"][i - 1] or 1)})
                break
            for i, e, x, buy, sell in setups.trades(p, name):
                closed.append({"slug": slug, "setup": name, "in": p["dates"][e], "out": p["dates"][x],
                               "buy": buy, "sell": sell, "ret": (sell / buy - 1) * 100})
    order = list(SETUP_INFO)
    live.sort(key=lambda k: k["day"], reverse=True)
    live.sort(key=lambda k: order.index(k["setup"]))
    closed.sort(key=lambda k: (k["out"], k["slug"], k["setup"]), reverse=True)
    return {"day": days[-1], "live": live, "closed": closed[:10]}


def choose_cards(live):
    """기법별로 돌아가며 한 종목씩 골라, 흔한 기법이 화면을 다 차지하지 않게 합니다."""
    groups = {n: [k for k in live if k["setup"] == n] for n in SETUP_INFO}
    out, used = [], set()
    while any(groups.values()) and len(out) < MAX_CARDS:
        for g in groups.values():
            while g:
                k = g.pop(0)
                if k["slug"] not in used:
                    used.add(k["slug"])
                    out.append(k)
                    break
    return out[:MAX_CARDS]


def setup_card(k, m):
    mk, s = m["mk"], m["by_slug"][k["slug"]]
    st = SETUP_STATS[mk][k["setup"]]
    main_nm, sub_nm = (s["slug"], s["name"]) if mk == "us" else (s["name"], s["slug"])
    return f"""<a class="pickcard" href="{mk}/{esc(s['slug'])}.html">
  <div class="pc-top"><div class="pc-name"><b>{esc(main_nm)}</b><small>{esc(sub_nm)}</small></div>
  <span class="tag{' ok' if st['pass'] else ''}">{SETUP_INFO[k['setup']][0]}</span></div>
  {spark_svg(s['series']['close'])}
  <div class="pc-price"><b>{fmt_price(s['price'], mk)}</b>{fmt_pct(s['chg1d'])}</div>
  <dl class="facts"><div><dt>신호일</dt><dd>{k['day'][5:].replace('-', '/')}</dd></div>
  <div><dt>거래량</dt><dd>평소의 {k['vol']:.1f}배</dd></div>
  <div><dt>규칙상 손절선</dt><dd>{fmt_price(k['stop'], mk)}</dd></div>
  <div><dt>이 기법의 10년 승률</dt><dd>{st['win']:.0f}%</dd></div></dl>
</a>"""


def record_table(m):
    """기법별 성적표. 좋든 나쁘든 계산된 그대로 보여줍니다."""
    def pp(v):
        return "표본 부족" if v is None else f'<span class="{"up" if v > 0 else "down"}">{v:+.2f}%p</span>'
    rows = "".join(
        f'<tr><td><b>{SETUP_INFO[n][0]}</b></td><td class="r">{st["n"]:,}건</td><td class="r">{st["win"]:.0f}%</td>'
        f'<td class="r">{fmt_pct(st["avg"])}</td><td class="r">{pp(st["old"])}</td><td class="r">{pp(st["new"])}</td>'
        f'<td><span class="tag{" ok" if st["pass"] else ""}">{"기준 통과" if st["pass"] else "미통과"}</span></td></tr>'
        for n in SETUP_INFO for st in [SETUP_STATS[m["mk"]][n]]
    )
    return ('<div class="tablewrap"><table class="full"><thead><tr><th>기법</th><th class="r">거래</th><th class="r">승률</th>'
            '<th class="r">거래당 평균</th><th class="r">시장 대비 (~25.6월)</th><th class="r">시장 대비 (25.7월~)</th><th>판정</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div>')


def closed_table(m):
    mk, rows = m["mk"], []
    for k in m["sig"]["closed"]:
        s = m["by_slug"][k["slug"]]
        nm = s["slug"] if mk == "us" else s["name"]
        rows.append(f'<tr><td><a href="{mk}/{esc(s["slug"])}.html"><b>{esc(nm)}</b></a></td><td>{SETUP_INFO[k["setup"]][0]}</td>'
                    f'<td>{k["in"][5:].replace("-", "/")} → {k["out"][5:].replace("-", "/")}</td>'
                    f'<td class="r">{fmt_price(k["buy"], mk)}</td><td class="r">{fmt_price(k["sell"], mk)}</td><td class="r">{fmt_pct(k["ret"])}</td></tr>')
    return ('<div class="tablewrap"><table class="full"><thead><tr><th>종목</th><th>기법</th><th>기간</th><th class="r">매수</th>'
            f'<th class="r">매도</th><th class="r">수익률</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>')


def setup_figure(name):
    _, _, pts, guides = SETUP_INFO[name]
    line = " ".join(f'<polyline points="{seg.strip()}"/>' for seg in pts.split("M"))
    return (f'<svg class="fig" viewBox="-2 0 124 72" aria-hidden="true">'
            + "".join(f'<path d="{g}"/>' for g in guides) + line + "</svg>")


def home_page(kr, us):
    markets = (kr, us)
    total = sum(len(m["by_slug"]) for m in markets)
    quotes = "".join(
        f'<div><span>{esc(nm)}</span><b>{i["price"]:,.2f}</b>{fmt_pct(i["chg1d"])}</div>'
        for m in markets for nm, i in m["indexes"]
    )

    def both(render):
        return "".join(f'<div data-mk="{m["mk"]}"{" hidden" if m is us else ""}>{render(m)}</div>' for m in markets)

    def picks(m):
        cards = choose_cards(m["sig"]["live"])
        n = len({k["slug"] for k in m["sig"]["live"]})
        grid = f'<div class="picks">{"".join(setup_card(k, m) for k in cards)}</div>' if cards else \
            '<p class="empty">최근 3거래일 동안 포착된 종목이 없습니다. 신호가 없는 날도 있습니다.</p>'
        shown = f" (이 중 {len(cards)}개 표시)" if n > len(cards) else ""
        return (f'<p class="asof">{m["sig"]["day"]} 가격 기준 · 최근 {RECENT_DAYS}거래일 신호 · {len(m["by_slug"])}개 종목 중 {n}개{shown}</p>{grid}'
                f'<p class="more"><a href="{m["mk"]}/index.html">{"국내주식" if m["mk"] == "kr" else "미국주식"} 전체 보기 →</a></p>')

    rules = "".join(f'<div>{setup_figure(n)}<h3>{v[0]}</h3><p>{v[1]}</p></div>' for n, v in SETUP_INFO.items())
    body = f"""
<section class="banner"><div class="wrap">
  <div>
    <h1>차트 패턴이 나온 종목을<br>매일 자동으로 포착합니다</h1>
    <p>한국과 미국 {total}개 종목에서 돌파, 삼각수렴, 갭 상승, 지지선 반전을 찾습니다. 기법마다 10년 성적도 함께 공개합니다.</p>
    <div class="cta"><a class="btn" href="#picks">오늘의 포착 종목</a><a class="btn ghost" href="#proof">기법별 10년 성적</a></div>
  </div>
  <div class="quotes">{quotes}</div>
</div></section>
<div class="wrap">
<section id="picks">
  <div class="sechead"><h2>오늘의 포착 종목</h2>
  <div class="tabs"><button type="button" data-show="kr" aria-pressed="true">국내</button><button type="button" data-show="us" aria-pressed="false">미국</button></div></div>
  {both(picks)}
  <p class="note">정해진 규칙에 맞는 차트 모양을 찾은 결과이며 매수 추천이 아닙니다. 손절선은 과거 검증에 쓴 규칙상의 가격입니다.</p>
</section>
{ad_slot("kr")}
<section id="proof">
  <div class="sechead"><h2>이 기법들, 정말 통했을까?</h2></div>
  <p class="lead">약 10년 치 주가에 같은 규칙을 적용했습니다. 신호 다음 날 시가에 사고, 손절과 거래 비용까지 반영했습니다. 시장 대비는 같은 기간 추적 종목 전체를 똑같이 샀을 때와의 차이입니다.</p>
  {both(record_table)}
  <p class="note">기준 통과: 2025년 6월까지 시장 평균을 우연으로 보기 어려운 차이로 이겼고, 그 이후에도 평균보다 높았던 기법입니다. 10가지 조합을 시험했기 때문에 통과한 기법도 운이 섞였을 수 있습니다. 지금 잘 알려진 종목만으로 계산해 실제보다 좋게 나왔을 가능성이 있고, 과거 성적은 미래 수익을 보장하지 않습니다.</p>
</section>
<section>
  <div class="sechead"><h2>최근에 끝난 거래</h2></div>
  <p class="lead">규칙대로 사고팔았다고 가정한 가상 거래입니다. 고르지 않고 가장 최근에 끝난 순서로 보여줍니다. 비용은 빼기 전입니다.</p>
  {both(closed_table)}
</section>
<section>
  <div class="sechead"><h2>이런 모양을 찾습니다</h2></div>
  <div class="rules">{rules}</div>
  <p class="note">돌파와 갭 상승은 종가가 20일선 아래로 내려가면 팔고, 지지선 반전은 손실폭의 2배 이익이나 20거래일이 되면 팝니다. 모두 손절선에 닿으면 바로 팝니다.</p>
</section>
</div>
"""
    return page(None, f"오늘의 차트 패턴 포착 종목 | {SITE_NAME}",
                f"국내·미국 {total}개 종목에서 돌파, 삼각수렴, 갭 상승, 지지선 반전 캔들을 매일 자동으로 찾고 기법별 10년 검증 성적을 공개합니다.",
                body, 0, "index.html", lang_mk="kr", cls="home")


# ---------------------------------------------------------------- 안내 페이지 (애드센스 심사에 필요)

STATIC_PAGES = {
    "about.html": ("About", "About SignalBoard and how our stock signals are calculated.", """
<h1>About SignalBoard</h1>
<p>SignalBoard is an independent website that publishes daily technical signals for major US and Korean stocks.
After each market close, we automatically calculate common technical indicators from end-of-day prices and
organize the results into simple screens.</p>
<h2>How signals are calculated</h2>
<ul>
  <li><b>RSI (14)</b>: Relative Strength Index using Wilder's smoothing over 14 trading days.
      Readings below 30 are commonly described as oversold and above 70 as overbought.</li>
  <li><b>MACD (12, 26, 9)</b>: The difference between the 12-day and 26-day exponential moving averages,
      compared with its 9-day signal line. A crossover above the signal line is listed as a bullish crossover.</li>
  <li><b>Trend</b>: A stock is labeled as in an uptrend when its price is above its 20-day moving average,
      which is above its 50-day moving average, and the reverse for a downtrend.</li>
  <li><b>Chart setups</b>: Fixed rules that look for momentum breakouts, opening gaps on heavy volume, triangle breakouts,
      reversal candles at support and resistance breakouts. The home page shows how each rule performed over about 10 years
      of past data, including the ones that did worse than the market average.</li>
</ul>
<h2>Important</h2>
<p>All content is for informational and educational purposes only and is not financial advice.
Signals are based solely on past prices and do not predict future returns.
Data may be delayed or contain errors. Always do your own research before making investment decisions.</p>
"""),
    "privacy.html": ("Privacy Policy", "SignalBoard privacy policy.", """
<h1>Privacy Policy</h1>
<p class="mute small">Last updated: {date}</p>
<p>This Privacy Policy explains how SignalBoard ("we", "us") handles information when you visit this website.</p>
<h2>Information we collect</h2>
<p>We do not ask you to create an account and we do not collect personal information such as your name or email address
through this website. Like most websites, our hosting provider may automatically log basic technical information
such as your IP address, browser type and pages visited, for security and operational purposes.</p>
<h2>Cookies and advertising</h2>
<p>We may use third-party advertising services, including Google AdSense, to display ads.
Third-party vendors, including Google, use cookies to serve ads based on your prior visits to this website or other websites.
Google's use of advertising cookies enables it and its partners to serve ads based on your visits to this and other sites on the internet.</p>
<p>You can opt out of personalized advertising by visiting
<a href="https://adssettings.google.com" rel="nofollow">Google Ads Settings</a>, or opt out of some third-party vendors'
use of cookies by visiting <a href="https://www.aboutads.info/choices/" rel="nofollow">www.aboutads.info</a>.
For more information, see <a href="https://policies.google.com/technologies/ads" rel="nofollow">how Google uses information from sites that use its services</a>.</p>
<h2>Analytics</h2>
<p>We may use analytics tools to understand how visitors use the site in aggregate. These tools may use cookies.</p>
<h2>Children's privacy</h2>
<p>This website is not directed to children under 13, and we do not knowingly collect information from children.</p>
<h2>Changes</h2>
<p>We may update this policy from time to time. Changes will be posted on this page with an updated date.</p>
<h2>Contact</h2>
<p>If you have questions about this policy, please <a href="contact.html">contact us</a>.</p>
"""),
    "contact.html": ("Contact", "Contact SignalBoard.", """
<h1>Contact</h1>
<p>Questions, corrections or feedback are welcome.</p>
<p><a href="{contact}">Send us a message</a></p>
<p class="mute small">Please note that we cannot provide personal investment advice.</p>
"""),
}


def static_pages():
    today = datetime.now().strftime("%Y-%m-%d")
    for path, (title, desc, body) in STATIC_PAGES.items():
        body = body.replace("{date}", today).replace("{contact}", esc(CONTACT_URL))
        write(os.path.join(OUT, path),
              page(None, f"{title} | {SITE_NAME}", desc, f'<div class="prose">{body}</div>', 0, path))


def seo_files():
    today = datetime.now().strftime("%Y-%m-%d")
    urls = "".join(
        f"<url><loc>{esc((SITE_URL + '/' + p).replace('/index.html', '/'))}</loc><lastmod>{today}</lastmod></url>"
        for p in PAGES
    )
    write(os.path.join(OUT, "sitemap.xml"),
          f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>')
    write(os.path.join(OUT, "robots.txt"), f"User-agent: *\nAllow: /\nSitemap: {SITE_URL}/sitemap.xml\n")
    if ADSENSE_CLIENT:
        pub = ADSENSE_CLIENT.replace("ca-", "")
        write(os.path.join(OUT, "ads.txt"), f"google.com, {pub}, DIRECT, f08c47fec0942fa0\n")


# ---------------------------------------------------------------- 실행


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def build_market(mk, ticker_list, index_list):
    print(f"[{mk}] 데이터 받는 중...")
    syms = [x if isinstance(x, str) else x[0] for x in ticker_list]
    names = {x[0]: x[1] for x in ticker_list if not isinstance(x, str)}
    data = fetch_all(syms + [s for s, _ in index_list])

    stocks, raw = [], {}
    for sym in syms:
        d = data.get(sym)
        if d:
            slug = sym if mk == "us" else sym.split(".")[0]
            stocks.append(analyze(d, slug, names.get(sym)))
            raw[slug] = d
    indexes = [(nm, analyze(data[s], s)) for s, nm in index_list if data.get(s)]
    lists = build_lists(stocks)

    out = os.path.join(OUT, mk)
    if os.path.isdir(out):
        shutil.rmtree(out)
    write(os.path.join(out, "index.html"), market_page(mk, stocks, indexes, lists))
    for s in stocks:
        write(os.path.join(out, f"{s['slug']}.html"), stock_page(mk, s, lists))
    print(f"[{mk}] {len(stocks)}개 종목 페이지 생성")
    return {"mk": mk, "by_slug": {s["slug"]: s for s in stocks}, "indexes": indexes, "sig": find_setups(raw)}


def main():
    us = build_market("us", US_TICKERS, US_INDEXES)
    kr = build_market("kr", KR_TICKERS, KR_INDEXES)
    write(os.path.join(OUT, "index.html"), home_page(kr, us))
    static_pages()
    seo_files()
    shutil.copy(os.path.join(ROOT, "style.css"), os.path.join(OUT, "style.css"))
    print("완료:", os.path.join(OUT, "index.html"))


if __name__ == "__main__":
    main()
