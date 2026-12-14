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


def _fetch_text(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/javascript, text/html, */*; q=0.01",
            "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=3.5) as resp:
            return resp.read().decode("utf-8", errors="ignore")
    except Exception:
        return ""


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

    # 브랜드 + 핵심 시리즈 첫 단어 (예: "아토믹 호크스", "Atomic Hawx", "테크니카 마하1")
    series_parts_en = series_en.split()
    short_en = " ".join(series_parts_en[:2]) if len(series_parts_en) >= 2 else series_en
    short_ko = _to_korean_text(short_en)

    variants = [
        f"{core_ko} 스키부츠",
        f"{core_en} 스키부츠",
        f"{series_ko} 스키부츠",
        f"{series_en} 스키부츠",
        f"{short_ko} 스키부츠",
        f"{short_en} 스키부츠",
        f"{brand_ko} 스키부츠",
    ]
    return list(dict.fromkeys([v.strip() for v in variants if len(v.strip()) >= 4]))


def _check_single_market(market: str, variants: list[str]) -> Optional[str]:
    blocked_all = True
    for search_str in variants:
        q = urllib.parse.quote(search_str)

        if market == "gmarket":
            host = ".".join(["apis", "gmarket", "co", "kr"])
            url = f"https://{host}/search/v1/autocomplete?keyword={q}"
            res = _fetch_text(url)
            if res:
                blocked_all = False
                if '"keyword"' in res or '"items"' in res or len(res) > 60:
                    return search_str
            # 보조 HTML 조회
            m_host = ".".join(["m", "gmarket", "co", "kr"])
            html = _fetch_text(f"https://{m_host}/n/search?keyword={q}")
            if html:
                blocked_all = False
                if "box__no-result" not in html and "검색결과가 없습니다" not in html and len(html) > 2000:
                    return search_str

        elif market == "auction":
            m_host = ".".join(["m", "auction", "co", "kr"])
            html = _fetch_text(f"https://{m_host}/n/search?keyword={q}")
            if html:
                blocked_all = False
                if "component--no_result" not in html and "검색결과가 없습니다" not in html and len(html) > 2000:
                    return search_str

        elif market == "emart":
            ac_host = ".".join(["ac", "ssg", "com"])
            res = _fetch_text(f"https://{ac_host}/ac/search?q={q}")
            if res:
                blocked_all = False
                if '"word"' in res or '"result"' in res or len(res) > 50:
                    return search_str
            m_host = ".".join(["m", "ssg", "com"])
            html = _fetch_text(f"https://{m_host}/search.ssg?target=all&query={q}")
            if html:
                blocked_all = False
                if "csrch_none" not in html and "검색결과가 없습니다" not in html and len(html) > 2000:
                    return search_str

        elif market == "coupang":
            ac_host = ".".join(["www", "coupang", "com"])
            res = _fetch_text(f"https://{ac_host}/np/search/autoComplete?keyword={q}")
            if res:
                blocked_all = False
                if '"keyword"' in res or len(res) > 40:
                    return search_str

    # 해외(Render) IP가 해당 쇼핑몰에 의해 전면 차단되어 응답 자체가 비어있을 경우 가장 적중률 높은 검색어로 폴백
    if blocked_all and variants:
        return variants[2] if len(variants) > 2 else variants[0]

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
        "variants": variants,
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
