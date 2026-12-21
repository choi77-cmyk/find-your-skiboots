from collections import defaultdict, deque
import json
from pathlib import Path
import re
import time
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.matching import recommender
from app.reconstruction.anatomical_analyzer import analyze_foot_anatomy

# 외부 API 스키마 노출 방지를 위해 docs/openapi 비활성화
app = FastAPI(
    title="FIND_YOUR_SKIBOOTS API",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

BASE_DIR = Path(__file__).resolve().parent
ROOT_DIR = BASE_DIR.parent
STATIC_DIR = BASE_DIR / "static"
LIVE_STOCK_PATH = ROOT_DIR / "data" / "live_stock.json"

# ==========================================
# 정밀 봇 차단 & 슬라이딩 윈도우 Rate Limit
# ==========================================
BOT_UA_PATTERN = re.compile(
    r"(python-requests|aiohttp|httpx|curl|wget|"
    r"scrapy|selenium|playwright|puppeteer|"
    r"phantomjs|headless|httpclient|java/|"
    r"go-http-client|libwww-perl|nikto|sqlmap|"
    r"masscan|nmap|semrush|ahrefs|mj12bot|dotbot)",
    re.I,
)

GOOD_BOT_PATTERN = re.compile(
    r"(Googlebot|Yeti|NaverBot|Daum|Bingbot|"
    r"Slurp|DuckDuckBot)",
    re.I,
)

_ip_hits: dict[str, deque[float]] = defaultdict(deque)
_blocked_ips: dict[str, float] = {}

# 한 번 추천 조회 시 부츠 5~10개에 대해 /api/stock이 연달아 호출되므로
# 일반 사용자 오탐 방지를 위해 1분(60초)당 45회로 여유 있게 설정
API_RATE_LIMIT = 45
API_WINDOW_SEC = 60.0
BLOCK_DURATION_SEC = 600


def _get_client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    xri = request.headers.get("x-real-ip")
    if xri:
        return xri.strip()
    return request.client.host if request.client else "unknown"


@app.middleware("http")
async def precision_bot_guard(request: Request, call_next):
    path = request.url.path
    if path.startswith("/static/") or path == "/favicon.ico":
        return await call_next(request)

    ip = _get_client_ip(request)
    now = time.time()

    # 1단계: 임시 차단된 IP 확인
    unblock_at = _blocked_ips.get(ip, 0.0)
    if unblock_at > now:
        remain = int(unblock_at - now)
        return JSONResponse(
            status_code=429,
            content={
                "detail": "비정상적인 다량 요청이 감지되어 "
                f"일시 차단되었습니다. ({remain}초 후 해제)"
            },
        )
    elif unblock_at:
        _blocked_ips.pop(ip, None)

    ua = request.headers.get("user-agent", "").strip()
    accept_lang = request.headers.get("accept-language", "")

    # 2단계: User-Agent 누락·악성 스크래퍼 차단 & 브라우저 필수 헤더 검증
    if not GOOD_BOT_PATTERN.search(ua):
        if not ua or len(ua) < 12 or BOT_UA_PATTERN.search(ua):
            return JSONResponse(
                status_code=403,
                content={"detail": "허용되지 않은 접근 방식입니다."},
            )
        if path.startswith("/api/") and not accept_lang:
            return JSONResponse(
                status_code=403,
                content={"detail": "정상 브라우저 요청만 허용됩니다."},
            )

    # 3단계: /api/ 엔드포인트 슬라이딩 윈도우 속도 제한
    if path.startswith("/api/"):
        q = _ip_hits[ip]
        while q and now - q[0] > API_WINDOW_SEC:
            q.popleft()
        q.append(now)

        if len(q) > API_RATE_LIMIT:
            _blocked_ips[ip] = now + BLOCK_DURATION_SEC
            _ip_hits.pop(ip, None)
            return JSONResponse(
                status_code=429,
                content={
                    "detail": "요청 한도를 초과하여 10분간 "
                    "접근이 제한됩니다."
                },
            )

    return await call_next(request)


app.mount(
    "/static",
    StaticFiles(directory=str(STATIC_DIR)),
    name="static",
)


class RecommendRequest(BaseModel):
    gender: str = Field(...)
    foot_length_mm: float = Field(..., ge=180.0, le=330.0)
    forefoot_width_mm: Optional[float] = Field(
        None, ge=70.0, le=130.0
    )
    instep_height_mm: Optional[float] = Field(
        None, ge=40.0, le=95.0
    )
    preferred_flex: Optional[int] = Field(None, ge=60, le=140)
    skill_level: str = Field(...)
    weight_kg: float = Field(..., ge=30.0, le=180.0)


def _normalize_key(text: str) -> str:
    return re.sub(r"[^a-z0-9가-힣]", "", text.lower())


VALID_MONDO_SIZES = {str(s) for s in range(220, 310, 5)}


def _clean_mondo_sizes(raw_list) -> list[str]:
    if not isinstance(raw_list, list):
        return []
    cleaned = set()
    for item in raw_list:
        s = str(item or "").strip()
        half = re.search(r"\b(2[2-9])\.5\b", s)
        if half:
            cleaned.add(f"{half.group(1)}5")
            continue
        m = re.search(r"(2[2-9][05]|30[05])", s)
        if m and m.group(1) in VALID_MONDO_SIZES:
            cleaned.add(m.group(1))
    return sorted(cleaned, key=int)


def _load_live_stock() -> dict:
    if not LIVE_STOCK_PATH.exists():
        return {}
    try:
        data = json.loads(
            LIVE_STOCK_PATH.read_text(encoding="utf-8")
        )
        return data.get("items", {})
    except Exception:
        return {}


def _extract_item_dict(item) -> dict:
    if isinstance(item, dict):
        return item
    if hasattr(item, "model_dump"):
        return item.model_dump()
    if hasattr(item, "dict"):
        return item.dict()
    return dict(vars(item))


@app.get("/")
def serve_index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/stock")
def check_market_stock(keyword: str):
    default_markets = [
        "gmarket",
        "auction",
        "lotteon",
        "emart",
        "coupang",
    ]
    empty_res = {
        "keyword": keyword,
        "in_stock": False,
        "best_keyword": "",
        "min_price": 0,
        "markets": [],
        "direct_urls": {},
        "market_details": {},
    }
    if "스키부츠" not in keyword:
        return empty_res

    model_key = keyword.replace("스키부츠", "").strip()
    stock_items = _load_live_stock()
    if not stock_items:
        return empty_res

    entry = stock_items.get(model_key)
    if not entry:
        norm_target = _normalize_key(model_key)
        for k, v in stock_items.items():
            if _normalize_key(k) == norm_target:
                entry = v
                break

    if not entry or not entry.get("in_stock"):
        return empty_res

    mkt_dict = entry.get("markets", {})
    direct_urls = {}
    market_details = {}
    for m, info in mkt_dict.items():
        if isinstance(info, dict):
            if info.get("url"):
                direct_urls[m] = info["url"]
            raw_sizes = (
                info.get("available_sizes")
                or info.get("sizes")
                or []
            )
            clean_sizes = _clean_mondo_sizes(raw_sizes)
            market_details[m] = {
                "title": info.get("title", ""),
                "price": info.get("price", 0),
                "url": info.get("url", ""),
                "available_sizes": clean_sizes,
            }

    return {
        "keyword": keyword,
        "in_stock": True,
        "best_keyword": entry.get("best_keyword") or keyword,
        "min_price": entry.get("min_price", 0),
        "markets": list(mkt_dict.keys()) or default_markets,
        "direct_urls": direct_urls,
        "market_details": market_details,
    }


@app.post("/api/v1/recommend")
def api_recommend(req: RecommendRequest):
    if req.gender not in ("male", "female"):
        raise HTTPException(
            status_code=400, detail="성별을 선택해 주세요."
        )

    anatomy_summary = analyze_foot_anatomy(
        foot_length_mm=req.foot_length_mm,
        gender=req.gender,
        forefoot_width_mm=req.forefoot_width_mm,
        instep_height_mm=req.instep_height_mm,
        skill_level=req.skill_level,
    )

    rec_func = getattr(
        recommender, "recommend_boots", None
    ) or getattr(recommender, "recommend", None)
    raw_recs = (
        rec_func(
            anatomy=anatomy_summary,
            skill_level=req.skill_level,
            weight_kg=req.weight_kg,
            preferred_flex=req.preferred_flex,
        )
        if callable(rec_func)
        else []
    )

    opposite = "female" if req.gender == "male" else "male"
    filtered_recs = []
    for raw_item in raw_recs:
        item = _extract_item_dict(raw_item)
        item_gender = (
            str(item.get("gender", "unisex")).lower().strip()
        )
        model_name = str(item.get("model", ""))
        is_women = bool(
            re.search(
                r"(\bW\b|\bWMN\b|\bWOMENS?\b|여성)",
                model_name,
                re.IGNORECASE,
            )
        )

        if item_gender == opposite:
            continue
        if req.gender == "male" and is_women:
            continue
        if req.gender == "female" and item_gender == "male":
            continue
        filtered_recs.append(item)

    return {
        "anatomy_summary": anatomy_summary,
        "top_recommendations": filtered_recs[:10],
    }


@app.get("/static/logo.jpg")
async def get_logo():
    return FileResponse(str(STATIC_DIR / "logo.jpg"))
