"""보도자료 판별 · 묶기 · 통계."""
from __future__ import annotations

import json, re, sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from newsbrief.classifier import (ALIASES, core, norm_title, quoted, release_company, shared, similar,  # noqa
                                  strip_tags)
from newsbrief.config import KST, COMPANIES  # noqa

ORDER = ["세븐일레븐", "CU", "GS25", "이마트24"]
OTHER = re.compile(r"^(?:세븐일레븐|코리아세븐|CU|씨유|BGF리테일|GS25|GS리테일|이마트24)\s*[·,/ㆍ]\s*"
                   r"(?:세븐일레븐|CU|GS25|이마트24|씨유|GS리테일|BGF리테일)")
NEG = ("논란", "사고", "피해", "갑질", "압수수색", "과징금", "제재", "소송", "노조", "파업", "적발", "리콜", "회수",
       "적자", "경찰", "혐의", "불매", "비판", "의혹", "해킹", "유출", "주가", "목표가", "증권", "투자의견", "영업익",
       "영업이익", "순이익", "실적", "지분", "주주", "배당", "공시", "강도", "흉기", "폭행", "숨져", "화재", "점주들", "식중독", "검출", "판매 중단", "판매중단", "폐기", "부적합", "세균", "이물",
       "속앓이", "울상", "비상", "속사정", "낼까", "브랜드평판", "평판", "철수", "숨 고르기", "방점", "영입", "인사", "털린", "도둑", "절도", "직원 폭", "?")
PARENT = {"BGF리테일": ("CU", "씨유", "편의점"), "GS리테일": ("GS25", "편의점"), "코리아세븐": ()}
CHRISTMAS = ("크리스마스", "성탄", "X-MAS", "XMAS", "X마스", "홀리데이", "산타", "트리", "케이크", "케익")
TOPICS = [  # (분류, 제목 키워드) — 앞에서부터 우선
    ("상생 · ESG", ("상생", "가맹", "경영주", "점주", "기부", "나눔", "후원", "ESG", "친환경", "탄소", "봉사", "지역 농", "농산물",
                   "취약", "장학", "캠페인", "안전", "협약", "CDP", "등급", "평가")),
    ("서비스 · 플랫폼", ("앱", "택배", "배달", "퀵커머스", "결제", "픽업", "구독", "멤버십", "서비스", "플랫폼", "AI", "키오스크", "무인")),
    ("해외 · 신사업", ("몽골", "말레이시아", "베트남", "카자흐", "캄보디아", "수출", "해외 진출", "해외 점포", "현지 법인")),
    ("협업 · 콜라보", ("협업", "콜라보", "컬래버", "손잡", "맞손", "제휴", "팝업", "pick", "픽")),
    ("판매 성과", ("만개", "만 개", "만병", "돌파", "1위", "팔았", "판매량", "매출", "완판", "성장")),
    ("할인 · 행사", ("할인", "행사", "1+1", "증정", "이벤트", "프로모션", "혜택", "특가", "반값", "경품", "페스티벌", "축제", "대전", "감사제", "쿠폰")),
    ("상품 출시", ("출시", "선보", "선봬", "신상", "론칭", "내놔", "단독", "한정")),
]


def load(path: Path) -> list[dict]:
    rows = json.loads(path.read_text())
    for r in rows:
        r["dt"] = datetime.fromisoformat(r["pub"]).astimezone(KST)
    return rows


def company_of(r: dict) -> str:
    t = strip_tags(r["title"])
    if OTHER.match(t) or re.match(r"^\S+\s*·", t) or t[:30].count(",") >= 2:
        return ""                                  # 여러 회사 묶은 기사
    if re.search(r"(?:\s|…|\.)(?:외|外)$", t):
        return ""                                  # '○○ 外' 신상품 모음 기사
    others = [a for n, al in COMPANIES for a in al if n != release_company(t)]
    if any(re.search(rf"(?<![A-Za-z]){re.escape(a)}(?![A-Za-z0-9])", t) for a in others):
        return ""                                  # 제목에 경쟁사도 나오면 비교·업계 기사
    co = release_company(t)
    if not co:
        return ""
    if any(n in t for n in NEG):
        return ""
    for parent, need in PARENT.items():   # 지주·법인명으로 시작하면 편의점 브랜드 얘기일 때만
        if t.startswith(parent) and need and not any(w in t + r["desc"] for w in need):
            return ""
    return co


