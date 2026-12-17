import json
import os
from pathlib import Path
import re
from typing import Optional
import urllib.parse
import urllib.request
import urllib.error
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

NAVER_CLIENT_ID = os.getenv("NAVER_CLIENT_ID", "")
NAVER_CLIENT_SECRET = os.getenv("NAVER_CLIENT_SECRET", "")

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


def _build_queries(keyword: str) -> tuple[list[str], list[str]]:
    clean = keyword.replace("스키부츠", "").strip()
    parts = clean.split()
    brand_en = parts[0] if parts else ""
    brand_ko = _to_ko(brand_en)

    core_en = _clean_tokens(clean)
    core_ko = _to_ko(core_en)

    series_en = re.sub(r"\b\d{2,3}\b", "", core_en).strip()
    series_en = re.sub(r"\s+", " ", series_en)
    series_ko = _to_ko(series_en)

    # 상품 제목 검증용 필수 키워드 (브랜드 한글 또는 영문)
    must_tokens = [t.lower() for t in [brand_en, brand_ko] if len(t) >= 2]

    queries = [
        f"{core_ko} 스키부츠",
        f"{core_en} 스키부츠",
        f"{series_ko} 스키부츠",
        f"{series_en} 스키부츠",
    ]
    return list(dict.fromkeys([q.strip() for q in queries if len(q.strip()) >= 4])), must_tokens


def _find_verified_products(keyword: str) -> dict[str, dict]:
    """네이버 쇼핑 API에서 실제 판매 중인 G마켓·옥션·SSG 개별 상품 직결 링크 추출"""
    queries, must_tokens = _build_queries(keyword)
    found: dict[str, dict] = {}

    for q_text in queries:
        naver_host = ".".join(["openapi", "naver", "com"])
        naver_path = "/".join(["", "v1", "search", "shop.json"])
        api_url = (
            f"https://{naver_host}{naver_path}"
            f"?query={urllib.parse.quote(q_text)}&display=50&sort=sim"
        )

        req = urllib.request.Request(
            api_url,
            headers={
                "X-Naver-Client-Id": NAVER_CLIENT_ID,
                "X-Naver-Client-Secret": NAVER_CLIENT_SECRET,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=3.5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception:
            continue

        for item in data.get("items", []):
            raw_title = re.sub(r"<[^>]+>", "", item.get("title", ""))
            title_lower = raw_title.lower()
            # 1) 다른 브랜드 엉뚱한 상품 제외
            if must_tokens and not any(tok in title_lower for tok in must_tokens):
                continue
            # 2) 액세서리(가방/양말/깔창) 제외 (단, 부츠 검색일 때만)
            if "스키부츠" in q_text and any(x in raw_title for x in ["가방", "백팩", "양말", "깔창", "인솔", "히터"]):
                continue

            mall = item.get("mallName", "")
            link = item.get("link", "")
            price = item.get("lprice", "")
            if not link:
                continue

            if "G마켓" in mall and "gmarket" not in found:
                found["gmarket"] = {"url": link, "title": raw_title, "price": price, "query": q_text}
            elif "옥션" in mall and "auction" not in found:
                found["auction"] = {"url": link, "title": raw_title, "price": price, "query": q_text}
            elif ("SSG" in mall or "이마트" in mall) and "emart" not in found:
                found["emart"] = {"url": link, "title": raw_title, "price": price, "query": q_text}

        if len(found) == 3:
            break

    # 쿠팡은 시리즈 핵심 검색어로 모바일 검색 링크 제공
    series_q = queries[2] if len(queries) > 2 else queries[0]
    found["coupang"] = {"url": "", "title": series_q, "price": "", "query": series_q}
    return found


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
def debug_naver_api():
    cid = os.getenv("NAVER_CLIENT_ID", "").strip()
    csec = os.getenv("NAVER_CLIENT_SECRET", "").strip()
    if not cid or not csec:
        return {
            "status": "ENV_MISSING",
            "has_id": bool(cid),
            "has_secret": bool(csec),
            "msg": "Render Environment 탭에 NAVER_CLIENT_ID 또는 NAVER_CLIENT_SECRET이 등록되지 않았습니다."
        }

    naver_host = ".".join(["openapi", "naver", "com"])
    naver_path = "/".join(["", "v1", "search", "shop.json"])
    test_url = f"https://{naver_host}{naver_path}?query={urllib.parse.quote('아토믹 스키부츠')}&display=5"
    req = urllib.request.Request(
        test_url,
        headers={
            "X-Naver-Client-Id": cid,
            "X-Naver-Client-Secret": csec,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return {
                "status": "SUCCESS",
                "total_found": body.get("total", 0),
                "sample_items": [
                    {"mall": i.get("mallName"), "title": i.get("title"), "link": i.get("link")}
                    for i in body.get("items", [])[:3]
                ],
            }
    except urllib.error.HTTPError as e:
        return {"status": "HTTP_ERROR", "code": e.code, "reason": e.read().decode("utf-8", errors="ignore")}
    except Exception as e:
        return {"status": "ERROR", "detail": str(e)}

@app.get("/api/stock")
def check_market_stock(keyword: str):
    items = _find_verified_products(keyword)
    return {
        "keyword": keyword,
        "markets": list(items.keys()),
        "items": items,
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
