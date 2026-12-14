"""보도자료별 상세 집계표 (HTML + 엑셀용 CSV)."""
from __future__ import annotations

import csv, html
from pathlib import Path

from analyze import ORDER, strip_tags

e = lambda s: html.escape(str(s or ""))
STATUS = (("direct", "집계(직접 게재)"), ("roundup", "종합기사(별도 집계)"), ("review", "검토 필요"), ("excluded", "제외"))


def _rows(c: dict):
    for key, lab in STATUS:
        for it in c[key]:
            r = it["r"]
            yield {"보도자료명": strip_tags(c["title"]), "회사": c["company"], "구분": lab,
                   "매체명": r.get("press") or r["host"].removeprefix("www."), "기사 제목": strip_tags(r["title"]),
                   "기사 URL": r["url"], "게재일": r["dt"].strftime("%Y-%m-%d %H:%M"),
                   "매칭 근거": it["why"], "제외·분류 사유": it.get("reason", "")}


def write_detail(rel: list[dict], folder: Path, issue, since, until) -> None:
    rel = sorted([c for c in rel if since <= c["first"] < until], key=lambda c: (ORDER.index(c["company"]), c["first"]))
    rows = [x for c in rel for x in _rows(c)]
    with open(folder / f"{issue.isoformat()}-detail.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["보도자료명"])
        w.writeheader(); w.writerows(rows)
    summ = "".join(f'''<tr><td>{e(c['company'])}</td><td><a href="#r{i}">{e(strip_tags(c['title']))}</a></td><td>{c['first']:%m.%d}</td>
      <td class="n b">{c['count']}</td><td class="n">{c['n_roundup']}</td><td class="n">{c['n_review']}</td><td class="n m">{len(c['excluded'])}</td></tr>'''
                   for i, c in enumerate(rel))
    secs = []
    for i, c in enumerate(rel):
        trs = "".join(f'''<tr class="{k}"><td>{lab.split('(')[0]}</td><td>{e(it['r'].get('press') or it['r']['host'].removeprefix('www.'))}</td>
          <td><a href="{e(it['r']['url'])}" target="_blank" rel="noopener">{e(strip_tags(it['r']['title']))}</a></td><td>{it['r']['dt']:%m.%d %H:%M}</td>
          <td class="w">{e(it['why'])}</td><td class="w">{e(it.get('reason',''))}</td></tr>'''
                      for k, lab in STATUS for it in c[k])
        secs.append(f'''<section id="r{i}"><h2><span>{e(c['company'])}</span>{e(strip_tags(c['title']))}</h2>
          <p class="meta">{c['first']:%m.%d %H:%M} 첫 보도 · 직접 게재 <b>{c['count']}</b>건 · 종합기사 {c['n_roundup']}건 · 검토 필요 {c['n_review']}건 · 제외 {len(c['excluded'])}건</p>
          <table><thead><tr><th>구분</th><th>매체</th><th>기사 제목</th><th>게재</th><th>매칭 근거</th><th>분류 사유</th></tr></thead><tbody>{trs}</tbody></table></section>''')
    page = f'''<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>보도자료별 상세 집계 {issue:%Y.%m.%d}</title>
<style>body{{font-family:Pretendard,-apple-system,"Apple SD Gothic Neo",sans-serif;margin:0;color:#14231C;background:#F7F5EF}}
.wrap{{max-width:1180px;margin:0 auto;padding:28px 20px 60px}}h1{{font-size:24px;margin:0 0 6px}}.lead{{color:#5b6b62;font-size:13px;line-height:1.7}}
a{{color:#00694F}}table{{width:100%;border-collapse:collapse;background:#fff;font-size:12.5px;margin-top:8px}}th,td{{border-bottom:1px solid #E6E1D4;padding:7px 8px;text-align:left;vertical-align:top}}
th{{background:#0E1A14;color:#fff;font-weight:600;position:sticky;top:0}}td.n{{text-align:right}}td.b{{font-weight:800;color:#008061}}td.m{{color:#999}}td.w{{color:#5b6b62;font-size:11.5px}}
section{{margin-top:34px}}h2{{font-size:16px;margin:0}}h2 span{{display:inline-block;font-size:11px;background:#0E1A14;color:#fff;border-radius:4px;padding:2px 7px;margin-right:8px;vertical-align:2px}}
.meta{{font-size:12.5px;color:#5b6b62;margin:6px 0 0}}tr.roundup td:first-child{{color:#6A3FA0;font-weight:700}}tr.review td:first-child{{color:#E06A00;font-weight:700}}
tr.excluded{{color:#9aa39e}}tr.excluded a{{color:#9aa39e}}tr.direct td:first-child{{color:#008061;font-weight:700}}.top a{{font-size:13px}}</style></head><body><div class="wrap">
<p class="top"><a href="{issue.isoformat()}.html">← {issue.month}.{issue.day} 대시보드로</a> · <a href="{issue.isoformat()}-detail.csv">엑셀(CSV) 내려받기</a></p>
<h1>보도자료별 상세 집계 · {since.month}.{since.day} ~ {until.month}.{until.day} {until:%H:%M}</h1>
<p class="lead">기준: 제목의 브랜드 위치가 아니라 <b>기사 내용이 보도자료와 같은지</b>로 판단합니다(상품명·고유명사, 가격·판매량 등 수치, 관계자 이름, 리드문, 특징어, 브랜드).
같은 매체의 같은 기사만 1건으로 합치고, 매체가 다르면 모두 개별 집계합니다. 사진기사와 일반기사는 각각 집계합니다.<br>
<b>종합기사</b> = 여러 브랜드를 함께 다루되 이 자료 내용이 구체적으로 들어간 기사 · <b>검토 필요</b> = 요약문만으로는 확정하기 어려운 기사 · <b>제외</b> = 단순 언급·경쟁사 중심·다른 보도자료·업계 동향 등.<br>
※ 네이버 뉴스 검색 API의 제목·요약문 기준입니다. 기사 본문·사진, 네이버 '관련뉴스' 묶음은 이용약관상 자동으로 열어보지 않으므로, 애매한 기사는 '검토 필요'로 남깁니다.</p>
<table><thead><tr><th>회사</th><th>보도자료</th><th>첫 보도</th><th>직접 게재</th><th>종합</th><th>검토 필요</th><th>제외</th></tr></thead><tbody>{summ}</tbody></table>
{''.join(secs)}</div></body></html>'''
    (folder / f"{issue.isoformat()}-detail.html").write_text(page, encoding="utf-8")
