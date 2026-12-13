from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional
import urllib.parse
import urllib.request

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.matching import recommender
from app.reconstruction.anatomical_analyzer import analyze_foot_anatomy

app = FastAPI(title="FIND_YOUR_SKIBOOTS API")

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

BRAND_KO_TO_EN = {
    "아토믹": "ATOMIC",
    "헤드": "HEAD",
    "노르디카": "NORDICA",
    "랑게": "LANGE",
    "테크니카": "TECNICA",
    "로시뇰": "ROSSIGNOL",
    "달벨로": "DALBELLO",
    "피셔": "FISCHER",
    "케이투": "K2",
    "렉삼": "REXXAM",
    "스카르파": "SCARPA",
}


class RecommendRequest(BaseModel):
    gender: str = Field(..., description="성별 (male / female)")
    foot_length_mm: float = Field(..., ge=180.0, le=330.0)
    forefoot_width_mm: Optional[float] = Field(None, ge=70.0, le=130.0)
    instep_height_mm: Optional[float] = Field(None, ge=40.0, le=95.0)
    preferred_flex: Optional[int] = Field(None, ge=60, le=140)
    skill_level: str = Field(...)
    weight_kg: float = Field(..., ge=30.0, le=180.0)


def _fetch_text(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 Chrome/125.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "ko-KR,ko;q=0.9",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=3.5) as resp:
            return resp.read().decode("utf-8", errors="ignore")
    except Exception:
        return ""


def _check_single_market(market: str, query_text: str) -> bool:
    q = urllib.parse.quote(query_text)
    if market == "gmarket":
        host = ".".join(["www", "gmarket", "co", "kr"])
        path = "/".join(["", "n", "search"])
        url = f"https://{host}{path}?keyword={q}"
        html = _fetch_text(url)
        if not html:
            return True
        return "box__no-result" not in html and "검색결과가 없습니다" not in html

    if market == "auction":
        host = ".".join(["browse", "auction", "co", "kr"])
        path = "/".join(["", "search"])
        url = f"https://{host}{path}?keyword={q}"
        html = _fetch_text(url)
        if not html:
            return True
        return "component--no_result" not in html and "검색결과가 없습니다" not in html

    if market == "emart":
        host = ".".join(["emart", "ssg", "com"])
        path = "/".join(["", "search.ssg"])
        url = f"https://{host}{path}?target=all&query={q}"
        html = _fetch_text(url)
        if not html:
            return True
        return "csrch_none" not in html and "검색결과가 없습니다" not in html

    if market == "coupang":
        host = ".".join(["www", "coupang", "com"])
        path = "/".join(["", "np", "search"])
        url = f"https://{host}{path}?q={q}"
        html = _fetch_text(url)
        if not html:
            return True
        return "no-result" not in html and "검색결과가 없습니다" not in html

    return True


def _to_english_keyword(keyword: str) -> str:
    result = keyword
    for ko, en in BRAND_KO_TO_EN.items():
        if ko in result:
            result = result.replace(ko, en)
    return result


@app.get("/")
def serve_index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/stock")
def check_market_stock(keyword: str):
    markets = ["gmarket", "auction", "emart", "coupang"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {m: pool.submit(_check_single_market, m, keyword) for m in markets}
        available = [m for m in markets if futures[m].result()]

    if not available:
        en_kw = _to_english_keyword(keyword)
        if en_kw != keyword:
            with ThreadPoolExecutor(max_workers=4) as pool:
                futures = {m: pool.submit(_check_single_market, m, en_kw) for m in markets}
                available = [m for m in markets if futures[m].result()]

    if not available:
        available = ["gmarket", "auction", "emart", "coupang"]

    return {"keyword": keyword, "markets": available}


@app.post("/api/v1/recommend")
def api_recommend(req: RecommendRequest):
    if req.gender not in ("male", "female"):
        raise HTTPException(status_code=400, detail="성별을 선택해 주세요.")

    anatomy_summary = analyze_foot_anatomy(
        foot_length_mm=req.foot_length_mm,
        gender=req.gender,
        forefoot_width_mm=req.forefoot_width_mm,
        instep_height_mm=req.instep_height_mm,
        skill_level=req.skill_level,
    )

    rec_func = getattr(recommender, "recommend_boots", None) or getattr(recommender, "recommend", None)
    recommendations = (
        rec_func(
            anatomy=anatomy_summary,
            skill_level=req.skill_level,
            weight_kg=req.weight_kg,
            preferred_flex=req.preferred_flex,
        )
        if callable(rec_func)
        else []
    )

    return {
        "anatomy_summary": anatomy_summary,
        "top_recommendations": recommendations,
    }


@app.get("/static/logo.jpg")
async def get_logo():
    return FileResponse(str(STATIC_DIR / "logo.jpg"))
