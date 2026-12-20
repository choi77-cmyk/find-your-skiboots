from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import time
import urllib.parse
import urllib.request

from dotenv import find_dotenv, load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(find_dotenv() or (ROOT_DIR / ".env"))

BOOTS_DB_PATH = ROOT_DIR / "data" / "boots_db.json"
RAW_OUT_PATH = ROOT_DIR / "data" / "raw_candidates.json"

NCP_CLIENT_ID = (
    os.getenv("X_NCP_APIGW_API_KEY_ID")
    or os.getenv("NAVER_CLIENT_ID")
    or ""
).strip()
NCP_CLIENT_SECRET = (
    os.getenv("X_NCP_APIGW_API_KEY")
    or os.getenv("NAVER_CLIENT_SECRET")
    or ""
).strip()

TARGET_SIZES = [
    "240", "245", "250", "255", "260", "265", "270", "275", "280"
]

BRAND_KO_MAP = {
    "Atomic": "아토믹",
    "Head": "헤드",
    "Nordica": "노르디카",
    "Lange": "랑게",
    "Tecnica": "테크니카",
    "Rossignol": "로시뇰",
    "Dalbello": "달벨로",
    "Fischer": "피셔",
    "K2": "케이투",
}

EXCLUDE_KEYWORDS = (
    "가방", "백팩", "파우치", "인솔", "깔창", "부츠끈", "스트랩",
    "스키폴", "폴대", "헬멧", "고글", "양말", "장갑", "왁스",
    "플레이트", "바인딩", "스키판", "주니어", "아동", "유아",
    "bag", "backpack", "pole", "helmet", "goggle", "sock",
    "junior", "jr",
)

def _clean_html(text: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", txt).strip()

def _is_valid_boot_title(title: str) -> bool:
    low = title.lower()
    return not any(bad in low for bad in EXCLUDE_KEYWORDS)

def _extract_sizes(text: str) -> list[str]:
    return [
        s for s in TARGET_SIZES
        if re.search(rf"(?<!\d){s}(?!\d)", text)
    ]

def _detect_market(link: str) -> str:
    u = link.lower()
    if "coupang.com" in u:
        return "coupang"
    if "ssg.com" in u:
        return "emart"
    if "lotteon.com" in u:
        return "lotteon"
    if "gmarket.co.kr" in u:
        return "gmarket"
    if "auction.co.kr" in u:
        return "auction"
    return ""

NCP_HOST = "naverapihub" + ".apigw.ntruss.com"
NCP_WEB_PATH = "/search/v1/webkr"
NCP_DATALAB_PATH = "/shopping/v1/categories"

SOLD_OUT_MARKERS = (
    "품절",
    "일시품절",
    "재고없음",
    "재고 없음",
    "판매종료",
    "판매 종료",
    "판매중지",
    "판매 중지",
    "단종",
    "sold out",
    "soldout",
    "out of stock",
    "상품을 찾을 수 없습니다",
    "존재하지 않는 상품",
    "삭제된 상품",
)

def _is_link_alive_and_in_stock(url: str, title: str, desc: str) -> bool:
    # 1차: 검색 제목·요약문에 품절/종료 문구가 있으면 즉시 제외
    snippet_low = f"{title} {desc}".lower()
    if any(m in snippet_low for m in SOLD_OUT_MARKERS):
        return False

    # 2차: 실제 상품 페이지 접속 및 본문 품절/만료 여부 검증
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8",
    }
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            if resp.status >= 400:
                return False
            final_url = resp.geturl().lower()
            # 메인 페이지나 에러 페이지로 강제 리다이렉트된 죽은 링크 제외
            if final_url.rstrip("/") in (
                "https://coupang.com",
                "https://ssg.com",
                "https://lotteon.com",
                "https://gmarket.co.kr",
                "https://auction.co.kr",
            ):
                return False

            raw_bytes = resp.read(250_000)
            html_txt = raw_bytes.decode("utf-8", errors="ignore")
            if not html_txt or "" * 10 in html_txt:
                html_txt = raw_bytes.decode("cp949", errors="ignore")

            body_clean = _clean_html(html_txt).lower()
            if len(body_clean) < 200:
                return False

            # 명확한 상품 미존재/품절 안내 문구 체크
            hard_dead_phrases = (
                "상품을 찾을 수 없습니다",
                "존재하지 않는 상품",
                "판매가 종료된 상품",
                "판매종료된 상품",
                "삭제된 상품입니다",
                "현재 판매중인 상품이 아닙니다",
                "일시품절",
                "품절된 상품",
                "sold out",
            )
            if any(p in body_clean for p in hard_dead_phrases):
                return False
            return True
    except urllib.error.HTTPError as err:
        # 403(봇 차단)인 경우 쿠팡 등은 브라우저에서 정상 열리므로 1차 스니펫 통과 시 허용, 404/410은 확실히 제외
        if err.code == 403:
            return True
        return False
    except Exception:
        return False

