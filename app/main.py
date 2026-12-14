from concurrent.futures import ThreadPoolExecutor
import json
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
ROOT_DIR = BASE_DIR.parent
STATIC_DIR = BASE_DIR / "static"
BOOTS_DB_PATH = ROOT_DIR / "data" / "boots_db.json"

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

BRAND_EN_TO_KO = {
    "ATOMIC": "아토믹",
    "HEAD": "헤드",
    "NORDICA": "노르디카",
    "LANGE": "랑게",
    "TECNICA": "테크니카",
    "ROSSIGNOL": "로시뇰",
    "DALBELLO": "달벨로",
    "FISCHER": "피셔",
    "K2": "케이투",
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
                "Mozilla/5.0 (Linux; Android 13; SM-S918N) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Mobile Safari/537.36"
            ),
            "Accept": "text/html,application/json,*/*;q=0.8",
            "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            return resp.read().decode("utf-8", errors="ignore")
    except Exception:
        return ""


def _build_search_variants(keyword: str) -> list[str]:
    clean = keyword.replace("스키부츠", "").strip()
    parts = clean.split()
    variants = [clean]
    if parts:
        up_brand = parts[0].upper()
        if up_brand in BRAND_EN_TO_KO:
            ko_variant = " ".join([BRAND_EN_TO_KO[up_brand]] + parts[1:])
            variants.append(ko_variant)
    if len(parts) >= 3:
        variants.append(" ".join(parts[:3]))
    return list(dict.fromkeys(variants))


def _check_single_market(market: str, variants: list[str]) -> bool:
    for term in variants:
        q = urllib.parse.quote(f"{term} 스키부츠")
        if market == "gmarket":
            host = ".".join(["m", "gmarket", "co", "kr"])
            path = "/".join(["", "n", "search"])
            html = _fetch_text(f"https://{host}{path}?keyword={q}")
            if html and ("item_info" in html or "goodsCode" in html or "box__item-container" in html):
                if "box__no-result" not in html and "검색결과가 없습니다" not in html:
                    return True

        elif market == "auction":
            host = ".".join(["m", "auction", "co", "kr"])
            path = "/".join(["", "n", "search"])
            html = _fetch_text(f"https://{host}{path}?keyword={q}")
            if html and ("item_info" in html or "itemno" in html or "component--item" in html):
                if "component--no_result" not in html and "검색결과가 없습니다" not in html:
                    return True

        elif market == "emart":
            host = ".".join(["m", "ssg", "com"])
            path = "/".join(["", "search.ssg"])
            html = _fetch_text(f"https://{host}{path}?target=all&query={q}")
            if html and ("itemId" in html or "cunit_info" in html or "tmpl_itemlist" in html):
                if "csrch_none" not in html and "검색결과가 없습니다" not in html:
                    return True

        elif market == "coupang":
            host = ".".join(["www", "coupang", "com"])
            path = "/".join(["", "np", "search"])
            html = _fetch_text(f"https://{host}{path}?q={q}")
            if html and ("search-product" in html or "product-item" in html):
                if "no-result" not in html and "검색결과가 없습니다" not in html:
                    return True

    return False


@app.get("/")
def serve_index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/boots")
def get_boots_db():
    if not BOOTS_DB_PATH.exists():
        return []
    with open(BOOTS_DB_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


@app.get("/api/stock")
def check_market_stock(keyword: str):
    variants = _build_search_variants(keyword)
    markets = ["gmarket", "auction", "emart", "coupang"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {m: pool.submit(_check_single_market, m, variants) for m in markets}
        available = [m for m in markets if futures[m].result()]

    return {"keyword": keyword, "variants": variants, "markets": available}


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
