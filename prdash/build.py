"""4사 보도자료 데일리 대시보드 HTML 생성.

    .venv/bin/python prdash/build.py            # prdash/raw.json → output/pr_dashboard_YYYYMMDD.html
"""
from __future__ import annotations

import base64, html, json, re, sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "prdash"))
from analyze import ALIASES, ORDER, cluster, core, load, risk_of, shared, strip_tags  # noqa: E402
from match import classify, releases  # noqa: E402
from newsbrief.config import KST  # noqa: E402
from newsbrief.summarizer import BYLINE, LEAD_TAG  # noqa: E402

CUTOFF_HOUR = 6


def set_dates(issue: date) -> None:
    """발행일 기준 집계 구간: 오늘 = 전날 00시 ~ 발행일 06시 / 누계 = 이번 달 1일 ~ 전날 (1일이면 지난달 전체)."""
    global ISSUE, TODAY_FROM, TODAY_TO, CUM_FROM, CUM_TO
    ISSUE = issue
    TODAY_TO = datetime(issue.year, issue.month, issue.day, CUTOFF_HOUR, tzinfo=KST)
    y = issue - timedelta(days=1)
    TODAY_FROM = datetime(y.year, y.month, y.day, tzinfo=KST)
    CUM_TO = datetime(issue.year, issue.month, issue.day, tzinfo=KST)
    CUM_FROM = datetime(y.year, y.month, 1, tzinfo=KST)


set_dates(date(2026, 12, 14))
MIN_OUTLETS = 3                                           # 3개 매체 이상 받아쓴 것을 보도자료로 인정
COLOR = {"세븐일레븐": "#008061", "CU": "#6A3FA0", "GS25": "#0A6FBF", "이마트24": "#E8A400"}
LABEL = {"세븐일레븐": "세븐일레븐", "CU": "CU", "GS25": "GS25", "이마트24": "이마트24"}
XMAS = ("크리스마스", "성탄", "X-MAS", "XMAS", "X마스", "홀리데이", "산타", "트리", "케이크", "케익")
SEASON = ("연말", "홈파티", "송년", "연초", "새해", "겨울", "12월")
TOPIC_COLOR = {"상품 출시": "#0E1A14", "할인 · 행사": "#F58220", "협업 · 콜라보": "#E1251B", "판매 성과": "#008061",
               "상생 · ESG": "#8FC9B3", "서비스 · 플랫폼": "#6A4CF0", "해외 · 신사업": "#B8A88A", "기타": "#CFC8B6"}
WEEK = "월화수목금토일"
e = html.escape


def img(name: str) -> str:
    f = ROOT / "newsbrief/assets" / f"{name}.png"          # 이미지가 없으면(공개 저장소) 빈 그림 → 공개본에서 제거됨
    return "data:image/png;base64," + (base64.b64encode(f.read_bytes()).decode() if f.exists() else "")


def summary(c: dict) -> str:
    descs = sorted((a["desc"] for a in c["articles"] if a["desc"]), key=len, reverse=True)
    t = LEAD_TAG.sub("", BYLINE.sub(" ", descs[0] if descs else "")).strip(" .=")
    t = re.sub(r"^[^가-힣A-Za-z0-9'‘\"“]+", "", t)
    return (t[:118] + "…") if len(t) > 120 else t


def season(c: dict) -> str:
    text = (" ".join(strip_tags(a["title"]) for a in c["articles"][:6]) + " " + c["desc"]).upper()
    if any(k.upper() in text for k in XMAS):
        return "xmas"
    return "season" if any(k in text for k in SEASON) else "etc"


def dlabel(d: date) -> str:
    return f"{d.month}.{d.day}({WEEK[d.weekday()]})"


