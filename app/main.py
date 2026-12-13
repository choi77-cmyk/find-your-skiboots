from pathlib import Path
from typing import Optional
import urllib.parse
import urllib.request

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.matching.recommender import recommend_boots
from app.reconstruction.anatomical_analyzer import analyze_foot_anatomy

app = FastAPI(title="FIND_YOUR_SKIBOOTS API")

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class RecommendRequest(BaseModel):
    gender: str = Field(..., description="성별 (male / female)")
    foot_length_mm: float = Field(..., ge=180.0, le=330.0)
    forefoot_width_mm: Optional[float] = Field(None, ge=70.0, le=130.0)
    instep_height_mm: Optional[float] = Field(None, ge=40.0, le=95.0)
    preferred_flex: Optional[int] = Field(None, ge=60, le=140)
    skill_level: str = Field(...)
    weight_kg: float = Field(..., ge=30.0, le=180.0)


def _fetch_html(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "ko-KR,ko;q=0.9",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            return resp.read().decode("utf-8", errors="ignore")
    except Exception:
        return ""


def _check_markets_via_aggregator(keyword: str) -> list[str]:
    q = urllib.parse.quote(keyword)
    url = f"https://danawa.com{q}&module=goods&act=dispMain"
    html = _fetch_html(url)
    if not html:
        return []

    no_markers = ["검색결과가 없습니다", "일치하는 상품이 없습니다", "no_result_wrap"]
    if any(m in html for m in no_markers):
        return []

    body_part = html.split("product_list")[1][:40000] if "product_list" in html else html[:40000]
    found = []

    if any(k in body_part for k in ["G마켓", "gmarket", "지마켓"]):
        found.append("gmarket")
    if any(k in body_part for k in ["옥션", "auction"]):
        found.append("auction")
    if any(k in body_part for k in ["이마트몰", "SSG", "신세계몰", "emart"]):
        found.append("emart")
    if any(k in body_part for k in ["쿠팡", "coupang"]):
        found.append("coupang")

    return found


@app.get("/")
def serve_index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/stock")
def check_market_stock(keyword: str):
    available = _check_markets_via_aggregator(keyword)
    if not available:
        parts = keyword.split()
        if len(parts) >= 2:
            short_kw = f"{parts[0]} {parts[1]} 스키부츠"
            available = _check_markets_via_aggregator(short_kw)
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

    recommendations = recommend_boots(
        anatomy=anatomy_summary,
        skill_level=req.skill_level,
        weight_kg=req.weight_kg,
        preferred_flex=req.preferred_flex,
    )

    return {
        "anatomy_summary": anatomy_summary,
        "top_recommendations": recommendations,
    }


@app.get("/static/logo.jpg")
async def get_logo():
    return FileResponse(str(STATIC_DIR / "logo.jpg"))
