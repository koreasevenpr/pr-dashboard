"""뉴스레터식 요약 — Claude API(권장) / 본문 핵심 문장 발췌(키 없을 때 대체)."""
from __future__ import annotations

import json
import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor

from .collector import Article
from .config import PARTS, Settings

log = logging.getLogger(__name__)

MAX_BODY_CHARS = 8000   # 기사 한 건당 모델에 보내는 본문 길이 상한 (긴 연재·전문 게재 기사 비용 방지)

SYSTEM_PROMPT = """너는 유통기업 임직원이 아침에 읽는 뉴스 브리핑의 에디터다.
기사 본문만 근거로, 바쁜 실무자가 10초 안에 핵심을 파악할 수 있게 요약한다.

규칙
- bullets: 2~3개. 각 항목은 한 문장, 공백 포함 70자 이내, '~함', '~전망', '~계획' 같은 간결한 개조식으로 끝낸다.
- 첫 항목은 무엇이 일어났는지, 다음 항목은 수치·배경·영향 순으로 쓴다. 숫자와 고유명사는 본문 그대로 쓴다.
- 본문에 없는 내용, 추측, 평가는 쓰지 않는다. 기자명·사진 설명·광고 문구는 무시한다.
- part: 아래 분류 중 이 기사에 가장 맞는 번호 하나.
{parts}
- relevant: 위 6개 분류 어디에도 해당하지 않는 기사(동명이인, 무관한 'CU' 약어, 스포츠·연예 등)면 false.
"""

SCHEMA = {
    "type": "object",
    "properties": {
        "bullets": {"type": "array", "items": {"type": "string"}},
        "part": {"type": "integer", "enum": [p.no for p in PARTS]},
        "relevant": {"type": "boolean"},
    },
    "required": ["bullets", "part", "relevant"],
    "additionalProperties": False,
}

