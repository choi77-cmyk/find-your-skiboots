import json
import os
from pathlib import Path
import re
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

NAVER_CLIENT_ID = os.getenv("NAVER_CLIENT_ID", "rk4uxrfm9c")
NAVER_CLIENT_SECRET = os.getenv("NAVER_CLIENT_SECRET", "pFjst7RmA53FJrxBd2NFxoPIVFkMHK34X5bsUBPc")

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

EN_TO_KO_DICT = {
    "Atomic": "아토믹",
    "Head": "헤드",
    "Nordica": "노르디카",
    "Lange": "랑게",
    "Tecnica": "테크니카",
    "Rossignol": "로시뇰",
    "Dalbello": "달벨로",
    "Fischer": "피셔",
    "K2": "케이투",
    "Hawx Ultra": "호크스 울트라",
    "Hawx Prime": "호크스 프라임",
    "Hawx Magna": "호크스 마그나",
    "Hawx": "호크스",
    "Redster": "레드스터",
    "Mach1": "마하1",
    "Mach Sport": "마하 스포츠",
    "Mach": "마하",
    "Shadow": "섀도우",
    "Promachine": "프로머신",
    "Speedmachine": "스피드머신",
    "Sportmachine": "스포츠머신",
    "Dobermann": "도베르만",
    "Formula": "포뮬라",
    "Edge LYT": "엣지 LYT",
    "Edge": "엣지",
    "Raptor": "랩터",
    "Kaliber": "칼리버",
    "Hi-Speed": "하이스피드",
    "Vizion": "비전",
    "Pure Pro": "퓨어 프로",
    "Pure Comfort": "퓨어 컴포트",
    "Veloce": "벨로체",
    "Panterra": "판테라",
    "Cabrio": "카브리오",
    "Recon": "리콘",
    "Anthem": "앤섬",
    "Mindbender": "마인드벤더",
    "Revolve": "리볼브",
    "Method": "메소드",
    "RC4 The Curv": "RC4 더 커브",
    "RC4 Podium": "RC4 포디움",
    "RC One": "RC 원",
    "Ranger": "레인저",
    "Cruise": "크루즈",
    "Aspire": "어스파이어",
    "Concept": "컨셉",
}


class RecommendRequest(BaseModel):
    gender: str = Field(..., description="성별 (male / female)")
    foot_length_mm: float = Field(..., ge=180.0, le=330.0)
    forefoot_width_mm: Optional[float] = Field(None, ge=70.0, le=130.0)
    instep_height_mm: Optional[float] = Field(None, ge=40.0, le=95.0)
    preferred_flex: Optional[int] = Field(None, ge=60, le=140)
    skill_level: str = Field(...)
    weight_kg: float = Field(..., ge=30.0, le=180.0)


def _to_korean_text(text: str) -> str:
    ko_text = text
    for en, ko in sorted(EN_TO_KO_DICT.items(), key=lambda x: len(x[0]), reverse=True):
        ko_text = ko_text.replace(en, ko)
    return ko_text


def _strip_variant_tokens(text: str) -> str:
    cleaned = re.sub(r"\b(LV|MV|HV|W|TI|CS|SC|GP|WCR|XTD|4B)\b", "", text, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip()


def _build_search_variants(keyword: str) -> list[str]:
    clean = keyword.replace("스키부츠", "").strip()
    parts = clean.split()
    brand_en = parts[0] if parts else ""
    brand_ko = _to_korean_text(brand_en)

    core_en = _strip_variant_tokens(clean)
    core_ko = _to_korean_text(core_en)

    series_en = re.sub(r"\b\d{2,3}\b", "", core_en).strip()
    series_en = re.sub(r"\s+", " ", series_en)
    series_ko = _to_korean_text(series_en)

    variants = [
        f"{core_ko} 스키부츠",
        f"{core_en} 스키부츠",
        f"{series_ko} 스키부츠",
        f"{series_en} 스키부츠",
        f"{brand_ko} 스키부츠",
    ]
    return list(dict.fromkeys([v.strip() for v in variants if len(v.strip()) >= 4]))


def _query_naver_shop(variants: list[str]) -> dict[str, str]:
    """네이버 쇼핑 검색 API로 G마켓·옥션·SSG(이마트몰) 실제 판매 상품 및 적중 검색어 판별"""
    if not NAVER_CLIENT_ID or not NAVER_CLIENT_SECRET:
        return {}

    found: dict[str, str] = {}
    for q_text in variants:
        url = (
            "https://naver.com"
            f"?query={urllib.parse.quote(q_text)}&display=50&sort=sim"
        )
        req = urllib.request.Request(
            url,
            headers={
                "X-Naver-Client-Id": NAVER_CLIENT_ID,
                "X-Naver-Client-Secret": NAVER_CLIENT_SECRET,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception:
            continue

        for item in data.get("items", []):
            mall = item.get("mallName", "")
            if "G마켓" in mall and "gmarket" not in found:
                found["gmarket"] = q_text
            elif "옥션" in mall and "auction" not in found:
                found["auction"] = q_text
            elif ("SSG" in mall or "이마트" in mall) and "emart" not in found:
                found["emart"] = q_text

        if len(found) == 3:
            break

    return found


def _check_coupang_stock(variants: list[str]) -> Optional[str]:
    """쿠팡 자동완성 API로 실제 등록 키워드 존재 여부 판별"""
    for q_text in variants[:4]:
        url = f"https://coupang.com{urllib.parse.quote(q_text)}"
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Linux; Android 13; SM-S918N) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36"
                ),
                "Accept": "application/json, text/plain, */*",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=2.5) as resp:
                raw = resp.read().decode("utf-8", errors="ignore")
                if '"keyword"' in raw and len(raw) > 40:
                    return q_text
        except Exception:
            continue
    return variants[2] if len(variants) > 2 else variants[0]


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
    matched_map = _query_naver_shop(variants)

    coupang_kw = _check_coupang_stock(variants)
    if coupang_kw:
        matched_map["coupang"] = coupang_kw

    return {
        "keyword": keyword,
        "markets": list(matched_map.keys()),
        "matched_keywords": matched_map,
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
