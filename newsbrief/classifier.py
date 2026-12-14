"""중복 제거 · 지면 우선 정렬 · 4사 보도자료 감지 · 파트 분류 (규칙 기반, Claude가 한 번 더 보정)."""
from __future__ import annotations

import logging
import re
from datetime import date
from difflib import SequenceMatcher
from urllib.parse import urlparse

from .collector import Article, is_print_edition
from .config import COMPANIES, EXCLUDE_KEYWORDS, OPINION_MARKERS, PART_BY_NO, PARTS

log = logging.getLogger(__name__)
BRACKET_RE = re.compile(r"^\s*[\[<【(][^\]>】)]{1,20}[\]>】)]\s*")
NON_WORD_RE = re.compile(r"[^0-9A-Za-z가-힣]")
ONLINE_MAX_PER_PART = {1: 5}     # 파트별 온라인(비지면) 기사 최대 수 — 지면 기사 중심 (기본 3)
RELEASE_MAX_PER_COMPANY = 3


def strip_tags(title: str) -> str:
    t = title
    for _ in range(3):                      # [단독][종합] 같은 말머리 제거
        t = BRACKET_RE.sub("", t)
    return t.strip(" \"'“”‘’")


def norm_title(title: str) -> str:
    return NON_WORD_RE.sub("", strip_tags(title)).lower()


def bigrams(key: str) -> set[str]:
    return {key[i:i + 2] for i in range(len(key) - 1)}


def similar(a: str, b: str, threshold: float) -> bool:
    """정규화된 제목 a, b가 같은 사건을 다루는지: 글자 2-gram 겹침 계수 또는 순서 유사도."""
    if a == b:
        return True
    ga, gb = bigrams(a), bigrams(b)
    if ga and gb and len(ga & gb) / min(len(ga), len(gb)) >= threshold:
        return True
    return SequenceMatcher(None, a, b).ratio() >= 0.72


QUOTE_RE = re.compile(r"[‘'“\"]([^’'”\"]{2,20})[’'”\"]")


def quoted(title: str) -> set[str]:
    """제목 속 따옴표 안 상품·캠페인명 ('음mmm!' 등)."""
    return {NON_WORD_RE.sub("", q).lower() for q in QUOTE_RE.findall(title)} - {""}


def norm_url(url: str) -> str:
    p = urlparse(url)
    return f"{p.hostname}{p.path}?{p.query}".rstrip("/?").lower()


def _has(text: str, words: tuple[str, ...]) -> bool:
    for w in words:
        if w.startswith("^"):                            # '^정부': 단어 첫머리일 때만 ('의정부' 제외)
            if re.search(rf"(?<![가-힣]){re.escape(w[1:])}", text):
                return True
            continue
        if re.fullmatch(r"[A-Za-z0-9]+", w):            # 영문 키워드(CU 등)는 단어 경계로 검사
            if re.search(rf"(?<![A-Za-z]){re.escape(w)}(?![A-Za-z])", text):
                return True
        elif w in text:
            return True
    return False


def _count(text: str, words: tuple[str, ...]) -> int:
    n = 0
    for w in words:
        if re.fullmatch(r"[A-Za-z0-9]+", w):
            n += len(re.findall(rf"(?<![A-Za-z]){re.escape(w)}(?![A-Za-z])", text))
        else:
            n += text.count(w)
    return n


def _match(no: int, text: str) -> bool:
    part = PART_BY_NO[no]
    if _has(text, part.keywords):
        return True
    return bool(part.combo and _has(text, part.combo[0]) and _has(text, part.combo[1]))


def _match_article(no: int, a: Article) -> bool:
    """제목에 키워드가 있으면 해당 (본문 속 한두 번 언급된 기사는 제외)."""
    return _match(no, a.title)


ALIASES = {alias.lower() for _, aliases in COMPANIES for alias in aliases}


def release_company(title: str) -> str:
    """보도자료형 제목(회사명이 주어로 맨 앞)이면 회사명을 돌려준다. 예) 'GS25, ○○ 출시'"""
    t = strip_tags(title)
    for name, aliases in COMPANIES:
        for alias in aliases:
            if re.match(rf"{re.escape(alias)}(?![A-Za-z0-9가-힣])", t) and not \
                    re.match(rf"{re.escape(alias)}\s*(?:점주|가맹점|매장|에서)", t):
                return name
    return ""


def assign_part(a: Article) -> int:
    """우선순위: 편의점 > 롯데 > 오피니언 > 대관 > 유통 > 경제·사회 > 사회공헌.
    어느 파트 키워드에도 맞지 않거나 스포츠·연예 기사면 0(제외)."""
    if _has(a.title, EXCLUDE_KEYWORDS):
        return 0
    if _match_article(1, a):
        return 1
    if _match_article(2, a):
        return 2
    if any(m in a.title for m in OPINION_MARKERS):      # 오피니언은 우리 관심 주제일 때만
        return 6 if any(_match(n, a.title) for n in (3, 4, 5)) else 0
    for no in (5, 3, 4, 6):
        if _match_article(no, a):
            return no
    return 0


def page_priority(a: Article) -> tuple:
    return (0 if a.print_edition else 1, -a.coverage, -a.published.timestamp())


# ── 같은 사건 판별 (매체마다 제목을 다르게 단 기사 묶기) ──────────────────────
PARTICLE = re.compile(r"(으로|에서|에게|까지|부터|에도|이다|하고|했다|한다|은|는|이|가|을|를|의|에|도|로|과|와|서)$")
STOP = {"출시","확대","강화","도입","진행","개최","선보여","선보인다","공략","수요","내년","올해","오늘","추진","발표","지원",
        "상향","인상","하락","상승","급락","급등","논란","우려","전망","기대","비상","대비","본격","본격화","나선다","나서",
        "사설","칼럼","단독","종합","속보","포토","만에","이후","관련","위해","통해","최대","최고","역대","첫","새해","연말",
        "기업","업계","시장","정부","한국","국내","서울","대한","이번","지난","가운데","이유","무슨","제품","서비스","고객","소비자"}
