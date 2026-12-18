from concurrent.futures import ThreadPoolExecutor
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

MARKET_DOMAINS = {
    "gmarket": "gmarket.co.kr",
    "auction": "auction.co.kr",
    "emart": "ssg.com",
    "coupang": "coupang.com",
}

_STOCK_CACHE: dict[str, tuple[float, dict]] = {}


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
    items = sorted(EN_TO_KO_DICT.items(), key=lambda x: len(x[0]), reverse=True)
    for en, ko in items:
        res = res.replace(en, ko)
    return res


def _clean_tokens(text: str) -> str:
    pat = r"\b(LV|MV|HV|W|TI|CS|SC|GP|WCR|XTD|4B)\b"
    s = re.sub(pat, "", text, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", s).strip()


def _clean_search_kw(raw: str) -> str:
    pat = r"\b(LYT|GW|TD|BOA|CR|RS|PRO)\b"
    c = re.sub(pat, "", raw, flags=re.IGNORECASE)
    b = re.sub(r"\s+", " ", c.replace("스키부츠", "")).strip()
    return f"{b} 스키부츠"


def _build_candidates(keyword: str) -> dict:
    clean = keyword.replace("스키부츠", "").strip()
    parts = clean.split()
    brand_ko = _to_ko(parts[0]) if parts else ""

    core_en = _clean_tokens(clean)
    core_ko = _to_ko(core_en)

    series_en = re.sub(r"\b\d{2,3}\b", "", core_en).strip()
    series_en = re.sub(r"\s+", " ", series_en)
    series_ko = _to_ko(series_en)

    detail_kw = _clean_search_kw(core_ko)
    series_kw = _clean_search_kw(series_ko)
    brand_kw = f"{brand_ko} 스키부츠" if brand_ko else detail_kw

    raw_terms = [core_ko, series_ko, series_en, brand_kw]
    insight_terms = list(dict.fromkeys([
        t for t in raw_terms if len(t.strip()) >= 2
    ]))[:5]

    return {
        "detail_kw": detail_kw,
        "series_kw": series_kw,
        "brand_kw": brand_kw,
        "insight_terms": insight_terms,
    }


def _call_shopping_insight(terms: list[str]) -> dict:
    """1. NAVER API HUB 쇼핑인사이트 API 호출"""
    cid = os.getenv("NAVER_CLIENT_ID", "").strip()
    csec = os.getenv("NAVER_CLIENT_SECRET", "").strip()
    if not cid or not csec:
        return {"ok": False, "error": "ENV_MISSING", "active_keywords": []}

    end_dt = datetime.now(timezone.utc).date() - timedelta(days=1)
    start_dt = end_dt - timedelta(days=365)

    kw_groups = [{"name": f"k{i}", "param": [t]} for i, t in enumerate(terms)]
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
        with urllib.request.urlopen(req, timeout=3.0) as resp:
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

def _call_ncp_webkr(query: str, display: int = 5) -> dict:
    """2. NAVER API HUB 웹문서 검색 API 정식 경로 호출"""
    cid = os.getenv("NAVER_CLIENT_ID", "").strip()
    csec = os.getenv("NAVER_CLIENT_SECRET", "").strip()
    if not cid or not csec:
        return {"ok": False, "error": "ENV_MISSING", "total": 0, "items": []}

    q = urllib.parse.quote(query)
    host = ".".join(["naverapihub", "apigw", "ntruss", "com"])
    path = "/".join(["", "search", "v1", "webkr"])
    url = f"https://{host}{path}?query={q}&display={display}&format=json"

    req = urllib.request.Request(
        url,
        headers={
            "X-NCP-APIGW-API-KEY-ID": cid,
            "X-NCP-APIGW-API-KEY": csec,
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return {
                "ok": True,
                "total": int(data.get("total", 0)),
                "items": data.get("items", []),
            }
    except urllib.error.HTTPError as e:
        return {
            "ok": False,
            "error": f"HTTP_{e.code}",
            "detail": e.read().decode("utf-8", errors="ignore"),
            "total": 0,
            "items": [],
        }
    except Exception as e:
        return {"ok": False, "error": str(e), "total": 0, "items": []}



def _check_market_webkr(market: str, kw: str) -> bool:
    domain = MARKET_DOMAINS[market]
    res = _call_ncp_webkr(f"{kw} site:{domain}", display=5)
    if not res.get("ok"):
        return True
    return res.get("total", 0) > 0 and len(res.get("items", [])) > 0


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
def debug_both_naver_apis():
    """쇼핑인사이트와 웹문서 검색 API 2종 동시 정상 작동 진단"""
    insight_res = _call_shopping_insight(["아토믹 호크스", "아토믹 스키부츠"])
    webkr_res = _call_ncp_webkr("아토믹 호크스 스키부츠 site:gmarket.co.kr", display=3)
    samples = [it.get("title", "")[:40] for it in webkr_res.get("items", [])]
    return {
        "shopping_insight": {
            "ok": insight_res["ok"],
            "active_keywords": insight_res.get("active_keywords", []),
            "error": insight_res.get("error"),
            "detail": insight_res.get("detail", ""),
        },
        "web_search": {
            "ok": webkr_res["ok"],
            "total": webkr_res["total"],
            "error": webkr_res.get("error"),
            "detail": webkr_res.get("detail", ""),
            "sample_titles": samples,
        },
    }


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

    now_ts = datetime.now(timezone.utc).timestamp()
    cached = _STOCK_CACHE.get(keyword)
    if cached and (now_ts - cached[0]) < 10800:
        return cached[1]

    info = _build_candidates(keyword)
    detail_kw = info["detail_kw"]
    series_kw = info["series_kw"]
    brand_kw = info["brand_kw"]

    # 1단계: 쇼핑인사이트로 국내 스키부츠 카테고리 내 거래 이력 확인
    insight = _call_shopping_insight(info["insight_terms"])
    active_list = insight.get("active_keywords", [])
    if insight.get("ok") and not active_list:
        result = {
            "keyword": keyword,
            "in_stock": False,
            "best_keyword": "",
            "markets": [],
        }
        _STOCK_CACHE[keyword] = (now_ts, result)
        return result

    # 2단계: 웹문서 검색으로 4대 쇼핑몰별 실제 상품 페이지 존재 여부 병렬 검증
    valid_markets = []
    chosen_kw = detail_kw

    for q_text in list(dict.fromkeys([detail_kw, series_kw])):
        with ThreadPoolExecutor(max_workers=4) as executor:
            futures = {
                m: executor.submit(_check_market_webkr, m, q_text)
                for m in all_markets
            }
            found = [m for m in all_markets if futures[m].result()]
        if found:
            valid_markets = found
            chosen_kw = q_text
            break

    # 세부 모델/시리즈가 웹문서에서 0건이라도 쇼핑인사이트 거래가 확인된 브랜드면 시리즈명으로 안전 연결
    if not valid_markets and active_list:
        with ThreadPoolExecutor(max_workers=4) as executor:
            futures = {
                m: executor.submit(_check_market_webkr, m, brand_kw)
                for m in all_markets
            }
            found = [m for m in all_markets if futures[m].result()]
        valid_markets = found if found else all_markets
        chosen_kw = series_kw

    result = {
        "keyword": keyword,
        "in_stock": len(valid_markets) > 0,
        "best_keyword": chosen_kw if valid_markets else "",
        "markets": valid_markets,
    }
    _STOCK_CACHE[keyword] = (now_ts, result)
    return result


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
