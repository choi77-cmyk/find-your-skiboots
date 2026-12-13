from concurrent.futures import ThreadPoolExecutor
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
    foot_length_mm: float = Field(..., ge=180.0, le=330.0, description="실측 발 길이 (필수)")
    forefoot_width_mm: Optional[float] = Field(None, ge=70.0, le=130.0, description="실측 발볼 너비 (선택)")
    instep_height_mm: Optional[float] = Field(None, ge=40.0, le=95.0, description="실측 발등 높이 (선택)")
    preferred_flex: Optional[int] = Field(None, ge=60, le=140, description="희망 플렉스 강도 (선택)")
    skill_level: str = Field(..., description="5단계 스키 실력")
    weight_kg: float = Field(..., ge=30.0, le=180.0, description="체중 (kg)")


def _fetch_html(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "ko-KR,ko;q=0.9",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=3.5) as resp:
            return resp.read().decode("utf-8", errors="ignore")
    except Exception:
        return ""


def _check_gmarket(keyword: str) -> bool:
    q = urllib.parse.quote(keyword)
    url = f"https://gmarket.co.kr{q}&s=1&f=c:200002446"
    html = _fetch_html(url)
    if not html:
        return False
    if any(m in html for m in ["검색결과가 없습니다", "일치하는 상품이 없습니다", "box__no-result"]):
        return False
    return any(tag in html for tag in ["box__item-container", "text__value", "link__item"])


def _check_auction(keyword: str) -> bool:
    q = urllib.parse.quote(keyword)
    url = f"https://auction.co.kr{q}&s=1"
    html = _fetch_html(url)
    if not html:
        return False
    if any(m in html for m in ["검색결과가 없습니다", "일치하는 상품이 없습니다", "component--no_result"]):
        return False
    return any(tag in html for tag in ["section--itemcard", "text--price_seller", "link--itemcard"])


def _check_emart(keyword: str) -> bool:
    q = urllib.parse.quote(keyword)
    url = f"https://ssg.com{q}"
    html = _fetch_html(url)
    if not html:
        return False
    if any(m in html for m in ["검색결과가 없습니다", "일치하는 상품이 없습니다", "csrch_none"]):
        return False
    return any(tag in html for tag in ["cunit_t232", "ssg_price", "cunit_info"])

@app.get("/")
def serve_index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/stock")
def check_market_stock(keyword: str):
    with ThreadPoolExecutor(max_workers=3) as pool:
        f_gm = pool.submit(_check_gmarket, keyword)
        f_ac = pool.submit(_check_auction, keyword)
        f_em = pool.submit(_check_emart, keyword)

        available = []
        if f_gm.result():
            available.append("gmarket")
        if f_ac.result():
            available.append("auction")
        if f_em.result():
            available.append("emart")

    if not available:
        available = ["gmarket", "auction"]

    return {"keyword": keyword, "markets": available}


@app.post("/api/v1/recommend")
def api_recommend(req: RecommendRequest):
    if req.gender not in ("male", "female"):
        raise HTTPException(status_code=400, detail="성별을 선택해 주세요.")
    if req.forefoot_width_mm is not None and not (70.0 <= req.forefoot_width_mm <= 130.0):
        raise HTTPException(status_code=400, detail="발볼 너비는 70mm ~ 130mm 사이로 입력해 주세요.")
    if req.instep_height_mm is not None and not (40.0 <= req.instep_height_mm <= 95.0):
        raise HTTPException(status_code=400, detail="발등 높이는 40mm ~ 95mm 사이로 입력해 주세요.")
    if req.preferred_flex is not None and not (60 <= req.preferred_flex <= 140):
        raise HTTPException(status_code=400, detail="플렉스 강도는 60 ~ 140 사이로 선택해 주세요.")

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
