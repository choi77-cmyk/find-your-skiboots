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
    except Exception as e:
        return {"ok": False, "error": str(e), "active_keywords": []}

    active = []
    for res in body.get("results", []):
        ratios = [float(d.get("ratio", 0)) for d in res.get("data", [])]
        if sum(ratios) > 0 and res.get("keywords"):
            active.append(res["keywords"][0])

    return {"ok": True, "active_keywords": active}


def _has_real_items(market: str, query: str) -> bool:
    """각 쇼핑몰 검색 결과 페이지에 실제 상품 카드가 1건 이상 존재하는지 긍정 검증"""
    q = urllib.parse.quote(query)
    if market == "gmarket":
        h = ".".join(["www", "gmarket", "co", "kr"])
        p = "/".join(["", "n", "search"])
        url = f"https://{h}{p}?keyword={q}"
        no_signs = ["box__no-result", "검색결과가 없습니다", "일치하는 상품이 없습니다"]
        yes_signs = ["box__item-container", "link__item", "text__item"]
    elif market == "auction":
        h = ".".join(["www", "auction", "co", "kr"])
        p = "/".join(["", "n", "search"])
        url = f"https://{h}{p}?keyword={q}"
        no_signs = ["component--no_result", "검색결과가 없습니다", "일치하는 상품이 없습니다"]
        yes_signs = ["section--itemcard", "text--title", "link--itemcard"]
    elif market == "emart":
        h = ".".join(["emart", "ssg", "com"])
        p = "/".join(["", "search.ssg"])
        url = f"https://{h}{p}?target=all&query={q}"
        no_signs = ["csrch_none", "검색결과가 없습니다", "일치하는 상품이 없습니다"]
        yes_signs = ["cunit_t232", "cunit_info", "tx_ko"]
    else:
        return False

    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/125.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "ko-KR,ko;q=0.9",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
            if any(sign in html for sign in no_signs):
                return False
            return any(sign in html for sign in yes_signs)
    except Exception:
        return False


def _clean_search_kw(raw: str) -> str:
    c = re.sub(r"\b(LYT|GW|TD|BOA|CR|RS|PRO)\b", "", raw, flags=re.IGNORECASE)
    b = re.sub(r"\s+", " ", c.replace("스키부츠", "")).strip()
    return f"{b} 스키부츠"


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
    if "스키부츠" not in keyword:
        return {
            "keyword": keyword,
            "in_stock": True,
            "best_keyword": keyword,
            "markets": ["gmarket", "auction", "emart", "coupang"],
        }

    candidates = _build_insight_candidates(keyword)
    insight = _call_shopping_insight(candidates)
    active_list = insight.get("active_keywords", [])

    # 3단계 검색어 확장: 1) 세부 모델명 -> 2) 시리즈명 -> 3) 브랜드명
    step_keywords = []
    if active_list:
        step_keywords.append(_clean_search_kw(active_list[0]))
    if candidates:
        step_keywords.append(_clean_search_kw(candidates[0]))
    if len(candidates) > 2:
        step_keywords.append(_clean_search_kw(candidates[2]))
    if candidates:
        step_keywords.append(_clean_search_kw(candidates[-1]))

    ordered_queries = list(dict.fromkeys([k for k in step_keywords if len(k) > 5]))

    check_markets = ["gmarket", "auction", "emart"]
    valid_markets = []
    chosen_kw = ordered_queries[0] if ordered_queries else keyword

    for q_text in ordered_queries:
        with ThreadPoolExecutor(max_workers=3) as executor:
            futures = {
                m: executor.submit(_has_real_items, m, q_text)
                for m in check_markets
            }
            found = [m for m in check_markets if futures[m].result()]
        if found:
            valid_markets = found
            chosen_kw = q_text
            break

    # 실제 상품이 1곳 이상 확인되었거나 1년 내 네이버 거래 이력이 있을 때만 쿠팡 버튼 활성화
    if valid_markets or active_list:
        valid_markets.append("coupang")

    if not valid_markets:
        return {
            "keyword": keyword,
            "in_stock": False,
            "best_keyword": "",
            "markets": [],
        }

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
async def get_logo():return FileResponse(str(STATIC_DIR / "logo.jpg"))