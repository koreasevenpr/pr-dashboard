"""보도자료별 기사 매칭 — 제목의 브랜드 위치가 아니라 '내용이 같은가'로 판단.

1) 씨앗: 제목이 회사명으로 시작하고 3개+ 매체가 받아쓴 묶음 = 보도자료 1건 (원문 대용)
2) 특징 추출: 씨앗 기사들의 제목·요약에서 ① 브랜드 ② 고유명사(따옴표 상품명·영문명·반복 핵심어)
   ③ 수치(가격·판매량·% 등) ④ 시점 ⑤ 특징어 ⑥ 리드문 ⑦ 관계자 이름·직책
3) 후보: 보도 시점 -6시간 ~ +4일 사이 모든 수집 기사(제목에 브랜드가 없어도 대상)
4) 점수로 직접 / 종합기사 / 검토 필요 / 제외(사유) 분류. 한 기사는 가장 잘 맞는 보도자료 1건에만 배정
5) 중복: 같은 매체·같은 제목만 1건으로. 다른 매체끼리는 비슷해도 모두 개별 집계, 사진기사·일반기사도 각각
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import timedelta

from analyze import COMPANIES, GENERIC, NEG, ROUNDUP, ALIASES, core, norm_title, release_company, similar, strip_tags

QUOTE = re.compile(r"[‘'\"“「『<《]([^’'\"”」』>》]{2,25})[’'\"”」』>》]")
NUM = re.compile(r"(\d[\d,.]*)\s?(만|억|천)?\s?(원|개|종|가지|%|병|명|곳|g|kg|ml|L|번|배|찬|점|회|톤|봉|입|캔|팩|세트|잔|대)(?![가-힣]{0,0}[A-Za-z])")
PERSON = re.compile(r"(?<![가-힣A-Za-z])([가-힣]{2,4})\s(?:[가-힣A-Za-z]{1,12}\s)?(상무|전무|팀장|MD|본부장|부문장|대표이사|대표|이사|부장|책임|매니저|담당|상품기획자|실장|센터장)")
TREND = re.compile(r"업계|잇따라|잇달아|트렌드|시장|소비|풍경|지형|유통가|너도나도|경쟁|붐|열풍")
BRAND_ALIASES = {n: als for n, als in COMPANIES}
ALL_ALIASES = [(n, a) for n, als in COMPANIES for a in als]
DIRECT, REVIEW = 6, 4
# 외부 기관이 배포한 자료(시상·선정 발표 등) — 4사가 낸 보도자료가 아니므로 회사 실적에서 뺌
ISSUER = re.compile(r"대한상공회의소|대한상의|한국경영자총협회|경총|한국경제인협회|한경협|한국무역협회|무역협회|중소기업중앙회|중기중앙회"
                    r"|산업통상자원부|산업부|중소벤처기업부|중기부|농림축산식품부|농식품부|해양수산부|해수부|환경부|고용노동부|노동부"
                    r"|식품의약품안전처|식약처|공정거래위원회|공정위|기획재정부|기재부|행정안전부|행안부|보건복지부|복지부|국토교통부|국토부"
                    r"|문화체육관광부|문체부|성평등가족부|여성가족부|금융위원회|금융위|한국소비자원|소비자원|국민권익위원회|권익위"
                    r"|[가-힣]{2,10}(?:협회|재단|진흥원|연합회)")
AWARD = re.compile(r"수상|시상|선정|대상|어워드|어워즈|표창|훈장|인증")
MULTI = re.compile(r"\d+\s*개\s*(?:사|기업|업체|곳)|기업들|수상\s*기업|수상기업|수상사")
COMMON = {"간편식", "냉장디저트", "디저트", "도시락", "와인", "케이크", "라면", "굿즈", "상생안", "런치플레이션", "프리미엄",
          "가성비", "홈파티", "크리스마스", "연말", "신상", "pb", "bgf", "gs", "md", "ai", "esg", "sns", "ip", "pick", "get", "the", "new"}                     # 점수 기준


def _txt(r: dict) -> str:
    return strip_tags(r["title"]) + " " + strip_tags(r.get("desc") or "")


def brands_in(text: str) -> set[str]:
    return {n for n, a in ALL_ALIASES if re.search(rf"(?<![A-Za-z]){re.escape(a)}(?![A-Za-z0-9])", text)}


def _nums(text: str) -> set[str]:
    out = set()
    for n, unit10, unit in NUM.findall(text):
        v = n.replace(",", "")
        if unit in ("개", "종", "가지", "번", "배", "점", "회", "입", "명", "곳") and not unit10 and len(v) < 2:
            continue                                     # '2종' '3개' 처럼 흔한 작은 수는 제외
        out.add(f"{v}{unit10}{unit}")
    return out


def _words(text: str) -> set[str]:
    return {w for w in core(text) - ALIASES
            if not any(w.startswith(g) and len(w) - len(g) <= 2 for g in GENERIC)
            and not re.fullmatch(r"[\d.,]+\S{0,2}", w) and len(w) >= 2}


def _names(text: str) -> set[str]:
    out = {re.sub(r"\s+", "", q).lower() for q in QUOTE.findall(text)}
    out |= {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z\-]{2,}", text)
            if w.upper() not in {"CU", "GS", "MD", "PB", "NEW", "THE", "AND"}}
    return {o for o in out if len(o) >= 2 and not brands_in(o) and o not in COMMON
            and not any(o in a.lower() for _, a in ALL_ALIASES) and o not in GENERIC}


def features(c: dict) -> dict:
    """보도자료(씨앗 기사들)에서 비교용 핵심 정보 추출. 2건 이상 공통으로 나온 것만 '핵심'으로."""
    seeds = c["seeds"]
    need = 2 if len(seeds) >= 3 else 1
    cnt = {k: Counter() for k in ("names", "nums", "words", "people")}
    for a in seeds:
        t = _txt(a)
        cnt["names"].update(_names(t)); cnt["nums"].update(_nums(t)); cnt["words"].update(_words(t))
        cnt["people"].update(m[0] for m in PERSON.findall(t))
    f = {k: {w for w, n in v.items() if n >= need} for k, v in cnt.items()}
    f["words"] = {w for w, n in cnt["words"].most_common(14) if n >= max(need, len(seeds) * 0.25)}
    f["leads"] = [re.sub(r"[^가-힣A-Za-z0-9]", "", strip_tags(a.get("desc") or ""))[:60] for a in seeds[:12]]
    f["brand"] = c["company"]
    return f


def _feat(r: dict) -> dict:
    """기사 한 건의 비교용 정보 — 처음 한 번만 계산해 두고 재사용 (속도)."""
    m = r.get("_m")
    if m is None:
        t = _txt(r)
        m = r["_m"] = {"t": t, "flat": re.sub(r"\s+", "", t).lower(), "nums": _nums(t), "words": _words(t),
                       "people": {x[0] for x in PERSON.findall(t)}, "brands": brands_in(t),
                       "lead": re.sub(r"[^가-힣A-Za-z0-9]", "", strip_tags(r.get("desc") or ""))[:60]}
    return m


def score(r: dict, f: dict) -> tuple[float, list[str]]:
    m = _feat(r)
    why, s = [], 0.0
    names = {n for n in f["names"] if n in m["flat"]}
    if names:
        s += min(3 * len(names), 6); why.append("상품·고유명사 " + ", ".join(sorted(names)[:3]))
    nums = m["nums"] & f["nums"]
    if nums:
        s += min(2 * len(nums), 6); why.append("수치 " + ", ".join(sorted(nums)[:3]))
    ppl = m["people"] & f["people"]
    if ppl:
        s += 3; why.append("관계자 " + ", ".join(ppl))
    words = m["words"] & f["words"]
    if words:
        s += min(len(words), 4); why.append("특징어 " + ", ".join(sorted(words)[:4]))
    brand = f["brand"] in m["brands"]
    lead = m["lead"]
    # 리드문 비교는 가장 느린 계산이라, 브랜드가 나오거나 다른 근거가 하나라도 있을 때만
    if (brand or s) and len(lead) > 25 and any(len(l) > 25 and similar(lead, l, 0.5) for l in f["leads"]):
        s += 4; why.append("리드문 유사")
    if brand:
        s += 2; why.append("브랜드 언급")
    return s, why


def _specific(why: list[str]) -> bool:
    """단어 몇 개 겹침이 아니라 상품명·수치·관계자·리드문 중 하나라도 맞았거나, 특징어가 4개 이상 겹침."""
    n = lambda k: next((w.count(",") + 1 for w in why if w.startswith(k)), 0)
    return bool(n("상품·고유명사") or n("관계자") or n("리드문") or n("수치") >= 2
                or (n("수치") and n("특징어") >= 3) or n("특징어") >= 4)


def key_of(r: dict) -> str:
    return r["host"].removeprefix("www.").removeprefix("m.") + "|" + norm_title(r["title"])[:40]


def classify(rel: list[dict], rows: list[dict], before_h: int = 6, after_d: int = 4) -> None:
    """rel(보도자료 목록)마다 direct/roundup/review/excluded 목록을 채우고 count·outlets 갱신."""
    for c in rel:
        c["seeds"] = list(c["articles"])
        c["f"] = features(c)
    seed_of = {id(a): c for c in rel for a in c["seeds"]}
    for c in rel:                                  # 비교 대상 기간: 첫 보도 -6시간 ~ 마지막 씨앗 기사 +4일
        c["_lo"] = c["first"] - timedelta(hours=before_h)
        c["_hi"] = max(a["dt"] for a in c["seeds"]) + timedelta(days=after_d)
    for c in rel:
        c.update(direct=[], roundup=[], review=[], excluded=[])
        for a in c.get("ext_gone", []):            # 외부 기관 배포분은 제외 목록에 사유와 함께 남김
            c["excluded"].append({"r": a, "score": 0, "why": "외부 기관 발표 기사",
                                  "reason": f"{a['_ext']} 배포 자료 기사 — 회사 보도자료 아님"})
    gone = {id(a) for c in rel for a in c.get("ext_gone", [])}
    for r in rows:
        if id(r) in gone or r.get("_ext"):
            continue
        t = re.sub(r"[·ㆍ]{2,}", "…", strip_tags(r["title"]))
        text = _txt(r)
        bt = brands_in(t); bd = brands_in(text)
        if id(r) in seed_of:                       # 1차 묶음 기사는 그 보도자료에 바로 배정
            seed_of[id(r)]["direct"].append({"r": r, "score": 99, "why": "제목·보도자료 표현 일치(1차 묶음)"})
            continue
        cands = []
        for c in rel:
            if not (c["_lo"] <= r["dt"] <= c["_hi"]):
                continue
            sc, why = score(r, c["f"])
            if sc >= 2:
                cands.append((sc, why, c))
        if not cands:
            continue
        cands.sort(key=lambda x: -x[0])
        sc, why, c = cands[0]
        co = c["company"]
        item = {"r": r, "score": sc, "why": "; ".join(why)}
        iss = _issuer_sig(t) if AWARD.search(c["title"]) else ""
        if iss:                                    # 외부 기관 발표 형식 기사는 회사 보도자료 실적에서 제외
            c["excluded"].append({**item, "reason": f"{iss} 발표 형식 기사 — 회사 보도자료 아님"}); continue
        if sc == 99:
            c["direct"].append(item); continue
        # 같은 브랜드의 다른 보도자료가 더 잘 맞으면 그쪽 — 여기 후보에서는 '다른 보도자료'로 기록
        for sc2, why2, c2 in cands[1:]:
            if c2["company"] == co and sc2 >= REVIEW and c2 is not c:
                c2["excluded"].append({"r": r, "score": sc2, "why": "; ".join(why2),
                                       "reason": f"동일 브랜드 다른 보도자료({c['title'][:20]}…)에 더 부합"})
                break
        if co not in bd:                           # 제목·요약 어디에도 브랜드가 없으면: 상품명+수치(또는 상품명 2개)가 맞을 때만 검토
            nm = next((w.count(",") + 1 for w in why if w.startswith("상품·고유명사")), 0)
            nu = any(w.startswith(("수치", "관계자", "리드문")) for w in why)
            if nm and (nu or nm >= 2) and not any(n in t for n in NEG):
                c["review"].append({**item, "reason": "브랜드 언급 없음 — 상품명·수치 일치, 원문 확인 필요"})
            continue
        rc = release_company(t)
        multi = len(bt) >= 2 or bool(ROUNDUP.search(r["title"])) or "外" in t or re.search(r"(?:\s|…|\.)외$", t) \
            or t.count("·") + t.count("ㆍ") >= 3 or (not bt and len(bd) >= 2)
        if any(n in t for n in NEG):
            if co in bd and sc >= 3:
                c["excluded"].append({**item, "reason": "부정 이슈 기사"})
        elif multi:
            if sc >= REVIEW and co in bd:
                c["roundup"].append({**item, "reason": "여러 브랜드 종합기사(해당 자료 내용 반영)"})
            elif co in bd and sc >= 3:
                c["excluded"].append({**item, "reason": "종합기사 속 단순 언급"})
        elif rc and rc != co:
            if co in bd and sc >= 3:
                c["excluded"].append({**item, "reason": f"경쟁사({rc}) 중심 기사"})
        elif TREND.search(t) and co not in bt:
            if sc >= DIRECT and co in bd:
                c["review"].append({**item, "reason": "업계 동향 형식 — 보도자료 내용 일치 여부 확인 필요"})
            elif co in bd and sc >= 3:
                c["excluded"].append({**item, "reason": "일반 업계 동향 기사"})
        elif sc >= DIRECT and (co in bd or sc >= DIRECT + 2) and _specific(why):
            c["direct"].append(item)
        elif sc - 2 >= 3 and (co in bt or _specific(why)):     # 브랜드 점수 빼고도 내용 근거가 어느 정도 있을 때만
            c["review"].append({**item, "reason": "근거 부족(요약문만으로 판단 어려움)"})
        elif co in bt and sc >= 3:
            c["excluded"].append({**item, "reason": "브랜드 단순 언급 또는 다른 내용"})
    for c in rel:
        seen, d = set(), []
        for it in sorted(c["direct"], key=lambda x: x["r"]["dt"]):
            k = key_of(it["r"])
            if k in seen:
                c["excluded"].append({**it, "reason": "같은 매체 같은 기사 중복(1건으로 집계)"}); continue
            seen.add(k); d.append(it)
        c["direct"] = d
        for k in ("roundup", "review", "excluded"):
            c[k].sort(key=lambda x: x["r"]["dt"])
        c["articles"] = [it["r"] for it in d]
        c["count"] = len(d)
        c["outlets"] = len({a["host"].removeprefix("www.").removeprefix("m.") for a in c["articles"]})
        c["n_roundup"], c["n_review"] = len(c["roundup"]), len(c["review"])


def _issuer_sig(title: str) -> str:
    """제목이 '외부 기관이 발표한 시상·선정' 형식이면 그 기관명(여러 기업 수상이면 '외부 기관')."""
    t = strip_tags(title)
    if release_company(t):                         # 회사명이 주어 → 회사가 낸 자료
        return ""
    m = ISSUER.match(t) or (ISSUER.search(t) if AWARD.search(t) else None)
    if m:
        return m.group(0)
    return "외부 기관" if MULTI.search(t) else ""


def split_external(rel: list[dict], rows: list[dict], min_outlets: int = 3) -> list[dict]:
    """시상·선정 묶음을 날짜별로 나눠, 외부 기관(대한상의 등)이 배포한 날의 기사는 회사 보도자료에서 떼어냄.
    예) 12/14 대한상의 '기업혁신대상' 발표 → 제외 / 12/15 'BGF리테일, ~ 수상' → CU 보도자료."""
    out = []
    for c in rel:
        arts = c["articles"]
        if sum(bool(AWARD.search(strip_tags(a["title"]))) for a in arts) < len(arts) / 2:
            out.append(c); continue
        days: dict = {}
        for a in arts:
            days.setdefault(a["dt"].date(), []).append(a)
        # 그날 같은 내용(상품·상 이름 등)을 다룬 기사 전체를 보고 판단 — 회사명으로 시작하는 기사만 보면 외부 발표인지 모름
        names = {n for n in features({**c, "seeds": arts})["names"] if len(n) >= 3}
        ext = {}
        for d, g in days.items():
            ids = {id(a) for a in g}
            pool = g + [r for r in rows if id(r) not in ids and r["dt"].date() == d and names
                        and any(n in re.sub(r"\s+", "", strip_tags(r["title"])).lower() for n in names)]
            sig = Counter(s for s in (_issuer_sig(a["title"]) for a in pool) if s)
            n = sum(sig.values())
            if n >= 2 and n >= 0.2 * len(pool):
                named = [k for k, _ in sig.most_common() if k != "외부 기관"]
                ext[d] = named[0] if named else "외부 기관"
        if not ext:
            out.append(c); continue
        gone = [a for a in arts if a["dt"].date() in ext]
        for a in gone:
            a["_ext"] = ext[a["dt"].date()]
        keep = [a for a in arts if a["dt"].date() not in ext]
        hosts = {a["host"].removeprefix("www.").removeprefix("m.") for a in keep}
        if len(hosts) < min_outlets:
            continue                               # 회사 자체 배포분이 없으면 보도자료 목록에서 뺌
        tc = Counter(strip_tags(a["title"]) for a in keep if release_company(a["title"]))
        top = tc.most_common(1)
        rep = next((a for a in keep if top and top[0][1] >= 2 and strip_tags(a["title"]) == top[0][0]), keep[0])
        c.update(articles=keep, first=min(a["dt"] for a in keep), title=strip_tags(rep["title"]), desc=rep["desc"], url=rep["url"],
                 count=len(keep), outlets=len(hosts), ext_gone=gone)
        out.append(c)
    return out


def releases(rows: list[dict], min_outlets: int = 3) -> list[dict]:
    """1차 묶음 → 보도자료 목록 (같은 날 같은 회사로 갈라진 묶음은 합침)."""
    from analyze import cluster, _match
    rel = sorted([c for c in cluster(rows) if c["outlets"] >= min_outlets], key=lambda c: c["first"])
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
    return split_external(rel, rows, min_outlets)


def extra_queries(rel: list[dict]) -> list[tuple[str, dict]]:
    """보도자료별 추가 검색어: 핵심 상품명(제목에 브랜드가 없는 기사까지 찾기 위해 브랜드 없이),
    수치+특징어 조합. 반환: (검색어, 보도자료)."""
    out = []
    for c in rel:
        f = c.get("f") or features({**c, "seeds": c["articles"]})
        names = sorted((n for n in f["names"] if 3 <= len(n) <= 14 and not n.isascii()), key=len)[:2]
        qs = list(names)
        nums = sorted(f["nums"], key=len, reverse=True)[:1]
        words = [w for w in sorted(f["words"], key=len, reverse=True)
                 if len(w) >= 2 and not re.search(r"(?:다고|했다|한다|밝혔|이라|으로|에서|있는|하는)$", w)][:1]
        if nums and words:
            qs.append(f"{nums[0]} {words[0]}")
        out += [(q, c) for q in dict.fromkeys(qs)]
    return out