WORD = re.compile(r"[가-힣A-Za-z0-9%]+")
def core(title: str) -> set[str]:
    out=set()
    for w in WORD.findall(strip_tags(title)):
        w=PARTICLE.sub("",w) if len(w)>2 else w
        if len(w)>=2 and w not in STOP and not w.isdigit(): out.add(w.lower())
    return out
def shared(A: set[str], B: set[str], prefix: bool = False) -> list[str]:
    """A, B에서 같은(또는 한쪽이 다른 쪽을 포함하는) 핵심 단어 목록. prefix=True면 앞 2글자 일치도 인정."""
    out, used = [], set()
    for a in sorted(A, key=lambda w: (-len(w), w)):          # 긴 단어부터, 순서 고정
        for b in sorted(B, key=lambda w: (-len(w), w)):
            if b in used:
                continue
            if a == b or a in b or b in a or (prefix and a[:2] == b[:2] and re.match(r"[가-힣]{2}", a)):
                out.append(a if len(a) <= len(b) else b)
                used.add(b)
                break
    return out


def same_event(a: set[str], b: set[str]) -> bool:
    """핵심 단어가 3개 이상 겹치거나, 2개 겹치면서 숫자 포함 단어(714만 등)도 같으면 같은 사건."""
    common = shared(a, b)
    if len(common) >= 3:
        return True
    # 2개만 겹치면: 숫자(714만 등)나 3글자 이상 고유명사(롯데슈퍼·올리브영 등)가 포함돼야 같은 사건
    return len(common) >= 2 and any(re.search(r"\d", x) or len(x) >= 3 for x in common)


def same_lead(dk: str, o: Article) -> bool:
    """두 기사 첫 문장(검색 결과 요약문)이 거의 같으면 같은 기사(통신사 전재 등)."""
    ok = NON_WORD_RE.sub("", o.description)[:80]
    if len(ok) <= 30:
        return False
    ga, gb = bigrams(dk), bigrams(ok)
    return len(ga & gb) / min(len(ga), len(gb)) >= 0.6


def dedupe(articles: list[Article], threshold: float = 0.5) -> list[Article]:
    """같은 URL 또는 같은 사건(제목 유사)의 기사는 하나만 남긴다.
    지면 기사를 우선 대표로 남기고, 같은 내용을 보도한 매체 수를 coverage에 기록한다."""
    kept: list[Article] = []
    seen_urls: set[str] = set()
    keys: list[tuple[str, set[str], Article]] = []
    # 대표 기사 우선순위: 4사 보도자료 > 지면 > 최신
    for a in sorted(articles, key=lambda x: (0 if x.company else 1, 0 if x.print_edition else 1,
                                             -x.published.timestamp())):
        u = norm_url(a.url)
        if u in seen_urls:
            continue
        seen_urls.add(u)
        k = norm_title(a.title)
        if not k:
            continue
        dk = NON_WORD_RE.sub("", a.description)[:80]
        ck = core(a.title)
        dup = next((o for ok, oc, o in keys if similar(k, ok, threshold) or same_event(ck, oc)
                    or (len(dk) > 30 and same_lead(dk, o))), None)
        if dup is not None:
            if a.press != dup.press:
                dup.coverage += 1
            continue
        keys.append((k, ck, a))
        kept.append(a)
    log.info("중복 제거: %d건 → %d건", len(articles), len(kept))
    return kept


def classify(articles: list[Article], issue: date) -> list[Article]:
    """지면 여부 · 보도자료 회사 · 파트를 표시한다 (part 0 = 제외)."""
    for a in articles:
        a.print_edition = is_print_edition(a.press, a.published, issue)
        a.company = release_company(a.title)
        a.part = 1 if a.company else assign_part(a)
    return [a for a in articles if a.part]


def select(articles: list[Article]) -> tuple[dict[str, list[Article]], dict[int, list[Article]]]:
    """(4사 보도자료, 파트별 기사)로 나눠 지면 우선으로 고른다."""
    releases: dict[str, list[Article]] = {name: [] for name, _ in COMPANIES}
    by_part: dict[int, list[Article]] = {p.no: [] for p in PARTS}
    online: dict[int, int] = {p.no: 0 for p in PARTS}
    for a in sorted(articles, key=page_priority):
        if a.company:
            k = norm_title(a.title)
            ck = core(a.title) - ALIASES
            same = next((o for o in releases[a.company]
                         if similar(k, norm_title(o.title), 0.35) or quoted(a.title) & quoted(o.title)
                         or shared(ck, core(o.title) - ALIASES, prefix=True)), None)
            if same is not None:                       # 같은 보도자료를 다르게 제목 단 기사 → 하나로
                same.coverage += a.coverage
            elif len(releases[a.company]) < RELEASE_MAX_PER_COMPANY:
                releases[a.company].append(a)
            continue
        if a.part not in by_part or len(by_part[a.part]) >= PART_BY_NO[a.part].max_items:
            continue
        if not a.print_edition:
            if online[a.part] >= ONLINE_MAX_PER_PART.get(a.part, 3):
                continue
            online[a.part] += 1
        by_part[a.part].append(a)
    for name in releases:                                  # 보도자료는 최신순
        releases[name].sort(key=lambda x: x.published, reverse=True)
    return releases, by_part
