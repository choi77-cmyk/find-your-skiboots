from concurrent.futures import ThreadPoolExecutor
import json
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
    "Redster": "레드스터",
    "Mach1": "마하1",
    "Mach Sport": "마하 스포츠",
    "Shadow": "섀도우",
    "Promachine": "프로머신",
    "Speedmachine": "스피드머신",
    "Sportmachine": "스포츠머신",
    "Dobermann": "도베르만",
    "Formula": "포뮬라",
    "Edge LYT": "엣지 LYT",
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


def _to_korean_text(text: str) -> str:
    ko_text = text
    for en, ko in sorted(EN_TO_KO_DICT.items(), key=lambda x: len(x[0]), reverse=True):
        ko_text = ko_text.replace(en, ko)
    return ko_text


def _strip_variant_tokens(text: str) -> str:
    # LV, MV, HV, W, TI, CS 등 한국 쇼핑몰 등록 시 자주 생략되는 약어 제거
    cleaned = re.sub(r"\b(LV|MV|HV|W|TI|CS|SC|GP|WCR|XTD|4B)\b", "", text, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip()


def _build_search_variants(keyword: str) -> list[str]:
    clean = keyword.replace("스키부츠", "").strip()
    ko_full = _to_korean_text(clean)

    # 약어를 제거한 핵심 모델명 (예: "Atomic Hawx Prime 100")
    core_en = _strip_variant_tokens(clean)
    core_ko = _to_korean_text(core_en)

    # 숫자(플렉스)까지 제외한 브랜드 + 시리즈명 (예: "Atomic Hawx Prime", "아토믹 호크스 프라임")
    series_en = re.sub(r"\b\d{2,3}\b", "", core_en).strip()
    series_en = re.sub(r"\s+", " ", series_en)
    series_ko = _to_korean_text(series_en)

    variants = [
        ko_full,
        clean,
        core_ko,
        core_en,
        series_ko,
        series_en,
    ]
    return list(dict.fromkeys([v.strip() for v in variants if len(v.strip()) >= 2]))


def _check_single_market(market: str, variants: list[str]) -> Optional[str]:
    for term in variants:
        search_str = f"{term} 스키부츠"
        q = urllib.parse.quote(search_str)
        if market == "gmarket":
            host = ".".join(["m", "gmarket", "co", "kr"])
            path = "/".join(["", "n", "search"])
            html = _fetch_text(f"https://{host}{path}?keyword={q}")
            if html and ("item_info" in html or "goodsCode" in html or "box__item-container" in html):
                if "box__no-result" not in html and "검색결과가 없습니다" not in html:
                    return search_str

        elif market == "auction":
            host = ".".join(["m", "auction", "co", "kr"])
            path = "/".join(["", "n", "search"])
            html = _fetch_text(f"https://{host}{path}?keyword={q}")
            if html and ("item_info" in html or "itemno" in html or "component--item" in html):
                if "component--no_result" not in html and "검색결과가 없습니다" not in html:
                    return search_str

        elif market == "emart":
            host = ".".join(["m", "ssg", "com"])
            path = "/".join(["", "search.ssg"])
            html = _fetch_text(f"https://{host}{path}?target=all&query={q}")
            if html and ("itemId" in html or "cunit_info" in html or "tmpl_itemlist" in html):
                if "csrch_none" not in html and "검색결과가 없습니다" not in html:
                    return search_str

        elif market == "coupang":
            host = ".".join(["www", "coupang", "com"])
            path = "/".join(["", "np", "search"])
            html = _fetch_text(f"https://{host}{path}?q={q}")
            if html and ("search-product" in html or "product-item" in html):
                if "no-result" not in html and "검색결과가 없습니다" not in html:
                    return search_str

    return None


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
    matched_map = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {m: pool.submit(_check_single_market, m, variants) for m in markets}
        for m in markets:
            hit_kw = futures[m].result()
            if hit_kw:
                matched_map[m] = hit_kw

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
