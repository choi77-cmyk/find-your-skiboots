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
    "Accept": "text/html,application/json,text/plain,*/*",
    "Accept-Language": "ko-KR,ko;q=0.9",
}

def to_ko_query(brand: str, model: str) -> tuple[str, str, str]:
    brand_ko = EN_TO_KO.get(brand, brand)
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
    return f"{ko} 스키부츠", f"{series} 스키부츠", brand_ko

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

def _is_valid_boot_result(text: str, brand_en: str, brand_ko: str) -> bool:
    no_result_phrases = ("검색결과가 없습니다", "검색 결과가 없습니다", "일치하는 상품이 없습니다")
    if any(p in text for p in no_result_phrases):
        return False
    has_brand = (brand_ko in text) or (brand_en.lower() in text.lower())
    has_boot = ("부츠" in text) or ("boot" in text.lower())
    return has_brand and has_boot

def check_gmarket_api(query: str, brand_en: str, brand_ko: str) -> dict | None:
    q = urllib.parse.quote(query)
    host = ".".join(["m", "gmarket", "co", "kr"])
    path = "/".join(["", "n", "search"])
    url = f"https://{host}{path}?keyword={q}"
    text = fetch_text(url, referer=f"https://{host}/")
    if not text or not _is_valid_boot_result(text, brand_en, brand_ko):
        return None
    m = re.search(r'"goodsCode"\s*:\s*"?(\d{8,12})"?', text) or re.search(
        r"goodscode=(\d{8,12})", text, re.IGNORECASE
    )
    if not m:
        return None
    code = m.group(1)
    item_host = ".".join(["item", "gmarket", "co", "kr"])
    return {
        "url": f"https://{item_host}/Item?goodscode={code}",
        "price": 0,
    }

def check_auction_api(query: str, brand_en: str, brand_ko: str) -> dict | None:
    q = urllib.parse.quote(query)
    host = ".".join(["m", "auction", "co", "kr"])
    path = "/".join(["", "n", "search"])
    url = f"https://{host}{path}?keyword={q}"
    text = fetch_text(url, referer=f"https://{host}/")
    if not text or not _is_valid_boot_result(text, brand_en, brand_ko):
        return None
    m = re.search(r'"itemNo"\s*:\s*"?([A-Z0-9]{8,12})"?', text, re.IGNORECASE) or re.search(
        r"itemno=([A-Z0-9]{8,12})", text, re.IGNORECASE
    )
    if not m:
        return None
    code = m.group(1).upper()
    item_host = ".".join(["itempage3", "auction", "co", "kr"])
    return {
        "url": f"https://{item_host}/DetailView.aspx?itemno={code}",
        "price": 0,
    }

def check_emart_api(query: str, brand_en: str, brand_ko: str) -> dict | None:
    q = urllib.parse.quote(query)
    host = ".".join(["m", "ssg", "com"])
    url = f"https://{host}/search.ssg?target=all&query={q}"
    text = fetch_text(url, referer=f"https://{host}/")
    if not text or not _is_valid_boot_result(text, brand_en, brand_ko):
        return None
    m = re.search(r'"itemId"\s*:\s*"?(\d{10,15})"?', text) or re.search(
        r"itemId=(\d{10,15})", text
    )
    if not m:
        return None
    code = m.group(1)
    emart_host = ".".join(["emart", "ssg", "com"])
    return {
        "url": f"https://{emart_host}/item/itemView.ssg?itemId={code}",
        "price": 0,
    }

def run_crawler():
    if OUT_STOCK_PATH.exists():
        OUT_STOCK_PATH.unlink()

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
        detail_q, series_q, brand_ko = to_ko_query(brand, model)
        cache_key = f"{detail_q}|{series_q}"

        if cache_key not in series_cache:
            markets = {}
            chosen_q = detail_q

            for q_try in list(dict.fromkeys([detail_q, series_q])):
                if "gmarket" not in markets:
                    gm = check_gmarket_api(q_try, brand, brand_ko)
                    if gm:
                        markets["gmarket"] = gm
                if "auction" not in markets:
                    au = check_auction_api(q_try, brand, brand_ko)
                    if au:
                        markets["auction"] = au
                if "emart" not in markets:
                    em = check_emart_api(q_try, brand, brand_ko)
                    if em:
                        markets["emart"] = em

                if markets and chosen_q == detail_q and q_try == series_q:
                    chosen_q = series_q
                if len(markets) == 3:
                    break
                time.sleep(0.2)

            if markets:
                cq = urllib.parse.quote(chosen_q)
                cp_host = ".".join(["m", "coupang", "com"])
                markets["coupang"] = {
                    "url": f"https://{cp_host}/nm/search?q={cq}",
                    "price": 0,
                }

            series_cache[cache_key] = {
                "in_stock": len(markets) > 0,
                "best_keyword": chosen_q if markets else "",
                "min_price": 0,
                "markets": markets,
            }
            print(f"[DONE] {detail_q} -> {list(markets.keys())}")
            time.sleep(0.2)

        stock_db[key] = series_cache[cache_key]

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
    run_crawler()