def topic_of(title: str) -> str:
    for name, kws in TOPICS:
        if any(k.lower() in title.lower() for k in kws):
            return name
    return "기타"


def is_xmas(c: dict) -> bool:
    text = (c["title"] + " " + " ".join(a["title"] for a in c["articles"][:5]) + " " + c["desc"]).upper()
    return any(k.upper() in text for k in CHRISTMAS)


def cluster(rows: list[dict], pick=None) -> list[dict]:
    pick = pick or company_of
    clusters: list[dict] = []
    for r in sorted(rows, key=lambda x: x["dt"]):
        co = pick(r)
        if not co:
            continue
        k, ck, q = norm_title(r["title"]), core(r["title"]) - ALIASES, quoted(r["title"])
        lead = re.sub(r"[^가-힣A-Za-z0-9]", "", r["desc"])[:40]
        hit = None
        for c in clusters:
            if c["company"] != co or r["dt"] - c["last"] > timedelta(days=7):
                continue
            if r["dt"] - c["last"] > timedelta(hours=36):        # 36시간 넘게 떨어지면 같은 상품명일 때만
                if q and q & c["quoted"]:
                    hit = c
                    break
                continue
            if (any(similar(k, ok, 0.4) for ok in c["keys"]) or (q and q & c["quoted"])
                    or len(shared(ck, c["core"])) >= 2
                    or (len(lead) > 25 and any(similar(lead, l, 0.55) for l in c["leads"]))):
                hit = c
                break
        if hit is None:
            hit = {"company": co, "keys": [], "core": set(), "quoted": set(), "leads": [], "articles": [],
                   "first": r["dt"], "last": r["dt"]}
            clusters.append(hit)
        if len(hit["keys"]) < 4:                     # 처음 몇 건 기준으로만 비교 (사슬처럼 번지는 것 방지)
            hit["keys"].append(k); hit["leads"].append(lead)
            hit["core"] = hit["core"] & ck if hit["core"] else ck
        if len(hit["articles"]) == 0:
            hit["quoted"] = q
        hit["articles"].append(r); hit["last"] = max(hit["last"], r["dt"])
    out = []
    for c in clusters:
        arts = c["articles"]
        hosts = {a["host"].removeprefix("www.").removeprefix("m.") for a in arts}
        # 대표 제목: 가장 많이 쓰인 표현에 가까운(=첫 보도) 기사
        rep = arts[0]
        out.append({"company": c["company"], "title": strip_tags(rep["title"]), "desc": rep["desc"],
                    "url": rep["url"], "first": c["first"], "count": len(arts), "outlets": len(hosts),
                    "major": sorted({a["press"] for a in arts if a["press"]}), "articles": arts,
                    "topic": topic_of(strip_tags(rep["title"]))})
    for c in out:
        c["xmas"] = is_xmas(c)
    return out



ROUNDUP = re.compile(r"\[[^\]]*(?:소식|브리핑|딜리버리|갤러리|언박싱|유통|신상|똑똑한|잘먹|픽|PICK|모음|이모저모|위클리|금주|오늘의|새로|게시판|겨울 간식)[^\]]*\]|이모저모|유통가|유통업계")


def mentions(r: dict, co: str) -> bool:
    """제목 맨 앞이 아니어도 그 회사 한 곳만 다룬 기사인지 (모음·비교·부정 기사는 제외)."""
    t = re.sub(r"[·ㆍ]{2,}", "…", strip_tags(r["title"]))      # '···'은 말줄임표
    al = [a for n, als in COMPANIES if n == co for a in als]
    others = [a for n, als in COMPANIES if n != co for a in als]
    has = lambda text, names: any(re.search(rf"(?<![A-Za-z]){re.escape(a)}(?![A-Za-z0-9])", text) for a in names)
    if has(t, others) or ROUNDUP.search(r["title"]) or "外" in t or re.search(r"(?:\s|…|\.)외$", t):
        return False
    if t.count("·") + t.count("ㆍ") + t[:30].count(",") >= 2 or any(n in t for n in NEG):
        return False
    return subject_of(t, al)