def _call_ncp(path: str, params: dict | None = None, body: dict | None = None) -> dict:
    if not NCP_CLIENT_ID or not NCP_CLIENT_SECRET:
        return {}

    qs = ("?" + urllib.parse.urlencode(params)) if params else ""
    url = f"https://{NCP_HOST}{path}{qs}"
    data_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8") if body else None

    headers = {
        "X-NCP-APIGW-API-KEY-ID": NCP_CLIENT_ID,
        "X-NCP-APIGW-API-KEY": NCP_CLIENT_SECRET,
        "Content-Type": "application/json",
    }

    req = urllib.request.Request(url, data=data_bytes, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        err_body = err.read().decode("utf-8", errors="ignore")
        print(f"  [WARN/NCP-HTTP-{err.code}] ({path}) {err_body[:160]}")
        return {}
    except Exception as exc:
        print(f"  [WARN/NCP-API] ({path}) {exc}")
        return {}

def _fetch_ncp_web_items(query: str, trend_score: float) -> list[dict]:
    data = _call_ncp(
        NCP_WEB_PATH,
        params={"query": query, "display": 50, "start": 1, "format": "json"},
    )
    results: list[dict] = []

    for it in data.get("items", []):
        title = _clean_html(str(it.get("title", "")))
        desc = _clean_html(str(it.get("description", "")))
        if len(title) < 5 or not _is_valid_boot_title(title):
            continue

        link = str(it.get("link", "")).strip()
        mkt = _detect_market(link)
        if not mkt:
            continue

        # 링크 접속 불가 및 품절 상품 사전 필터링
        if not _is_link_alive_and_in_stock(link, title, desc):
            continue

        pid = hashlib.md5((link or title).encode("utf-8")).hexdigest()[:10].upper()
        combined = f"{title} {desc}"
        pm = re.search(r"([\d,]{5,9})\s*원", combined)
        price = int(pm.group(1).replace(",", "")) if pm else 0

        results.append({
            "market": mkt,
            "code": f"{mkt}:{pid}",
            "url": link,
            "title": title[:120],
            "price": price,
            "sizes": _extract_sizes(combined),
            "trend_score": round(trend_score, 1),
        })
    return results

def _fetch_brand_trend_score(br_ko: str) -> float:
    end_dt = datetime.now(timezone.utc)
    start_dt = end_dt - timedelta(days=30)
    payload = {
        "startDate": start_dt.strftime("%Y-%m-%d"),
        "endDate": end_dt.strftime("%Y-%m-%d"),
        "timeUnit": "week",
        "category": [
            {"name": "스포츠/레저", "param": ["50000029"]}
        ],
    }
    res = _call_ncp(NCP_DATALAB_PATH, body=payload)
    try:
        pts = res["results"][0]["data"]
        if pts:
            return float(pts[-1].get("ratio", 50.0))
    except Exception:
        pass
    return 50.0

def run_step1():
    if not NCP_CLIENT_ID or not NCP_CLIENT_SECRET:
        print("[ERROR] .env 파일에 NCP API 키가 없습니다.")
        return

    boots = json.loads(BOOTS_DB_PATH.read_text(encoding="utf-8"))
    brands: list[str] = []
    for b in boots:
        br = str(b.get("brand", "")).strip()
        if br and "salomon" not in br.lower() and br not in brands:
            brands.append(br)

    all_by_brand: dict[str, list[dict]] = {}
    start_ts = time.time()

    for idx, br_en in enumerate(brands, 1):
        br_ko = BRAND_KO_MAP.get(br_en, br_en)
        trend_score = _fetch_brand_trend_score(br_ko)

        queries = [
            f"{br_ko} 스키부츠 쿠팡",
            f"{br_ko} 스키부츠 이마트몰 SSG",
            f"{br_ko} 스키부츠 롯데온",
            f"{br_ko} 스키부츠 G마켓",
            f"{br_ko} 스키부츠 옥션",
        ]
        if br_en.lower() != br_ko.lower():
            queries.append(f"{br_en} 스키부츠")

        pool: list[dict] = []
        seen_codes: set[str] = set()
        mkt_counts = {
            "coupang": 0,
            "emart": 0,
            "lotteon": 0,
            "gmarket": 0,
            "auction": 0,
        }

        for q in queries:
            items = _fetch_ncp_web_items(q, trend_score)
            for it in items:
                if it["code"] not in seen_codes:
                    seen_codes.add(it["code"])
                    pool.append(it)
                    mkt_counts[it["market"]] += 1
            time.sleep(0.12)

        stat_str = " ".join(f"{k}:{v}" for k, v in mkt_counts.items())
        all_by_brand[br_en] = pool
        print(
            f"[STEP1 {idx}/{len(brands)}] {br_en}({br_ko}, 트렌드:{trend_score:.1f}) -> "
            f"총 {len(pool)}개 ({stat_str}) [{int(time.time()-start_ts)}초]"
        )

    RAW_OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RAW_OUT_PATH.write_text(
        json.dumps(
            {
                "scraped_at": datetime.now(timezone.utc).isoformat(),
                "brands": all_by_brand,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"[STEP1 완료] {RAW_OUT_PATH} 저장 완료!")

if __name__ == "__main__":
    run_step1()