# 서버 측 거절 대체(fallbacks)를 지원하는 모델
FALLBACK_MODELS = {"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}


class ClaudeSummarizer:
    def __init__(self, settings: Settings):
        import anthropic  # 설치돼 있지 않으면 ImportError → 발췌 요약으로 대체

        self.anthropic = anthropic
        # 자격 증명은 환경에서 자동으로 읽음: ANTHROPIC_API_KEY 또는 `ant auth login` 프로필
        self.client = anthropic.Anthropic(timeout=60.0, max_retries=3)
        self.model = settings.claude_model
        self.disabled = False
        self._lock = threading.Lock()
        self.system = SYSTEM_PROMPT.format(
            parts="\n".join(f"  {p.no}. {p.title} — {p.subtitle}" for p in PARTS))

    def summarize(self, a: Article) -> bool:
        """성공하면 a.summary / a.part 를 채우고 True. 실패하면 False (호출 측에서 발췌 요약)."""
        if self.disabled:
            return False
        body = (a.body or a.description)[:MAX_BODY_CHARS]
        user = f"매체: {a.press}\n제목: {a.title}\n\n본문:\n{body}"
        kwargs = dict(
            model=self.model,
            max_tokens=2000,
            system=self.system,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        )
        A = self.anthropic
        try:
            if self.model in FALLBACK_MODELS:
                # 안전 분류기가 요청을 거절하면 서버가 다른 모델로 자동 재시도 (fallbacks="default")
                resp = self.client.beta.messages.create(
                    betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
            else:
                resp = self.client.messages.create(**kwargs)
        except A.AuthenticationError:
            self._disable("Claude API 인증 실패 — ANTHROPIC_API_KEY 또는 `ant auth login`을 확인하세요")
            return False
        except A.PermissionDeniedError:
            self._disable("Claude API 권한 없음")
            return False
        except A.NotFoundError:
            self._disable(f"모델을 찾을 수 없음: {self.model}")
            return False
        except A.RateLimitError:
            log.warning("Claude 요청 한도 초과(재시도 후) — 발췌 요약으로 대체: %s", a.title[:40])
            return False
        except A.APIStatusError as e:
            log.warning("Claude API 오류 %s (request_id=%s) — %s", e.status_code,
                        getattr(e, "request_id", None), a.title[:40])
            return False
        except A.APIConnectionError:
            log.warning("Claude API 연결 실패 — 발췌 요약으로 대체: %s", a.title[:40])
            return False
        except TypeError as e:              # 자격 증명이 전혀 없을 때 SDK가 던지는 오류
            self._disable(f"Claude API 자격 증명 없음 ({e})")
            return False
        except Exception as e:              # 예상치 못한 오류도 전체 실행은 멈추지 않음
            log.warning("Claude 요약 중 예외: %s — %s", e, a.title[:40])
            return False

        if resp.stop_reason == "refusal":
            log.info("Claude가 요약을 거절 — 발췌 요약으로 대체: %s", a.title[:40])
            return False
        text = next((b.text for b in reversed(resp.content) if b.type == "text"), "")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            log.warning("Claude 응답 JSON 파싱 실패 (stop_reason=%s)", resp.stop_reason)
            return False
        bullets = [b.strip() for b in data.get("bullets", []) if b.strip()][:3]
        if not bullets:
            return False
        a.summary = bullets
        a.summary_source = "claude"
        if not data.get("relevant", True) and not a.company:
            a.part = 0                      # 0 = 브리핑에서 제외
        elif data.get("part") in {p.no for p in PARTS} and not a.company:   # 보도자료는 Part 1 고정
            a.part = data["part"]
        return True

    def _disable(self, msg: str) -> None:
        with self._lock:
            if not self.disabled:
                log.error("%s. 이번 실행은 발췌 요약으로 진행합니다.", msg)
                self.disabled = True


# ── 발췌 요약 (API 키 없이 동작) ───────────────────────────────────────────
SENT_SPLIT = re.compile(r"(?<=[다요음함됨])\.\s+|(?<=[.!?])\s+(?=[가-힣A-Z\"“‘'(])")
NOISE = re.compile(r"(@|무단|전재|재배포|저작권|Copyright|ⓒ|▶|☞|구독|회원이 되시면|지면보기|입력\s*:|"
                   r"/\s*\S{2,4}\s*기자|제공\s*$)")
LEAD_TAG = re.compile(r"^\s*(?:[\[【(][^\]】)]{0,40}(?:기자|특파원|뉴스|=)[^\]】)]{0,20}[\]】)]\s*)+")


BYLINE = re.compile(r"[\[【(][^\]】)]{0,25}=[^\]】)]{0,25}[\]】)]\s*(?:[가-힣]{2,4}\s*(?:기자|특파원)\s*=?)?|"
                    r"[가-힣]{2,4}\s*(?:기자|특파원)\s*=")


def extractive_summary(a: Article, n: int = 3) -> list[str]:
    text = a.body or a.description
    if not text:
        return []
    text = BYLINE.sub(" ", text)
    from .classifier import norm_title, similar
    tkey = norm_title(a.title)
    sents = [LEAD_TAG.sub("", s).strip(" \n\t\"") for s in SENT_SPLIT.split(text.replace("\n", " "))]
    sents = [s for s in sents if 25 <= len(s) <= 220 and not NOISE.search(s)
             and not similar(norm_title(s), tkey, 0.8)]          # 제목을 그대로 반복한 문장 제외
    if not sents:
        return [text[:110] + ("…" if len(text) > 110 else "")]
    title_words = {w for w in re.findall(r"[가-힣A-Za-z0-9]{2,}", a.title)}
    scored = []
    for i, s in enumerate(sents[:25]):
        overlap = sum(1 for w in title_words if w in s)
        has_num = 0.5 if re.search(r"\d", s) else 0
        scored.append((overlap * 1.0 + has_num + max(0, 3 - i) * 0.8, i, s))
    top = sorted(sorted(scored, reverse=True)[:n], key=lambda x: x[1])
    out = []
    for _, _, s in top:
        s = s if s.endswith((".", "다", "요")) else s
        out.append(s if len(s) <= 120 else s[:118].rstrip() + "…")
    return out


def summarize_all(articles: list[Article], settings: Settings, use_llm: bool = True) -> None:
    summarizer: ClaudeSummarizer | None = None
    if use_llm:
        try:
            summarizer = ClaudeSummarizer(settings)
            log.info("요약 방식: Claude API (%s)", settings.claude_model)
        except Exception as e:
            log.warning("Claude 요약 사용 불가(%s) — 본문 발췌 요약으로 진행", e)

    def work(a: Article) -> None:
        if not (a.body or a.description):     # 요약할 텍스트가 없으면 제목+링크만 노출
            a.summary, a.summary_source = [], "none"
            return
        if summarizer and summarizer.summarize(a):
            return
        a.summary = extractive_summary(a)
        a.summary_source = "extractive" if a.body else "snippet"

    workers = settings.llm_workers if summarizer else 1
    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(work, articles))
    counts = {k: sum(1 for a in articles if a.summary_source == k) for k in ("claude", "extractive", "snippet")}
    log.info("요약 완료: %s", counts)
