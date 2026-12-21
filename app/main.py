import json
from pathlib import Path
import re
from typing import Optional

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
LIVE_STOCK_PATH = ROOT_DIR / "data" / "live_stock.json"

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class RecommendRequest(BaseModel):
    gender: str = Field(...)
    foot_length_mm: float = Field(..., ge=180.0, le=330.0)
    forefoot_width_mm: Optional[float] = Field(None, ge=70.0, le=130.0)
    instep_height_mm: Optional[float] = Field(None, ge=40.0, le=95.0)
    preferred_flex: Optional[int] = Field(None, ge=60, le=140)
    skill_level: str = Field(...)
    weight_kg: float = Field(..., ge=30.0, le=180.0)


def _normalize_key(text: str) -> str:
    return re.sub(r"[^a-z0-9가-힣]", "", text.lower())


def _load_live_stock() -> dict:
    if not LIVE_STOCK_PATH.exists():
        return {}
    try:
        data = json.loads(LIVE_STOCK_PATH.read_text(encoding="utf-8"))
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
    default_markets = ["gmarket", "auction", "lotteon", "emart", "coupang"]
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

    if not entry:
        return empty_res

    if not entry.get("in_stock"):
        return {
            "keyword": keyword,
            "in_stock": False,
            "best_keyword": "",
            "min_price": 0,
            "markets": [],
            "direct_urls": {},
            "market_details": {},
        }

    mkt_dict = entry.get("markets", {})
    direct_urls = {}
    market_details = {}
    for m, info in mkt_dict.items():
        if isinstance(info, dict):
            if info.get("url"):
                direct_urls[m] = info["url"]
            market_details[m] = {
                "price": info.get("price", 0),
                "available_sizes": info.get("available_sizes") or info.get("sizes") or [],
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
        raise HTTPException(status_code=400, detail="성별을 선택해 주세요.")

    anatomy_summary = analyze_foot_anatomy(
        foot_length_mm=req.foot_length_mm,
        gender=req.gender,
        forefoot_width_mm=req.forefoot_width_mm,
        instep_height_mm=req.instep_height_mm,
        skill_level=req.skill_level,
    )

    rec_func = getattr(recommender, "recommend_boots", None) or getattr(
        recommender, "recommend", None
    )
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
        item_gender = str(item.get("gender", "unisex")).lower().strip()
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

