"""세븐 모닝 브리핑 — 설정값 (언론사 · 파트 · 환경변수)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
ASSET_DIR = Path(__file__).resolve().parent / "assets"
TEMPLATE_DIR = ROOT / "templates"
OUTPUT_DIR = ROOT / "output"
LOG_DIR = ROOT / "logs"
KST = ZoneInfo("Asia/Seoul")


def _load_dotenv() -> None:
    """python-dotenv 없이 .env 파일을 읽어 환경변수로 등록 (이미 있는 값은 유지)."""
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()

# ── 1. 수집 대상 언론사 (21개) ─────────────────────────────────────────────
# 기사 원문 URL의 도메인으로 언론사를 판별한다. 목록에 없는 매체는 모두 제외.
MEDIA: dict[str, tuple[str, ...]] = {
    "조선일보": ("chosun.com",),
    "동아일보": ("donga.com",),
    "중앙일보": ("joongang.co.kr", "joins.com"),
    "뉴시스": ("newsis.com",),
    "연합뉴스": ("yna.co.kr", "yonhapnews.co.kr"),
    "뉴스1": ("news1.kr",),
    "문화일보": ("munhwa.com",),
    "한겨레": ("hani.co.kr",),
    "서울경제": ("sedaily.com",),
    "매일경제": ("mk.co.kr",),
    "한국경제": ("hankyung.com",),
    "이투데이": ("etoday.co.kr",),
    "이데일리": ("edaily.co.kr",),
    "파이낸셜뉴스": ("fnnews.com",),
    "헤럴드경제": ("heraldcorp.com",),
    "아시아경제": ("asiae.co.kr",),
    "경향신문": ("khan.co.kr",),
    "서울신문": ("seoul.co.kr",),
    "국민일보": ("kmib.co.kr",),
    "한국일보": ("hankookilbo.com",),
    "머니투데이": ("mt.co.kr",),
}


# 지면 발행 형태: 조간(morning) / 석간(evening) / 통신사·온라인(None)
# 정확한 면(A1 등) 정보는 공식 데이터가 필요하므로, 지면 기사가 온라인에 올라오는 시각대로 추정한다.
PRINT_EDITION: dict[str, str | None] = {name: "morning" for name in MEDIA}
PRINT_EDITION.update({"연합뉴스": None, "뉴시스": None, "뉴스1": None, "문화일보": "evening"})

# 편의점 4사 보도자료 감지: 정규화된 제목이 회사명(주어)으로 시작
COMPANIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("세븐일레븐", ("세븐일레븐", "코리아세븐")),
    ("CU", ("CU", "씨유", "BGF리테일")),
    ("GS25", ("GS25", "GS리테일")),
    ("이마트24", ("이마트24",)),
)

CUTOFF_HOUR = 8          # 수집 마감: 발송일 오전 8시


def press_from_url(url: str) -> str | None:
    """URL 도메인이 21개 매체 중 하나면 매체명을, 아니면 None을 돌려준다."""
    from urllib.parse import urlparse

    host = (urlparse(url).hostname or "").lower()
    for name, domains in MEDIA.items():
        for d in domains:
            if host == d or host.endswith("." + d):
                return name
    return None


def press_from_name(text: str) -> str | None:
    """'매일경제', 'mk.co.kr' 같은 표기에서 매체명을 찾는다 (Google 뉴스 RSS용)."""
    t = (text or "").replace(" ", "")
    for name in MEDIA:
        if name in t:
            return name
    return None


# ── 2. 파트(Part) 정의 ───────────────────────────────────────────────────
@dataclass(frozen=True)
class Part:
    no: int
    title: str
    subtitle: str
    queries: tuple[str, ...]          # 검색 API에 보낼 검색어
    keywords: tuple[str, ...]         # 제목·요약문 분류용 키워드
    color: str                        # 이메일 섹션 색상
    character: str                    # assets/*.png 파일명(확장자 제외)
    max_items: int = 8
    combo: tuple[tuple[str, ...], tuple[str, ...]] | None = None   # (A 중 하나) AND (B 중 하나) 일 때도 해당


OPINION_MARKERS = ("[사설]", "[칼럼]", "[기고]", "[시론]", "[시평]", "[오피니언]", "[데스크", "[기자수첩]",
                   "[논단]", "[포럼]", "[특파원", "[여적]", "[만물상]", "[분수대]", "[횡설수설]", "[fn사설]", "<사설>")

PARTS: tuple[Part, ...] = (
    Part(1, "편의점업계", "CU · GS25 · 세븐일레븐 · 이마트24",
         ("편의점", "세븐일레븐", "CU", "GS25", "이마트24", "BGF리테일", "GS리테일", "코리아세븐"),
         ("편의점", "세븐일레븐", "코리아세븐", "GS25", "이마트24", "BGF리테일", "BGF", "CU", "씨유"),
         "#008061", "part1", 10),
    Part(2, "그룹 계열사", "롯데 및 롯데그룹 계열사",
         ("롯데그룹", "롯데", "롯데쇼핑", "롯데웰푸드", "롯데칠성", "롯데케미칼", "롯데호텔", "롯데지주"),
         ("롯데",),
         "#E1251B", "part2", 10),
    Part(3, "유통 관련 이슈", "주요 유통사 · 유통산업 전반",
         ("유통업계", "대형마트", "백화점 매출", "이커머스", "쿠팡", "이마트", "홈플러스", "신세계 유통", "현대백화점"),
         ("유통", "대형마트", "백화점", "이커머스", "온라인쇼핑", "쿠팡", "이마트", "홈플러스", "신세계", "현대백화점",
          "컬리", "알리익스프레스", "테무", "SSG", "11번가", "다이소", "올리브영", "소매판매"),
         "#F58220", "part3", 8),
    Part(4, "경제 · 사회", "당일 핵심 경제 · 사회 이슈",
         ("경제 동향", "기준금리", "환율", "소비자물가", "코스피", "고용 동향", "내수 소비", "수출 실적"),
         ("경제", "금리", "환율", "물가", "증시", "코스피", "고용", "부동산", "소비", "수출", "성장률", "경기", "GDP"),
         "#1F3D33", "part4", 6),
    Part(5, "대관동향", "공정위 · 정부기관 제재 · 규제 · 정책",
         ("공정거래위원회", "공정위 과징금", "공정위 제재", "유통 규제", "가맹사업법", "대규모유통업법", "국정감사 유통"),
         ("공정위", "공정거래", "과징금", "가맹사업", "가맹점", "대규모유통업법", "유통산업발전법", "의무휴업",
          "영업규제", "식약처", "산업통상", "중기부", "소상공인", "플랫폼법"),
         "#6A4CF0", "part5", 8,
         combo=(("^국회", "법안", "개정안", "시행령", "규제", "제재", "국정감사", "^정부", "^정책"),
                ("유통", "편의점", "마트", "가맹", "프랜차이즈", "소상공인", "플랫폼", "소비자", "자영업"))),
    Part(6, "기타", "오피니언 · 칼럼 · 기업 사회공헌",
         ("사설 유통", "칼럼 편의점", "기업 사회공헌", "ESG 기부", "상생 협력"),
         ("사회공헌", "기부", "봉사", "ESG", "상생", "나눔", "후원") + OPINION_MARKERS,
         "#8A6A2B", "part6", 6),
)

PART_BY_NO = {p.no: p for p in PARTS}

# 제목에 들어 있으면 브리핑에서 제외 (롯데 자이언츠 등 스포츠·연예 기사)
EXCLUDE_KEYWORDS = ("야구", "자이언츠", "KBO", "골든글러브", "투수", "타자", "홈런", "구단", "외인", "프로농구",
                    "프로배구", "K리그", "축구", "배구", "연예", "아이돌", "예능", "불펜", "마운드", "타율",
                    "롯데캐슬", "[포토]", "[사진]", "[인사]", "[부고]", "주식 매매 상위")


# ── 3. 실행 설정 (환경변수) ───────────────────────────────────────────────
def env(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip()


@dataclass
class Settings:
    naver_client_id: str = field(default_factory=lambda: env("NAVER_CLIENT_ID"))
    naver_client_secret: str = field(default_factory=lambda: env("NAVER_CLIENT_SECRET"))
    naver_api: str = field(default_factory=lambda: env("NAVER_API", "hub"))      # hub | devcenter
    claude_model: str = field(default_factory=lambda: env("CLAUDE_MODEL", "claude-opus-5-5"))
    use_llm: bool = field(default_factory=lambda: env("USE_LLM", "auto") != "false")
    smtp_host: str = field(default_factory=lambda: env("SMTP_HOST"))
    smtp_port: int = field(default_factory=lambda: int(env("SMTP_PORT", "587") or 587))
    smtp_user: str = field(default_factory=lambda: env("SMTP_USER"))
    smtp_password: str = field(default_factory=lambda: env("SMTP_PASSWORD"))
    mail_from: str = field(default_factory=lambda: env("MAIL_FROM") or env("SMTP_USER"))
    mail_to: tuple[str, ...] = field(
        default_factory=lambda: tuple(a.strip() for a in env("MAIL_TO").split(",") if a.strip()))
    admin_email: str = field(default_factory=lambda: env("ADMIN_EMAIL"))
    fetch_workers: int = field(default_factory=lambda: int(env("FETCH_WORKERS", "8") or 8))
    llm_workers: int = field(default_factory=lambda: int(env("LLM_WORKERS", "4") or 4))

    @property
    def has_naver(self) -> bool:
        return bool(self.naver_client_id and self.naver_client_secret)

    @property
    def has_smtp(self) -> bool:
        return bool(self.smtp_host and self.mail_from)
