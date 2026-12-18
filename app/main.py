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
STATIC_DIR = BASE_DIR / "static"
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

def _clean_search_kw(raw: str) -> str:
    c = re.sub(r"\b(LYT|GW|TD|BOA|CR|RS|PRO)\b", "", raw, flags=re.IGNORECASE)
    b = re.sub(r"\s+", " ", c.replace("스키부츠", "")).strip()
    return f"{b} 스키부츠"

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

    raw_list = [
        core_ko,
        core_en,
        series_ko,
        series_en,
        f"{brand_ko} 스키부츠" if brand_ko else clean,
    ]
    return list(dict.fromkeys([x.strip() for x in raw_list if len(x.strip()) >= 2]))[:5]

def _call_shopping_insight(candidates: list[str]) -> dict:
    """기존 Render 환경변수(10자 ID / 40자 Secret)로 NAVER API HUB 호출"""
    cid = os.getenv("NAVER_CLIENT_ID", "").strip()
    csec = os.getenv("NAVER_CLIENT_SECRET", "").strip()
    if not cid or not csec:
        return {"ok": False, "error": "ENV_MISSING", "active_keywords": []}

    end_dt = datetime.now(timezone.utc).date() - timedelta(days=1)
    start_dt = end_dt - timedelta(days=365)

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

    return {"ok": True, "active_keywords": active}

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

@app.get("/api/debug-naver")
def debug_naver_hub():
    cid = os.getenv("NAVER_CLIENT_ID", "").strip()
    csec = os.getenv("NAVER_CLIENT_SECRET", "").strip()
    res = _call_shopping_insight(["아토믹 호크스", "아토믹 스키부츠", "노르디카 스키부츠"])
    return {
        "ok": res["ok"],
        "active_keywords": res.get("active_keywords", []),
        "error": res.get("error"),
        "detail": res.get("detail", ""),
        "id_len": len(cid),
        "secret_len": len(csec),
    }

_BRAND_CACHE: dict[str, tuple[float, bool]] = {}


def _is_brand_active(brand_kw: str) -> bool:
    """브랜드 대표 키워드로 국내 스키부츠 카테고리 거래 여부를 확인하고 6시간 캐싱"""
    now_ts = datetime.now(timezone.utc).timestamp()
    cached = _BRAND_CACHE.get(brand_kw)
    if cached and (now_ts - cached[0]) < 21600:
        return cached[1]

    res = _call_shopping_insight([brand_kw])
    if not res.get("ok"):
        return True

    is_active = len(res.get("active_keywords", [])) > 0
    _BRAND_CACHE[brand_kw] = (now_ts, is_active)
    return is_active


@app.get("/api/stock")
def check_market_stock(keyword: str):
    all_markets = ["gmarket", "auction", "emart", "coupang"]
    if "스키부츠" not in keyword:
        return {
            "keyword": keyword,
            "in_stock": True,
            "best_keyword": keyword,
            "markets": all_markets,
        }

    candidates = _build_insight_candidates(keyword)
    brand_kw = candidates[-1] if candidates else "스키부츠"

    if not _is_brand_active(brand_kw):
        return {
            "keyword": keyword,
            "in_stock": False,
            "best_keyword": "",
            "markets": [],
        }

    # 세부 플렉스 숫자(90, 100 등)가 붙어 쇼핑몰 검색이 0건이 되는 것을 막기 위해
    # 시리즈명(candidates[2])을 최우선 검색어로 사용
    raw_best = (
        candidates[2]
        if len(candidates) > 2
        else (candidates[0] if candidates else keyword)
    )
    best_kw = _clean_search_kw(raw_best)

    return {
        "keyword": keyword,
        "in_stock": True,
        "best_keyword": best_kw,
        "markets": all_markets,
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
            re.search(r"(\bW\b|\bWMN\b|\bWOMENS?\b|여성)", model_name, re.IGNORECASE)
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
