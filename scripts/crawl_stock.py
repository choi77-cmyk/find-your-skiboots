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

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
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

def fetch_html(url: str) -> str:
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            return resp.read().decode("utf-8", errors="ignore")
    except Exception:
        return ""

def scrape_gmarket(query: str) -> dict | None:
    q = urllib.parse.quote(query)
    html = fetch_html(f"https://gmarket.co.kr{q}")
    if not html or "검색결과가 없습니다" in html:
        return None
    m = re.search(
        r'href="(https?://item\.gmarket\.co\.kr/Item\?goodscode=\d+[^"]*)"',
        html,
    )
    if not m:
        return None
    p = re.search(r'"price"\s*:\s*"?(\d{5,7})"?', html)
    price = int(p.group(1)) if p else 0
    return {"url": m.group(1).split("&amp;")[0], "price": price}

def scrape_auction(query: str) -> dict | None:
    q = urllib.parse.quote(query)
    html = fetch_html(f"https://auction.co.kr{q}")
    if not html or "검색결과가 없습니다" in html:
        return None
    m = re.search(
        r'href="(https?://itempage3\.auction\.co\.kr/DetailView\.aspx\?itemno=[A-Z0-9]+[^"]*)"',
        html,
        re.IGNORECASE,
    )
    if not m:
        return None
    p = re.search(r'"price"\s*:\s*"?(\d{5,7})"?', html)
    price = int(p.group(1)) if p else 0
    return {"url": m.group(1).split("&amp;")[0], "price": price}

def scrape_emart(query: str) -> dict | None:
    q = urllib.parse.quote(query)
    html = fetch_html(f"https://ssg.com{q}")
    if not html or "검색결과가 없습니다" in html:
        return None
    m = re.search(
        r'href="(/item/itemView\.ssg\?itemId=\d+[^"]*)"',
        html,
    )
    if not m:
        return None
    p = re.search(r'class="ssg_price"[^>]*>([\d,]+)', html)
    price = int(p.group(1).replace(",", "")) if p else 0
    return {"url": "https://ssg.com" + m.group(1).split("&amp;")[0], "price": price}

def main():
    if not BOOTS_DB_PATH.exists():
        print("boots_db.json not found")
        return

    boots = json.loads(BOOTS_DB_PATH.read_text(encoding="utf-8"))
    series_cache: dict[str, dict] = {}
    stock_db: dict[str, dict] = {}

    for b in boots:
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
                gm = scrape_gmarket(q_try)
                au = scrape_auction(q_try)
                em = scrape_emart(q_try)
                if gm:
                    markets["gmarket"] = gm
                if au:
                    markets["auction"] = au
                if em:
                    markets["emart"] = em
                if markets:
                    chosen_q = q_try
                    break
                time.sleep(0.4)

            if markets:
                # 3대 몰 중 1곳 이상 실재고가 확인된 라인업만 쿠팡 검색 딥링크도 활성화
                cq = urllib.parse.quote(chosen_q)
                markets["coupang"] = {
                    "url": f"https://coupang.com{cq}",
                    "price": 0,
                }

            prices = [v["price"] for v in markets.values() if v.get("price", 0) > 10000]
            series_cache[series_q] = {
                "in_stock": len(markets) > 0,
                "best_keyword": chosen_q if markets else "",
                "min_price": min(prices) if prices else 0,
                "markets": markets,
            }
            time.sleep(0.5)

        stock_db[key] = series_cache[series_q]

    output = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "total_models": len(stock_db),
        "items": stock_db,
    }
    OUT_STOCK_PATH.write_text(
        json.dumps(output, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Saved {len(stock_db)} models to {OUT_STOCK_PATH}")

if __name__ == "__main__":
    main()
