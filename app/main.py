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


def _fetch_html(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=4.5) as resp:
            return resp.read().decode("utf-8", errors="ignore")
    except Exception:
        return ""


def _extract_markets_from_html(html: str) -> list[str]:
    if not html:
        return []
    no_markers = ["검색결과가 없습니다", "일치하는 상품이 없습니다", "no_result_wrap", "검색 결과가 없습니다"]
    if any(m in html for m in no_markers):
        return []

    found = []
    if any(k in html for k in ["G마켓", "gmarket", "지마켓"]):
        found.append("gmarket")
    if any(k in html for k in ["옥션", "auction"]):
        found.append("auction")
    if any(k in html for k in ["이마트몰", "SSG", "신세계몰", "emart"]):
        found.append("emart")
    if any(k in html for k in ["쿠팡", "coupang"]):
        found.append("coupang")
    return found


def _query_sources(query_text: str) -> list[str]:
    q = urllib.parse.quote(query_text)
    # 1순위: 네이버 쇼핑 모바일 공개 검색 (해외 IP 차단율이 낮고 한국 오픈마켓 입점 현황을 가장 정확히 반영)
    naver_url = f"https://naver.com{q}"
    found = _extract_markets_from_html(_fetch_html(naver_url))
    if found:
        return found

    # 2순위: 다나와 통합검색 백업 조회
    danawa_url = f"https://danawa.com{q}&module=goods&act=dispMain"
    return _extract_markets_from_html(_fetch_html(danawa_url))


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
    # 1차: 원본 한글 키워드 조회 (예: "아토믹 호크스 마그나 90 스키부츠")
    available = _query_sources(keyword)

    # 2차: 영문 브랜드명 변환 조회 (예: "ATOMIC 호크스 마그나 90 스키부츠")
    if not available:
        en_kw = _to_english_keyword(keyword)
        if en_kw != keyword:
            available = _query_sources(en_kw)

    # 3차: 모델 세부 숫자/연식 제외한 핵심 모델명으로 조회 (예: "아토믹 호크스 스키부츠")
    if not available:
        parts = keyword.split()
        if len(parts) >= 2:
            short_kw = f"{parts[0]} {parts[1]} 스키부츠"
            available = _query_sources(short_kw)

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