# ── 차트 (인라인 SVG) ───────────────────────────────────────────────
def cum_chart(cum: dict[str, list[int]], days: list[date]) -> str:
    W, H, L, R, T, B = 760, 330, 44, 118, 20, 40
    top = max(max(v) for v in cum.values())
    ymax = max(4, -(-top // 4) * 4)
    x = lambda i: L + i * (W - L - R) / max(len(days) - 1, 1)          # 매월 2일은 하루치뿐
    y = lambda v: T + (H - T - B) * (1 - v / ymax)
    g = []
    for k in range(0, ymax + 1, ymax // 4):
        g.append(f'<line x1="{L}" x2="{W-R}" y1="{y(k):.1f}" y2="{y(k):.1f}" stroke="#E4DFD2" stroke-width="1"/>'
                 f'<text x="{L-10}" y="{y(k)+4:.1f}" text-anchor="end" class="ax">{k}</text>')
    for i, d in enumerate(days):
        if i % 2 == 0 or i == len(days) - 1:
            g.append(f'<text x="{x(i):.1f}" y="{H-14}" text-anchor="middle" class="ax">{d.month}.{d.day}</text>')
    ends = sorted(((v[-1], co) for co, v in cum.items()), reverse=True)
    placed: list[float] = []
    for co in ORDER:
        v = cum[co]; c = COLOR[co]; w = 4 if co == "세븐일레븐" else 2.5
        pts = " ".join(f"{x(i):.1f},{y(n):.1f}" for i, n in enumerate(v))
        g.append(f'<polyline points="{pts}" fill="none" stroke="{c}" stroke-width="{w}" stroke-linejoin="round" stroke-linecap="round"/>')
        g.append(f'<circle cx="{x(len(v)-1):.1f}" cy="{y(v[-1]):.1f}" r="5" fill="{c}" stroke="#fff" stroke-width="2"/>')
    for val, co in ends:                         # 끝 라벨 겹침 방지
        ly = y(val) + 5
        while any(abs(ly - p) < 17 for p in placed):
            ly += 17
        placed.append(ly)
        g.append(f'<text x="{W-R+12}" y="{ly:.1f}" class="lab" fill="{COLOR[co]}">{LABEL[co]} <tspan class="labn">{val}</tspan></text>')
    return f'<svg viewBox="0 0 {W} {H}" class="chart" role="img" aria-label="월간 누적 보도자료 건수">{"".join(g)}</svg>'


def heat_cell(n: int, color: str) -> str:
    if not n:
        return '<td class="hc"><span class="z">·</span></td>'
    op = min(1, .28 + .36 * n)
    return f'<td class="hc"><span class="dotn" style="background:{color};opacity:{op:.2f}">{n}</span></td>'


# ── 본체 ──────────────────────────────────────────────────────────
def build(raw: Path, out: Path) -> dict:
    rows = load(raw)
    clusters = cluster(rows)
    for c in clusters:
        c["summary"] = summary(c); c["season"] = season(c)
    rel = releases(rows, MIN_OUTLETS)
    classify(rel, rows)                 # 내용 일치 기준으로 직접 게재 / 종합기사 / 검토 필요 / 제외 분류
    taken = {id(a) for c in rel for k in ("seeds", "articles") for a in c[k]}
    taken |= {id(it["r"]) for c in rel for k in ("roundup", "review", "excluded") for it in c[k]}
    for c in rel:
        c["outlets"] = c["count"]       # 이후 지표는 '직접 게재 기사 수'(매체별 개별 집계)
        c["summary"] = summary(c); c["season"] = season(c)
    clusters = rel + [c for c in clusters if c["outlets"] < MIN_OUTLETS and not any(id(a) in taken for a in c["articles"])]

    # 1) 오늘 구간 (12/13 00:00 ~ 12/14 06:00): 그날 배포가 시작된 회사별 보도자료와, 같은 자료를 다룬 기사 수
    win = [c for c in clusters if TODAY_FROM <= c["first"] < TODAY_TO]
    today = [c for c in win if c["outlets"] >= MIN_OUTLETS or c["first"].date() == ISSUE]
    for c in win:                       # 같은 날 같은 회사의 낱건 기사는 그날 보도자료에 합침
        if c in today or c in rel:
            continue
        ck = core(c["title"]) - ALIASES
        main = next((m for m in today if m["company"] == c["company"] and m["first"].date() == c["first"].date()
                     and any(len(shared(ck, core(a["title"]) - ALIASES)) >= 2 for a in m["articles"])), None)
        if main:
            main["articles"] += c["articles"]
    for c in today:
        arts = [a for a in c["articles"] if a["dt"] < TODAY_TO]
        c["w_count"] = len(arts)
        c["w_outlets"] = len({a["host"].removeprefix("www.").removeprefix("m.") for a in arts})
        c.setdefault("n_roundup", 0); c.setdefault("n_review", 0)
    by_today = {co: sorted([c for c in today if c["company"] == co], key=lambda c: c["first"]) for co in ORDER}

    # 2) 12/1 ~ 12/13 누적
    days = [CUM_FROM.date() + timedelta(days=i) for i in range((CUM_TO - CUM_FROM).days)]
    period = [c for c in rel if CUM_FROM <= c["first"] < CUM_TO]
    daily = {co: Counter(c["first"].date() for c in period if c["company"] == co) for co in ORDER}
    cum = {}
    for co in ORDER:
        s, acc = 0, []
        for d in days:
            s += daily[co][d]; acc.append(s)
        cum[co] = acc
    tot = {co: cum[co][-1] for co in ORDER}
    avg_out = {co: (sum(c["outlets"] for c in period if c["company"] == co) / tot[co]) if tot[co] else 0 for co in ORDER}

    # 3) 크리스마스 · 연말
    sea = {co: Counter(c["season"] for c in period if c["company"] == co) for co in ORDER}
    xmas_list = sorted([c for c in period if c["season"] == "xmas"], key=lambda c: c["first"])

    # 4) 주제
    topics = {co: Counter(c["topic"] for c in period if c["company"] == co) for co in ORDER}
    topic_names = [t for t in TOPIC_COLOR if any(topics[co][t] for co in ORDER)]


    # 6) 확산력 TOP
    top5 = sorted(period, key=lambda c: (-c["outlets"], c["first"]))[:5]

    # 7) 리스크
    risks = sorted([c for c in cluster(rows, risk_of) if c["outlets"] >= 5 and CUM_FROM <= c["first"] < TODAY_TO],
                   key=lambda c: -c["outlets"])

    # 8) 세븐일레븐 체크포인트 (데이터에서 자동 생성)
    rank = sorted(ORDER, key=lambda co: (-tot[co], co != "세븐일레븐"))
    srank = rank.index("세븐일레븐") + 1
    arank = sorted(ORDER, key=lambda co: -avg_out[co]).index("세븐일레븐") + 1
    xr = {co: (sea[co]["xmas"] / tot[co] * 100 if tot[co] else 0) for co in ORDER}
    points = []
    lead = rank[0]
    ties = [co for co in ORDER if co != "세븐일레븐" and tot[co] == tot["세븐일레븐"]]
    if tot["세븐일레븐"] == tot[lead] and ties:
        points.append(f"{CUM_FROM.month}월 누적 보도자료 <b>{tot['세븐일레븐']}건으로 {' · '.join(LABEL[t] for t in ties)}와 공동 1위</b>입니다. "
                      f"다만 건당 게재 기사 수는 {LABEL[max(ties, key=lambda t: avg_out[t])]}가 더 많습니다." if any(avg_out[t] > avg_out['세븐일레븐'] for t in ties)
                      else f"{CUM_FROM.month}월 누적 보도자료 <b>{tot['세븐일레븐']}건으로 공동 1위</b>입니다.")
    elif lead == "세븐일레븐":
        points.append(f"{CUM_FROM.month}월 누적 보도자료 <b>{tot['세븐일레븐']}건으로 4사 중 1위</b>입니다.")
    else:
        points.append(f"{CUM_FROM.month}월 누적 보도자료는 <b>{tot['세븐일레븐']}건(4사 중 {srank}위)</b>으로, 1위 {LABEL[lead]}({tot[lead]}건)와 "
                      f"{tot[lead]-tot['세븐일레븐']}건 차이입니다.")
    points.append(f"건당 평균 <b>{avg_out['세븐일레븐']:.1f}건</b>이 게재됐습니다(4사 중 {arank}위). "
                  f"가장 많이 퍼진 자료는 ‘{e(max((c for c in period if c['company']=='세븐일레븐'), key=lambda c: c['outlets'])['title'][7:40].strip(' ,'))}…’"
                  f"({max(c['outlets'] for c in period if c['company']=='세븐일레븐')}건)입니다." if tot["세븐일레븐"] else "")
    xs = sorted(ORDER, key=lambda co: -xr[co])
    if ISSUE.month == 12 and ISSUE.day <= 24:
        points.append(f"크리스마스 연관 비중은 세븐일레븐 <b>{xr['세븐일레븐']:.0f}%</b>, 가장 높은 곳은 {LABEL[xs[0]]} {xr[xs[0]]:.0f}%입니다. "
                      "성탄 전까지 크리스마스 소재 배포 여지가 있습니다.")
    sang = [co for co in ORDER if any(c["topic"] == "상생 · ESG" and "가맹" in c["title"] + c["desc"]
                                      for c in period if c["company"] == co)]
    if sang and "세븐일레븐" not in sang:
        points.append(f"{' · '.join(LABEL[s] for s in sang)}가 가맹점 상생안을 발표했습니다. "
                      "수집 기간 중 세븐일레븐 상생안 보도자료는 없어 <b>비교 보도에 대비</b>가 필요합니다.")
    if risks:
        r0 = risks[0]
        points.append(f"경쟁사 리스크: {LABEL[r0['company']]} ‘{e(strip_tags(r0['title'])[:30])}…’ 이슈가 "
                      f"{r0['outlets']}개 매체에 보도됐습니다. 유사 상품 · 고객정보 관리 점검 포인트입니다.")
    points = [p for p in points if p]

    ctx = dict(rel_all=rel, today=by_today, today_n=len(today), days=days, cum=cum, tot=tot, avg_out=avg_out, sea=sea,
               xmas_list=xmas_list, topics=topics, topic_names=topic_names, period=period, period_n=len(period), top5=top5, risks=risks, points=points, daily=daily,
               raw_n=len(rows))
    out.write_text(render(ctx))
    return ctx


def render(x: dict) -> str:
    days = x["days"]
    # ── 상단: 오늘의 보도자료
    cols = []
    for co in ORDER:
        items = x["today"][co]
        lis = []
        for c in items:
            lis.append(f'''<a class="rel" href="{e(c['url'])}" target="_blank" rel="noopener">
              <div class="rel-top"><div class="mbig"><b>{c['w_count']}</b><span>건 게재</span><small>종합 {c['n_roundup']} · 검토 {c['n_review']}</small></div>
                <div class="rel-meta"><span class="t">{c['first']:%m.%d %H:%M} 첫 보도</span><span class="tp">{e(c['topic'])}</span>{'<span class="xm">크리스마스</span>' if c['season']=='xmas' else ''}</div></div>
              <div class="rel-title">{e(c['title'])}</div>
              <div class="rel-sum">{e(c['summary'])}</div>
              <div class="rel-foot"><span class="go">원문 보기 →</span></div></a>''')
        if not lis:
            lis.append('<div class="empty">집계 구간 내 보도자료 없음</div>')
        arts = sum(c["w_count"] for c in items)
        cols.append(f'''<div class="co" style="--c:{COLOR[co]}">
          <div class="co-head"><span class="co-name">{LABEL[co]}</span><span class="co-n">{len(items)}<small>건</small><em>기사 {arts}건</em></span></div>
          {''.join(lis)}</div>''')

    # ── 누적 랭킹
    rank_rows = []
    for co in sorted(ORDER, key=lambda c: (-x["tot"][c], -x["avg_out"][c])):
        rk = 1 + sum(x["tot"][o] > x["tot"][co] for o in ORDER)          # 동점이면 같은 순위
        rank_rows.append(f'''<tr class="{'me' if co=='세븐일레븐' else ''}"><td class="rk">{rk}</td>
          <td><span class="sw" style="background:{COLOR[co]}"></span>{LABEL[co]}</td>
          <td class="num">{x['tot'][co]}</td><td class="num">{x['tot'][co]/len(days):.1f}</td><td class="num">{x['avg_out'][co]:.1f}</td></tr>''')

    heat = ''.join(f'<tr><th><span class="sw" style="background:{COLOR[co]}"></span>{LABEL[co]}</th>'
                   + ''.join(heat_cell(x["daily"][co][d], COLOR[co]) for d in days) + '</tr>' for co in ORDER)
    heat_head = ''.join(f'<th class="{"we" if d.weekday()>=5 else ""}">{d.day}<br><small>{WEEK[d.weekday()]}</small></th>' for d in days)

    # ── 크리스마스 비중
    xbars = []
    for co in ORDER:
        s, t = x["sea"][co], x["tot"][co] or 1
        xm, se, et = s["xmas"], s["season"], s["etc"]
        seg = lambda n, cls, lab: (f'<span class="seg {cls}" style="width:{n/t*100:.2f}%">{lab if n/t>=.12 else ""}</span>' if n else "")
        xbars.append(f'''<div class="xrow"><div class="xname"><span class="sw" style="background:{COLOR[co]}"></span>{LABEL[co]}</div>
          <div class="xbar">{seg(xm,'s-x',f'{xm/t*100:.0f}%')}{seg(se,'s-s',f'{se/t*100:.0f}%')}{seg(et,'s-e',f'{et/t*100:.0f}%')}</div>
          <div class="xval"><b>{xm/t*100:.0f}%</b><small>{xm}/{x['tot'][co]}건</small></div></div>''')
    xlist = ''.join(f'<li><span class="sw" style="background:{COLOR[c["company"]]}"></span><span class="d">{c["first"]:%m.%d}</span>{e(c["title"])}</li>'
                    for c in x["xmas_list"]) or '<li>해당 없음</li>'

    # ── 주제 구성
    tbars = []
    for co in ORDER:
        t = x["tot"][co] or 1
        segs = ''.join(f'<span class="seg" title="{n_} {x["topics"][co][n_]}건" style="width:{x["topics"][co][n_]/t*100:.2f}%;background:{TOPIC_COLOR[n_]}">'
                       f'{x["topics"][co][n_] if x["topics"][co][n_]/t>=.1 else ""}</span>' for n_ in x["topic_names"] if x["topics"][co][n_])
        main = x["topics"][co].most_common(1)
        tbars.append(f'<div class="xrow"><div class="xname"><span class="sw" style="background:{COLOR[co]}"></span>{LABEL[co]}</div>'
                     f'<div class="xbar">{segs}</div><div class="xval"><small>최다</small><b class="tb">{e(main[0][0]) if main else "-"}</b></div></div>')
    tleg = ''.join(f'<span><i style="background:{TOPIC_COLOR[n]}"></i>{e(n)}</span>' for n in x["topic_names"])

    # ── 주제 × 회사 표
    period = x["period"]
    trs = []
    for tn in x["topic_names"]:
        cells = ''.join(heat_cell(x["topics"][co][tn], COLOR[co]) for co in ORDER)
        n = sum(x["topics"][co][tn] for co in ORDER)
        ex = next((c["title"] for c in sorted(period, key=lambda c: -c["outlets"]) if c["topic"] == tn), "")
        trs.append(f'<tr><th><i style="background:{TOPIC_COLOR[tn]}"></i>{e(tn)}<small>{e(ex[:34])}…</small></th>{cells}<td class="tsum">{n}</td></tr>')
    tmat = ''.join(trs)
    tmat_head = ''.join(f'<th><span class="sw" style="background:{COLOR[co]}"></span>{LABEL[co]}</th>' for co in ORDER)

    top5 = ''.join(f'''<li><span class="no">{i+1:02d}</span><div><div class="tt"><span class="pill" style="background:{COLOR[c['company']]}">{LABEL[c['company']]}</span>{e(c['title'])}</div>
        <div class="bar"><span style="width:{c['outlets']/x['top5'][0]['outlets']*100:.1f}%;background:{COLOR[c['company']]}"></span></div></div>
        <div class="cnt">{c['outlets']}<small>건</small></div></li>''' for i, c in enumerate(x["top5"]))
    risks = ''.join(f'''<li><span class="pill" style="background:{COLOR[c['company']]}">{LABEL[c['company']]}</span>
        <div class="rt">{e(strip_tags(c['title']))}<small>{c['first']:%m.%d} 첫 보도 · {c['count']}건 기사</small></div><div class="cnt r">{c['outlets']}<small>개 매체</small></div></li>'''
                    for c in x["risks"]) or '<li>해당 기간 주요 리스크 보도 없음</li>'
    points = ''.join(f'<li><span class="pn">{i+1}</span><p>{p}</p></li>' for i, p in enumerate(x["points"]))

    total_today = x["today_n"]
    seven_today = len(x["today"]["세븐일레븐"])
    return fill(
        logo=img("logo"), cast=img("cast-group"), c1=img("part1"), c3=img("part3"), c6=img("part6"), c5=img("part5"),
        date=f"{ISSUE.month}.{ISSUE.day:02d}", wd=WEEK[ISSUE.weekday()], total_today=total_today, seven_today=seven_today,
        win=f"{TODAY_FROM:%m.%d %H:%M} ~ {TODAY_TO:%m.%d %H:%M}", cols=''.join(cols),
        cum_chart=cum_chart(x["cum"], days), rank_rows=''.join(rank_rows), heat=heat, heat_head=heat_head,
        period_n=x["period_n"], xbars=''.join(xbars), xlist=xlist, tbars=''.join(tbars), tleg=tleg,
        tmat=tmat, tmat_head=tmat_head, today_arts=sum(c["w_count"] for v in x["today"].values() for c in v),
        top5=top5, risks=risks, points=points, raw_n=f"{x['raw_n']:,}", min_out=MIN_OUTLETS,
        vol=ISSUE.strftime("%y%m%d"), cum_lab=cum_lab(), month=CUM_FROM.month, ndays=len(days),
        today_lab=f"{TODAY_FROM.month}.{TODAY_FROM.day} 00:00 ~ {TODAY_TO.month}.{TODAY_TO.day} {CUTOFF_HOUR:02d}:00",
        agg_lab=f"{CUM_FROM.month}.{CUM_FROM.day} 00:00 ~ {TODAY_TO.month}.{TODAY_TO.day} {CUTOFF_HOUR:02d}:00",
        cutoff=f"{CUTOFF_HOUR:02d}:00", iso=ISSUE.isoformat(), iso_lab=f"{ISSUE.month}.{ISSUE.day} ({WEEK[ISSUE.weekday()]})",
        updated=datetime.now(KST).strftime("%Y.%m.%d %H:%M"))


def cum_lab() -> str:
    end = CUM_TO - timedelta(days=1)
    return f"{CUM_FROM.month}.{CUM_FROM.day}~{end.month}.{end.day}"


WEB_FONT = ("https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css",
            "https://cdn.jsdelivr.net/npm/pretendard@1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css")


def web_version(page: str) -> str:
    """외부 공개용: 회사 로고·캐릭터 이미지는 빼고 내용만."""
    page = page.replace(*WEB_FONT)
    page = re.sub(r'<img class="logo"[^>]*>', '<div class="wordmark">PR DAILY</div>', page)
    return re.sub(r'<img [^>]*src="data:image[^"]*"[^>]*>', "", page)


def fill(**kw) -> str:
    t = TEMPLATE
    for k, v in kw.items():
        t = t.replace("%%" + k + "%%", str(v))
    return t


TEMPLATE = open(Path(__file__).with_name("template.html"), encoding="utf-8").read()

if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="발행일 YYYY-MM-DD (기본: 오늘)")
    ap.add_argument("--raw", default=str(Path(__file__).with_name("raw.json")))
    ap.add_argument("--out")
    ap.add_argument("--web", action="store_true", help="로고·캐릭터 없는 공개용 버전")
    ap.add_argument("--archive", help="날짜별 보관 폴더: 같은 페이지를 폴더/YYYY-MM-DD.html 로도 저장하고 dates.json 갱신")
    a = ap.parse_args()
    set_dates(date.fromisoformat(a.date) if a.date else datetime.now(KST).date())
    out = Path(a.out) if a.out else ROOT / "output" / f"pr_dashboard_{ISSUE:%Y%m%d}.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    ctx = build(Path(a.raw), out)
    if a.web:
        out.write_text(web_version(out.read_text(encoding="utf-8")), encoding="utf-8")
    if a.archive:
        arc = Path(a.archive); arc.mkdir(parents=True, exist_ok=True)
        (arc / f"{ISSUE.isoformat()}.html").write_text(out.read_text(encoding="utf-8"), encoding="utf-8")
        from report import write_detail
        write_detail(ctx["rel_all"], arc, ISSUE, CUM_FROM, TODAY_TO)
        dates = sorted((f.stem for f in arc.glob("20??-??-??.html")), reverse=True)
        (arc / "dates.json").write_text(json.dumps({"dates": dates}), encoding="utf-8")
    print(out, "today", {k: len(v) for k, v in ctx["today"].items()}, "tot", ctx["tot"])