def related(r: dict, co: str) -> bool:
    """제목에 어느 회사명도 없지만 본문 요약에 이 회사만 나오는 기사 (같은 내용의 '관련 뉴스' 후보).
    제목에 브랜드가 주어 아닌 꼴로 나오는 기사('서울시, CU 편의점 연계 쉼터')는 여기서도 제외."""
    t = strip_tags(r["title"]); d = strip_tags(r.get("desc") or "")
    names = lambda n_: [a for n, als in COMPANIES if (n == n_) for a in als]
    allnames = [a for _, als in COMPANIES for a in als]
    has = lambda text, ns: any(re.search(rf"(?<![A-Za-z]){re.escape(a)}(?![A-Za-z0-9])", text) for a in ns)
    if has(t, allnames) or ROUNDUP.search(r["title"]) or "外" in t or any(n in t for n in NEG):
        return False
    if re.search(r"업계|잇따라|잇달아|경쟁|트렌드|풍경|지형|소비|^[^…,]{1,12},\s", t):   # 업계 동향·타사 주어 기사
        return False
    others = [a for n, als in COMPANIES if n != co for a in als]
    # 보도자료 받아쓴 기사는 요약 첫머리부터 그 회사 얘기 ('세븐일레븐이…', '편의점 CU는…')
    return has(d[:45], names(co)) and not has(d, others)


def subject_of(t: str, al: list[str]) -> bool:
    """제목에서 브랜드가 주어인지: 맨 앞, 또는 '…·...·따옴표·]' 다음 새 문장 첫머리에 오고
    뒤에 쉼표·주격조사(가/는/이/은)·공백+따옴표가 붙는 경우. ('CU에서', '서울 CU 3000곳'은 아님)"""
    for a in al:
        a_ = re.escape(a)
        if re.search(rf"(?:^|…|\.\.+|⋯|[\]\"”’'」]\s*|[!?]\s+)\s*(?:편의점\s*)?{a_}(?:\s*,|(?:가|는|이|은)\s|\s*[‘'\"“]|X|×|\s*$)", t):
            if not re.search(rf"{a_}\s*(?:점주|가맹점|매장|에서)", t):
                return True
    return False


def _in_title(r: dict, co: str) -> bool:
    t = strip_tags(r["title"])
    return any(re.search(rf"(?<![A-Za-z]){re.escape(a)}(?![A-Za-z0-9])", t) for n, als in COMPANIES if n == co for a in als)


GENERIC = {"출시", "선봬", "선보", "선보여", "선뵌다", "한정판", "한정", "할인", "기념", "행사", "판매", "프로모션", "매출", "편의점",
           "상품", "신상품", "신제품", "연말", "겨울", "확대", "진행", "운영", "개최", "이벤트", "최대", "역대", "기록", "돌파", "증가",
           "급증", "공략", "강화", "수요", "인기", "고객", "업계", "최초", "단독", "출격", "승부", "승부수", "겨냥", "특별", "포토",
           "12월", "올해", "내년", "연속", "만에", "지원", "한파", "추위", "흥행", "선물", "시즌", "맞아", "나선다", "나서", "본격"}


def _sig(r: dict) -> tuple[set, set, str]:
    ck = {w for w in core(r["title"]) - ALIASES
          if not any(w.startswith(g) and len(w) - len(g) <= 2 for g in GENERIC)
          and not re.fullmatch(r"\d{1,2}(?:종|월|일|개|가지|년|배|탄)?", w)}
    return (ck, quoted(r["title"]),
            re.sub(r"[^가-힣A-Za-z0-9]", "", r.get("desc") or "")[:40])


