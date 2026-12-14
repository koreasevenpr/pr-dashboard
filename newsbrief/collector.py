"""뉴스 수집 — 네이버 뉴스 검색 API(권장) / Google 뉴스 RSS(키 없을 때 대체)."""
from __future__ import annotations

import html
import json
import logging
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta
from email.utils import parsedate_to_datetime

import requests

from .config import (COMPANIES, CUTOFF_HOUR, KST, PARTS, PRINT_EDITION, Part, Settings, press_from_name,
                     press_from_url)

log = logging.getLogger(__name__)
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
TAG_RE = re.compile(r"<[^>]+>")


@dataclass
class Article:
    title: str
    url: str
    press: str
    published: datetime
    description: str = ""
    part: int = 0
    query: str = ""
    body: str = ""
    summary: list[str] = field(default_factory=list)
    summary_source: str = ""           # "claude" | "extractive" | "snippet" | "none"
    print_edition: bool = False        # 지면(조간·석간) 기사 추정 여부
    coverage: int = 1                  # 같은 내용을 보도한 매체 수 (중복 제거 시 집계)
    company: str = ""                  # 편의점 4사 보도자료일 때 회사명

    @property
    def time_label(self) -> str:
        return self.published.astimezone(KST).strftime("%m.%d %H:%M")


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(TAG_RE.sub("", text or ""))).strip()


def _get(url: str, *, params=None, headers=None, timeout=10, tries=3) -> requests.Response:
    """간단한 재시도(지수 백오프) 포함 GET."""
    last: Exception | None = None
    for i in range(tries):
        try:
            r = requests.get(url, params=params, headers={"User-Agent": UA, **(headers or {})}, timeout=timeout)
            if r.status_code == 429 or r.status_code >= 500:
                raise requests.HTTPError(f"HTTP {r.status_code}", response=r)
            r.raise_for_status()
            return r
        except requests.RequestException as e:  # 네트워크·서버 오류만 재시도
            last = e
            if isinstance(e, requests.HTTPError) and e.response is not None and 400 <= e.response.status_code < 500 \
                    and e.response.status_code != 429:
                break
            time.sleep(1.5 * (2 ** i))
    raise last  # type: ignore[misc]


# ── 네이버 뉴스 검색 API ────────────────────────────────────────────────
class NaverCollector:
    # 2026.7.31부터 검색 API 신규 발급은 네이버 클라우드 플랫폼 'NAVER API HUB'에서만 가능 (헤더 방식도 다름)
    HUB_URL = "https://naverapihub.apigw.ntruss.com/search/v1/news"
    LEGACY_URL = "https://openapi.naver.com/v1/search/news.json"     # 예전 개발자센터 키

    def __init__(self, settings: Settings):
        if settings.naver_api == "devcenter":
            self.URL = self.LEGACY_URL
            self.headers = {"X-Naver-Client-Id": settings.naver_client_id,
                            "X-Naver-Client-Secret": settings.naver_client_secret}
        else:
            self.URL = self.HUB_URL
            self.headers = {"X-NCP-APIGW-API-KEY-ID": settings.naver_client_id,
                            "X-NCP-APIGW-API-KEY": settings.naver_client_secret}

    def search(self, query: str, since: datetime, until: datetime, part: Part) -> list[Article]:
        out: list[Article] = []
        for start in range(1, 1000, 100):            # 최신순 최대 1,000건 (API 상한)
            r = _get(self.URL, params={"query": query, "display": 100, "start": start, "sort": "date"},
                     headers=self.headers)
            items = r.json().get("items", [])
            stop = False
            for it in items:
                pub = parsedate_to_datetime(it["pubDate"])
                if pub < since:
                    stop = True
                    continue
                if pub > until:
                    continue
                url = it.get("originallink") or it.get("link")
                press = press_from_url(url)
                if not press:                          # 21개 매체 외 제외
                    continue
                out.append(Article(clean(it["title"]), url, press, pub, clean(it.get("description")),
                                   part=part.no, query=query))
            if stop or len(items) < 100:
                break
        return out


