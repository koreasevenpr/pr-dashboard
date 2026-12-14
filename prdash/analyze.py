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