def _match(r: dict, c: dict) -> int:
    """기사 r과 보도자료 묶음 c가 같은 자료인지 점수 (0이면 다름)."""
    ck, q, lead = _sig(r)
    best = 0
    for a in c["articles"]:
        ak, aq, al = a.setdefault("_sig", _sig(a))
        s = len(shared(ck, ak))
        if q and q & aq:
            s = max(s, 3)
        if len(lead) > 25 and len(al) > 25 and similar(lead, al, 0.55):
            s = max(s, 3)
        best = max(best, s)
    return best if best >= 2 else 0


def expand(rel: list[dict], rows: list[dict], window_h: int = 36) -> None:
    """1차 묶음(제목 맨 앞 회사명 기준)이 놓친 같은 보도자료 기사를 붙인다.
    제목을 바꿔 쓴 기사('14가지 반찬에 6900원…세븐일레븐')·포토 기사, 같은 날 둘로 갈린 묶음까지 합친다."""
    # ① 같은 회사·가까운 시각의 묶음끼리 합치기
    rel.sort(key=lambda c: c["first"])
    i = 0
    while i < len(rel):
        c = rel[i]; j = i + 1
        while j < len(rel):
            d = rel[j]
            if d["company"] == c["company"] and d["first"].date() == c["first"].date() \
                    and any(_match(a, c) >= 3 for a in d["articles"][:3]):
                c["articles"] += d["articles"]; rel.pop(j)
            else:
                j += 1
        i += 1
    # ② 묶음에 안 들어간 기사 붙이기
    taken = {id(a) for c in rel for a in c["articles"]}
    for _ in range(3):                                 # 붙인 기사가 다른 기사의 연결고리가 되므로 몇 번 반복
        added = _attach(rel, rows, taken, window_h)
        if not added:
            break
    for c in rel:
        c["articles"].sort(key=lambda a: a["dt"])
        c["count"] = len(c["articles"])
        c["outlets"] = len({a["host"].removeprefix("www.").removeprefix("m.") for a in c["articles"]})
        c["major"] = sorted({a["press"] for a in c["articles"] if a["press"]})
        c["xmas"] = is_xmas(c)


def _attach(rel: list[dict], rows: list[dict], taken: set, window_h: int) -> int:
    n = 0
    for r in sorted(rows, key=lambda x: x["dt"]):
        if id(r) in taken:
            continue
        best, score = None, 0
        for c in rel:
            if not (c["first"] - timedelta(hours=2) <= r["dt"] <= c["first"] + timedelta(hours=window_h)):
                continue
            if mentions(r, c["company"]):
                s = _match(r, c)
            elif related(r, c["company"]):
                s = _match(r, c)
                s = s if s >= 3 else 0            # 제목에 브랜드가 없으면 내용이 확실히 같을 때만
            else:
                continue
            if s and (s > score or (s == score and c["first"] > best["first"])):   # 동점이면 더 가까운(나중) 자료
                best, score = c, s
        if best:
            best["articles"].append(r); taken.add(id(r)); n += 1
    return n

if __name__ == "__main__":
    cl = cluster(load(Path(__file__).with_name("raw.json")))
    since = datetime(2026, 12, 13, tzinfo=KST)
    for c in sorted(cl, key=lambda x: (ORDER.index(x["company"]), x["first"])):
        if c["first"] >= since:
            print(c["company"], c["first"].strftime("%m-%d %H:%M"), c["outlets"], c["topic"], "X" if c["xmas"] else "", c["title"][:60])
    print()
    cnt = Counter((c["company"]) for c in cl if c["first"] < since)
    print("12/1~12/12:", cnt, "total", len(cl))
    singles = [c for c in cl if c["outlets"] == 1]
    print("1개 매체만:", len(singles))
    for c in singles[:25]: print("   ", c["company"], c["first"].strftime("%m-%d"), c["title"][:60])


RISK = ("식중독", "검출", "판매 중단", "판매중단", "논란", "사고", "피해", "갑질", "해킹", "유출", "리콜", "회수",
        "폭행", "과징금", "제재", "압수수색", "소송", "불매", "의혹", "적발", "부적합", "이물", "화재", "강도")


def risk_of(r: dict) -> str:
    t = strip_tags(r["title"])
    if OTHER.match(t) or not any(w in t for w in RISK):
        return ""
    return release_company(t)
