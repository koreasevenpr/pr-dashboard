"""4사 보도자료 대시보드용 수집: 네이버 뉴스 검색 API, 전체 매체 대상.

    .venv/bin/python prdash/collect.py                    # 오늘 기준 (이번 달 1일 ~ 오늘 06시)
    .venv/bin/python prdash/collect.py --date 2026-12-14
"""
from __future__ import annotations

import argparse, json, logging, sys, time
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from newsbrief.config import KST, Settings, press_from_url   # noqa: E402
from newsbrief.collector import NaverCollector, _get, clean  # noqa: E402

log = logging.getLogger("prdash.collect")
BASE = {
    "세븐일레븐": ["세븐일레븐", "코리아세븐", "세븐일레븐 출시", "세븐일레븐 편의점"],
    "CU": ["CU", "씨유", "BGF리테일", "CU 출시", "CU 편의점"],
    "GS25": ["GS25", "GS리테일", "GS25 출시", "GS25 편의점"],
    "이마트24": ["이마트24", "이마트24 출시"],
}
# 기사가 많은 브랜드는 검색 1회 상한(1,000건)에 걸려 월초까지 닿지 않으므로 주제어를 붙여 나눠 검색
TOPICS = ["할인", "행사", "상품", "협업", "크리스마스", "케이크", "도시락", "간편식", "디저트", "와인", "맥주", "주류",
          "앱", "택배", "배달", "상생", "가맹점", "점포", "기부", "캠페인", "이벤트", "한정", "프로모션", "1+1",
          "출시한다", "선보인다", "밝혔다", "라면", "삼각김밥", "커피", "빵", "아이스크림", "굿즈", "캐릭터", "콜라보",
          "연말", "겨울", "PB", "해외", "매출", "인기", "ESG", "친환경", "구독", "결제", "업계 최초", "단독"]
BRANDS = {"CU": ["CU", "씨유"], "GS25": ["GS25"], "세븐일레븐": ["세븐일레븐"], "이마트24": ["이마트24"]}


def window(issue: date, cutoff: int = 6) -> tuple[datetime, datetime]:
    y = issue - timedelta(days=1)
    return datetime(y.year, y.month, 1, tzinfo=KST), datetime(issue.year, issue.month, issue.day, cutoff, tzinfo=KST)


def collect_all(since: datetime, until: datetime) -> list[dict]:
    nc = NaverCollector(Settings())
    seen, rows = set(), []
    queries = [q for qs in BASE.values() for q in qs]
    queries += [f"{b} {t}" for bs in BRANDS.values() for b in bs for t in TOPICS]
    for q in queries:
        n = 0
        for start in range(1, 1000, 100):
            try:
                items = _get(nc.URL, params={"query": q, "display": 100, "start": start, "sort": "date"},
                             headers=nc.headers).json().get("items", [])
            except Exception as e:                  # 한 검색어 실패는 건너뛰고 계속
                log.warning("검색 실패 '%s': %s", q, e)
                break
            stop = False
            for it in items:
                pub = parsedate_to_datetime(it["pubDate"]).astimezone(KST)
                if pub < since:
                    stop = True
                    continue
                if pub > until:
                    continue
                url = it.get("originallink") or it.get("link")
                if url in seen:
                    continue
                seen.add(url)
                n += 1
                rows.append({"title": clean(it["title"]), "desc": clean(it.get("description")), "url": url,
                             "naver": it.get("link", ""), "pub": pub.isoformat(), "query": q,
                             "press": press_from_url(url) or "", "host": urlparse(url).hostname or ""})
            if stop or len(items) < 100:
                break
            time.sleep(0.08)
        log.info("'%s' +%d", q, n)
    return rows


def collect_extra(rows: list[dict], since: datetime, until: datetime) -> list[dict]:
    """2차 수집: 보도자료별 상품명·수치로 다시 검색 (제목에 브랜드가 없는 기사 보강)."""
    from analyze import KST as _K  # noqa: F401
    from match import releases, extra_queries
    for r in rows:
        r["dt"] = datetime.fromisoformat(r["pub"]).astimezone(KST)
    rel = releases(rows)
    nc = NaverCollector(Settings())
    seen = {r["url"] for r in rows}
    extra = []
    for q, c in extra_queries(rel):
        lo, hi = max(since, c["first"] - timedelta(hours=6)), min(until, c["first"] + timedelta(days=4))
        n = 0
        for start in (1, 101):
            try:
                items = _get(nc.URL, params={"query": q, "display": 100, "start": start, "sort": "sim"},
                             headers=nc.headers).json().get("items", [])
            except Exception as e:
                log.warning("검색 실패 '%s': %s", q, e)
                break
            for it in items:
                pub = parsedate_to_datetime(it["pubDate"]).astimezone(KST)
                url = it.get("originallink") or it.get("link")
                if not (lo <= pub <= hi) or url in seen:
                    continue
                seen.add(url); n += 1
                extra.append({"title": clean(it["title"]), "desc": clean(it.get("description")), "url": url,
                              "naver": it.get("link", ""), "pub": pub.isoformat(), "query": q, "extra": True,
                              "press": press_from_url(url) or "", "host": urlparse(url).hostname or ""})
            if len(items) < 100:
                break
            time.sleep(0.08)
        log.info("추가검색 '%s' +%d", q, n)
    for r in rows:
        for k in [k for k in r if k == "dt" or k.startswith("_")]:
            r.pop(k)
    return extra


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--date")
    ap.add_argument("--out", default=str(Path(__file__).with_name("raw.json")))
    a = ap.parse_args()
    issue = date.fromisoformat(a.date) if a.date else datetime.now(KST).date()
    since, until = window(issue)
    rows = collect_all(since, until)
    rows += collect_extra(rows, since, until)
    Path(a.out).write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    print(f"{since:%m/%d %H:%M} ~ {until:%m/%d %H:%M} · {len(rows)}건 → {a.out}")
