from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
from typing import Optional
import urllib.error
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

# 네이버 쇼핑 정식 카테고리 코드: 스포츠/레저 > 스키/보드 > 스키장비 > 부츠
SKI_BOOTS_CAT_ID = "50002872"

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

EN_TO_KO_DICT = {
    "Atomic": "아토믹", "Head": "헤드", "Nordica": "노르디카",
    "Lange": "랑게", "Tecnica": "테크니카", "Rossignol": "로시뇰",
    "Dalbello": "달벨로", "Fischer": "피셔", "K2": "케이투",
    "Hawx Ultra": "호크스 울트라", "Hawx Prime": "호크스 프라임",
    "Hawx Magna": "호크스 마그나", "Hawx": "호크스",
    "Redster": "레드스터", "Mach1": "마하1", "Mach Sport": "마하 스포츠",
    "Mach": "마하", "Shadow": "섀도우", "Promachine": "프로머신",
    "Speedmachine": "스피드머신", "Sportmachine": "스포츠머신",
    "Dobermann": "도베르만", "Formula": "포뮬라", "Edge": "엣지",
    "Raptor": "랩터", "Kaliber": "칼리버", "Hi-Speed": "하이스피드",
    "Vizion": "비전", "Pure Pro": "퓨어 프로", "Pure Comfort": "퓨어 컴포트",
    "Veloce": "벨로체", "Panterra": "판테라", "Cabrio": "카브리오",
    "Recon": "리콘", "Anthem": "앤섬", "Mindbender": "마인드벤더",
    "Revolve": "리볼브", "Method": "메소드", "Ranger": "레인저",
    "Cruise": "크루즈", "Aspire": "어스파이어", "Concept": "컨셉",
}

class RecommendRequest(BaseModel):
    gender: str = Field(...)
    foot_length_mm: float = Field(..., ge=180.0, le=330.0)
    forefoot_width_mm: Optional[float] = Field(None, ge=70.0, le=130.0)
    instep_height_mm: Optional[float] = Field(None, ge=40.0, le=95.0)
    preferred_flex: Optional[int] = Field(None, ge=60, le=140)
    skill_level: str = Field(...)
    weight_kg: float = Field(..., ge=30.0, le=180.0)

def _to_ko(text: str) -> str:
    res = text
    for en, ko in sorted(EN_TO_KO_DICT.items(), key=lambda x: len(x[0]), reverse=True):
        res = res.replace(en, ko)
    return res

def _clean_tokens(text: str) -> str:
    s = re.sub(r"\b(LV|MV|HV|W|TI|CS|SC|GP|WCR|XTD|4B)\b", "", text, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", s).strip()

def _build_insight_candidates(keyword: str) -> list[str]:
    clean = keyword.replace("스키부츠", "").strip()
    parts = clean.split()
    brand_en = parts[0] if parts else ""
    brand_ko = _to_ko(brand_en)

    core_en = _clean_tokens(clean)
    core_ko = _to_ko(core_en)

    series_en = re.sub(r"\b\d{2,3}\b", "", core_en).strip()
    series_en = re.sub(r"\s+", " ", series_en)
    series_ko = _to_ko(series_en)

    # 쇼핑인사이트는 최대 5개 키워드 그룹 동시 비교 가능
    raw_list = [
        core_ko,
        core_en,
        series_ko,
        series_en,
        f"{brand_ko} 스키부츠" if brand_ko else clean,
    ]
    return list(dict.fromkeys([x.strip() for x in raw_list if len(x.strip()) >= 2]))[:5]

def _call_shopping_insight(candidates: list[str]) -> dict:
    cid = os.getenv("NAVER_CLIENT_ID", "").strip()
    csec = os.getenv("NAVER_CLIENT_SECRET", "").strip()
    if not cid or not csec:
        return {"ok": False, "error": "ENV_MISSING", "active_keywords": []}

    end_dt = datetime.now(timezone.utc).date() - timedelta(days=1)
    start_dt = end_dt - timedelta(days=120)

    kw_groups = [
        {"name": f"k{idx}", "param": [term]}
        for idx, term in enumerate(candidates)
    ]
    payload = {
        "startDate": start_dt.strftime("%Y-%m-%d"),
        "endDate": end_dt.strftime("%Y-%m-%d"),
        "timeUnit": "month",
        "category": SKI_BOOTS_CAT_ID,
        "keyword": kw_groups,
    }

    # 네이버 클라우드 플랫폼 NAVER API HUB 공식 쇼핑 인사이트 엔드포인트
    host = ".".join(["naverapihub", "apigw", "ntruss", "com"])
    path = "/".join(["", "shopping", "v1", "category", "keywords"])
    url = f"https://{host}{path}"

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "X-NCP-APIGW-API-KEY-ID": cid,
            "X-NCP-APIGW-API-KEY": csec,
            "Content-Type": "application/json",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=3.5) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return {
            "ok": False,
            "error": f"HTTP_{e.code}",
            "detail": e.read().decode("utf-8", errors="ignore"),
            "active_keywords": [],
        }
    except Exception as e:
        return {"ok": False, "error": str(e), "active_keywords": []}

    active = []
    for res in body.get("results", []):
        ratios = [float(d.get("ratio", 0)) for d in res.get("data", [])]
        if sum(ratios) > 0 and res.get("keywords"):
            active.append(res["keywords"][0])

    return {"ok": True, "active_keywords": active, "raw": body}

@app.get("/")
def serve_index():
    return FileResponse(str(STATIC_DIR / "index.html"))

@app.get("/api/boots")
def get_boots_db():
    if not BOOTS_DB_PATH.exists():
        return []
    with open(BOOTS_DB_PATH, "r", encoding="utf-8") as f:
        return json.load(f)

@app.get("/api/debug-naver")
def debug_naver_insight():
    return _call_shopping_insight(["아토믹 호크스", "아토믹 스키부츠", "노르디카 스키부츠"])

@app.get("/api/stock")
def check_market_stock(keyword: str, size: Optional[str] = None):
    size_str = re.sub(r"[^0-9]", "", size or "")

    if "스키부츠" not in keyword:
        return {
            "keyword": keyword,
            "best_keyword": keyword,
            "markets": ["gmarket", "auction", "emart", "coupang"],
        }

    candidates = _build_insight_candidates(keyword)
    insight = _call_shopping_insight(candidates)
    active_list = insight.get("active_keywords", [])

    if active_list:
        chosen = active_list[0]
    elif len(candidates) > 2:
        chosen = candidates[2]
    else:
        chosen = candidates[0] if candidates else keyword

    cleaned = re.sub(r"\b(LYT|GW|TD|BOA|CR|RS|PRO)\b", "", chosen, flags=re.IGNORECASE)
    base_model = re.sub(r"\s+", " ", cleaned.replace("스키부츠", "")).strip()

    # 추천 사이즈(예: 255)가 전달되면 모델명 뒤에 결합해 해당 사이즈 재고 상품을 우선 조회
    final_kw = f"{base_model} {size_str} 스키부츠" if size_str else f"{base_model} 스키부츠"

    return {
        "keyword": keyword,
        "best_keyword": final_kw,
        "verified_by_insight": bool(active_list),
        "markets": ["gmarket", "auction", "emart", "coupang"],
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

    return {"anatomy_summary": anatomy_summary, "top_recommendations": recommendations}

@app.get("/static/logo.jpg")
async def get_logo():
    return FileResponse(str(STATIC_DIR / "logo.jpg"))