# ── Google 뉴스 RSS (API 키 없이 동작하는 대체 경로) ─────────────────────
# 공개 RSS 피드만 사용. 링크는 Google 뉴스 경유 주소라 클릭하면 원문으로 이동하지만,
# 본문 추출·AI 요약은 불가 → 운영 시에는 네이버 뉴스 검색 API(공식·무료) 사용을 권장.
class GoogleNewsCollector:
    URL = "https://news.google.com/rss/search"

    def search(self, query: str, since: datetime, until: datetime, part: Part) -> list[Article]:
        q = f"{query} after:{(since - timedelta(days=1)):%Y-%m-%d} before:{(until + timedelta(days=1)):%Y-%m-%d}"
        r = _get(self.URL, params={"q": q, "hl": "ko", "gl": "KR", "ceid": "KR:ko"})
        root = ET.fromstring(r.content)
        out: list[Article] = []
        for item in root.iter("item"):
            src = item.find("source")
            press = None
            if src is not None:
                press = press_from_url(src.get("url", "")) or press_from_name(src.text or "")
            if not press:
                continue
            pub = parsedate_to_datetime(item.findtext("pubDate"))
            if pub < since or pub > until:
                continue
            title = clean(item.findtext("title") or "")
            title = re.sub(r"\s+-\s+[^-]+$", "", title)            # 끝의 ' - 언론사' 제거
            out.append(Article(title, item.findtext("link") or "", press, pub, "", part=part.no, query=query))
        return out


def save_raw(articles: list[Article], path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [dict(title=a.title, url=a.url, press=a.press, published=a.published.isoformat(),
                 description=a.description, part=a.part, query=a.query) for a in articles]
    path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")


def load_raw(path) -> list[Article]:
    rows = json.loads(path.read_text(encoding="utf-8"))
    return [Article(r["title"], r["url"], r["press"], datetime.fromisoformat(r["published"]), r["description"],
                    part=r["part"], query=r["query"]) for r in rows]


def window(issue: date) -> tuple[datetime, datetime]:
    """발송일(issue) 기준 수집 구간: 직전 영업일 00:00 ~ 발송일 08:00 (월요일은 금요일 00:00부터)."""
    prev = issue - timedelta(days=1)
    while prev.weekday() >= 5:                       # 토·일 건너뛰기
        prev -= timedelta(days=1)
    since = datetime.combine(prev, dtime(0, 0), KST)
    until = datetime.combine(issue, dtime(CUTOFF_HOUR, 0), KST)
    return since, min(until, datetime.now(KST))


def is_print_edition(press: str, published: datetime, issue: date) -> bool:
    """지면 기사 추정: 조간은 발송일 00:00~06:59, 석간은 직전일 09:00~15:59에 온라인 게재되는 기사."""
    kind = PRINT_EDITION.get(press)
    t = published.astimezone(KST)
    if kind == "morning":
        return t.date() == issue and t.hour < 7
    if kind == "evening":
        return t.date() == issue - timedelta(days=1) and 9 <= t.hour < 16
    return False


def release_queries() -> list[str]:
    return [alias for _, aliases in COMPANIES for alias in aliases]


def collect(settings: Settings, since: datetime, until: datetime, source: str = "auto") -> list[Article]:
    use_naver = source == "naver" or (source == "auto" and settings.has_naver)
    collector = NaverCollector(settings) if use_naver else GoogleNewsCollector()
    log.info("수집 시작: %s (%s ~ %s)", "네이버 뉴스 API" if use_naver else "Google 뉴스 RSS",
             since.strftime("%m/%d %H:%M"), until.strftime("%m/%d %H:%M"))
    articles: list[Article] = []
    jobs = [(p, q) for p in PARTS for q in p.queries]
    jobs += [(PARTS[0], q) for q in release_queries() if q not in PARTS[0].queries]   # 4사 보도자료
    for part, q in jobs:
        try:
            found = collector.search(q, since, until, part)
            articles.extend(found)
            log.info("  Part %d · '%s' → %d건", part.no, q, len(found))
        except Exception as e:
            log.warning("  Part %d · '%s' 수집 실패: %s", part.no, q, e)
        time.sleep(0.15)
    return articles
