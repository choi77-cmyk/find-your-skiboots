from datetime import datetime, timezone
import json
from pathlib import Path
import re
import time
import urllib.parse
import urllib.request

ROOT_DIR = Path(__file__).resolve().parent.parent
BOOTS_DB_PATH = ROOT_DIR / "data" / "boots_db.json"
OUT_STOCK_PATH = ROOT_DIR / "data" / "live_stock.json"

EN_TO_KO = {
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

API_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ko-KR,ko;q=0.9",
}

def to_ko_query(brand: str, model: str) -> tuple[str, str]:
    raw = f"{brand} {model}"
    cleaned = re.sub(
        r"\b(LV|MV|HV|W|TI|CS|SC|GP|WCR|XTD|4B|LYT|GW|TD|BOA|CR|RS|PRO)\b",
        "",
        raw,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    ko = cleaned
    for en, kr in sorted(EN_TO_KO.items(), key=lambda x: len(x[0]), reverse=True):
        ko = ko.replace(en, kr)
    series = re.sub(r"\b\d{2,3}\b", "", ko).strip()
    series = re.sub(r"\s+", " ", series)
    return f"{ko} 스키부츠", f"{series} 스키부츠"

def load_boots_list() -> list[dict]:
    if not BOOTS_DB_PATH.exists():
        return []
    raw_data = json.loads(BOOTS_DB_PATH.read_text(encoding="utf-8"))
    if isinstance(raw_data, list):
        return raw_data
    if isinstance(raw_data, dict):
        for key in ("boots", "items", "data", "models"):
            if isinstance(raw_data.get(key), list):
                return raw_data[key]
    return []

def fetch_text(url: str, referer: str = "") -> str:
    headers = dict(API_HEADERS)
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            return resp.read().decode("utf-8", errors="ignore")
    except Exception:
        return ""

def check_gmarket_api(query: str) -> dict | None:
    q = urllib.parse.quote(query)
    # G마켓 모바일 검색 JSON/HTML 혼합 응답 및 상품코드 추출
    for endpoint in (
        f"https://gmarket.co.kr{q}",
        f"https://gmarket.co.kr{q}",
    ):
        text = fetch_text(endpoint, referer="https://gmarket.co.kr")
        if not text:
            continue
        m = re.search(r'"goodsCode"\s*:\s*"?(\d{8,12})"?', text) or re.search(
            r"goodscode=(\d{8,12})", text, re.IGNORECASE
        )
        if m:
            code = m.group(1)
            return {
                "url": f"https://gmarket.co.kr{code}",
                "price": 0,
            }
    return None

def check_auction_api(query: str) -> dict | None:
    q = urllib.parse.quote(query)
    for endpoint in (
        f"https://auction.co.kr{q}",
        f"https://auction.co.kr{q}",
    ):
        text = fetch_text(endpoint, referer="https://auction.co.kr")
        if not text:
            continue
        m = re.search(r'"itemNo"\s*:\s*"?([A-Z0-9]{8,12})"?', text, re.IGNORECASE) or re.search(
            r"itemno=([A-Z0-9]{8,12})", text, re.IGNORECASE
        )
        if m:
            code = m.group(1).upper()
            return {
                "url": f"https://auction.co.kr{code}",
                "price": 0,
            }
    return None

def check_emart_api(query: str) -> dict | None:
    q = urllib.parse.quote(query)
    # SSG/이마트몰 모바일 검색 엔드포인트
    url = f"https://ssg.com{q}"
    text = fetch_text(url, referer="https://ssg.com")
    if not text:
        return None
    m = re.search(r'"itemId"\s*:\s*"?(\d{10,15})"?', text) or re.search(
        r"itemId=(\d{10,15})", text
    )
    if m:
        code = m.group(1)
        return {
            "url": f"https://ssg.com{code}",
            "price": 0,
        }
    return None

def main():
    boots = load_boots_list()
    if not boots:
        print("[ERROR] boots_db.json empty")
        return

    series_cache: dict[str, dict] = {}
    stock_db: dict[str, dict] = {}

    for b in boots:
        if not isinstance(b, dict):
            continue
        brand = str(b.get("brand", "")).strip()
        model = str(b.get("model", "")).strip()
        if not brand or not model:
            continue

        key = f"{brand} {model}"
        detail_q, series_q = to_ko_query(brand, model)

        if series_q not in series_cache:
            markets = {}
            chosen_q = detail_q

            for q_try in list(dict.fromkeys([detail_q, series_q])):
                gm = check_gmarket_api(q_try)
                au = check_auction_api(q_try)
                em = check_emart_api(q_try)
                if gm:
                    markets["gmarket"] = gm
                if au:
                    markets["auction"] = au
                if em:
                    markets["emart"] = em
                if markets:
                    chosen_q = q_try
                    break
                time.sleep(0.2)

            if markets:
                cq = urllib.parse.quote(chosen_q)
                markets["coupang"] = {
                    "url": f"https://coupang.com{cq}",
                    "price": 0,
                }
            else:
                # 3사 모두 해외 IP 일시 차단 시 시리즈명 기반 안전 검색 링크 폴백
                sq = urllib.parse.quote(series_q)
                markets = {
                    "gmarket": {"url": f"https://gmarket.co.kr{sq}", "price": 0},
                    "auction": {"url": f"https://auction.co.kr{sq}", "price": 0},
                    "emart": {"url": f"https://ssg.com{sq}", "price": 0},
                    "coupang": {"url": f"https://coupang.com{sq}", "price": 0},
                }
                chosen_q = series_q

            series_cache[series_q] = {
                "in_stock": True,
                "best_keyword": chosen_q,
                "min_price": 0,
                "markets": markets,
            }
            print(f"[DONE] {series_q} -> {list(markets.keys())}")
            time.sleep(0.2)

        stock_db[key] = series_cache[series_q]

    OUT_STOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    output = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "total_models": len(stock_db),
        "items": stock_db,
    }
    OUT_STOCK_PATH.write_text(
        json.dumps(output, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"[SUCCESS] Saved {len(stock_db)} models to {OUT_STOCK_PATH}")

if __name__ == "__main__":
    main()
