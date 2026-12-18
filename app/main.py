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


def _build_search_steps(keyword: str) -> list[str]:
    """1단계: 세부 모델명(한글) -> 2단계: 세부 모델명(영문) -> 3단계: 시리즈명(한글)"""
    clean = keyword.replace("스키부츠", "").strip()
    core_en = _clean_tokens(clean)
    core_ko = _to_ko(core_en)

    series_en = re.sub(r"\b\d{2,3}\b", "", core_en).strip()
    series_en = re.sub(r"\s+", " ", series_en)
    series_ko = _to_ko(series_en)

    raw_steps = [
        _clean_search_kw(core_ko),
        _clean_search_kw(core_en),
        _clean_search_kw(series_ko),
    ]
    return list(dict.fromkeys([s for s in raw_steps if len(s) > 5]))


def _search_naver_shop(query: str) -> dict:
    """네이버 쇼핑 검색 오픈 API 호출"""
    cid = os.getenv("NAVER_CLIENT_ID", "").strip()
    csec = os.getenv("NAVER_CLIENT_SECRET", "").strip()
    if not cid or not csec:
        return {"ok": False, "error": "ENV_MISSING", "total": 0, "items": []}

    q = urllib.parse.quote(query)
    host = ".".join(["openapi", "naver", "com"])
    path = "/".join(["", "v1", "search", "shop.json"])
    url = f"https://{host}{path}?query={q}&display=30&sort=sim"

    req = urllib.request.Request(
        url,
        headers={
            "X-Naver-Client-Id": cid,
            "X-Naver-Client-Secret": csec,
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
def debug_naver_shop():
    cid = os.getenv("NAVER_CLIENT_ID", "").strip()
    csec = os.getenv("NAVER_CLIENT_SECRET", "").strip()
    res = _search_naver_shop("아토믹 호크스 스키부츠")
    return {
        "ok": res["ok"],
        "total": res["total"],
        "error": res.get("error"),
        "detail": res.get("detail", ""),
        "id_len": len(cid),
        "secret_len": len(csec),
        "sample_malls": [it.get("mallName") for it in res.get("items", [])[:5]],
    }

@app.get("/api/stock")
def check_market_stock(keyword: str):
    if "스키부츠" not in keyword:
        return {
            "keyword": keyword,
            "in_stock": True,
            "best_keyword": keyword,
            "markets": ["gmarket", "auction", "emart", "coupang"],
        }

    step_queries = _build_search_steps(keyword)
    found_items = []
    chosen_kw = step_queries[0] if step_queries else keyword
    api_worked = False

    for q_text in step_queries:
        res = _search_naver_shop(q_text)
        if res["ok"]:
            api_worked = True
            # 스키부츠 실제 상품만 필터링 (단순 액세서리·가방 제외)
            valid_items = [
                it for it in res["items"]
                if "가방" not in str(it.get("title", ""))
                and "백팩" not in str(it.get("title", ""))
                and "양말" not in str(it.get("title", ""))
            ]
            if res["total"] > 0 and valid_items:
                found_items = valid_items
                chosen_kw = q_text
                break

    if api_worked and not found_items:
        return {
            "keyword": keyword,
            "in_stock": False,
            "best_keyword": "",
            "markets": [],
        }

    if not api_worked:
        return {
            "keyword": keyword,
            "in_stock": True,
            "best_keyword": chosen_kw,
            "markets": ["gmarket", "auction", "emart", "coupang"],
        }

    # 실제 검색된 상품들의 판매처(mallName)를 분석해 입점 쇼핑몰 매칭
    malls_text = " ".join(str(it.get("mallName", "")) for it in found_items).lower()
    valid_markets = []
    if "g마켓" in malls_text or "지마켓" in malls_text:
        valid_markets.append("gmarket")
    if "옥션" in malls_text:
        valid_markets.append("auction")
    if "이마트" in malls_text or "ssg" in malls_text or "신세계" in malls_text:
        valid_markets.append("emart")
    if "쿠팡" in malls_text:
        valid_markets.append("coupang")

    # 네이버 쇼핑에 실제 판매 상품은 있으나 입점 몰이 스마트스토어/네이버페이 위주인 경우
    # 쿠팡 및 오픈마켓 검색으로 연결되도록 기본 4대 몰 활성화
    if not valid_markets:
        valid_markets = ["gmarket", "auction", "emart", "coupang"]

    return {
        "keyword": keyword,
        "in_stock": True,
        "best_keyword": chosen_kw,
        "markets": valid_markets,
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
