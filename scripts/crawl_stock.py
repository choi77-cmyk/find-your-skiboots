from datetime import datetime, timezone
import json
from pathlib import Path
import re
import time
import urllib.parse

from playwright.sync_api import sync_playwright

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

def check_gmarket_pw(page, query: str) -> dict | None:
    q = urllib.parse.quote(query)
    url = f"https://gmarket.co.kr{q}"
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=12000)
        page.wait_for_timeout(1200)
        if "검색결과가 없습니다" in page.content():
            return None
        loc = page.locator('a[href*="item.gmarket.co.kr/Item?goodscode="]').first
        if loc.count() == 0:
            return None
        href = loc.get_attribute("href") or ""
        return {"url": href.split("&")[0], "price": 0}
    except Exception:
        return None

def check_auction_pw(page, query: str) -> dict | None:
    q = urllib.parse.quote(query)
    url = f"https://auction.co.kr{q}"
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=12000)
        page.wait_for_timeout(1200)
        if "검색결과가 없습니다" in page.content():
            return None
        loc = page.locator('a[href*="DetailView.aspx?itemno="]').first
        if loc.count() == 0:
            return None
        href = loc.get_attribute("href") or ""
        return {"url": href.split("&")[0], "price": 0}
    except Exception:
        return None

def check_emart_pw(page, query: str) -> dict | None:
    q = urllib.parse.quote(query)
    url = f"https://ssg.com{q}"
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=12000)
        page.wait_for_timeout(1200)
        if "검색결과가 없습니다" in page.content():
            return None
        loc = page.locator('a[href*="/item/itemView.ssg?itemId="]').first
        if loc.count() == 0:
            return None
        href = loc.get_attribute("href") or ""
        full_url = href if href.startswith("http") else f"https://ssg.com{href}"
        return {"url": full_url.split("&")[0], "price": 0}
    except Exception:
        return None

def main():
    if not BOOTS_DB_PATH.exists():
        print("boots_db.json not found")
        return

    boots = json.loads(BOOTS_DB_PATH.read_text(encoding="utf-8"))
    series_cache: dict[str, dict] = {}
    stock_db: dict[str, dict] = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled"],
        )
        context = browser.new_context(
            locale="ko-KR",
            timezone_id="Asia/Seoul",
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/126.0.0.0 Safari/537.36"
            ),
        )
        context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
        )
        page = context.new_page()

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
                    gm = check_gmarket_pw(page, q_try)
                    au = check_auction_pw(page, q_try)
                    em = check_emart_pw(page, q_try)
                    if gm:
                        markets["gmarket"] = gm
                    if au:
                        markets["auction"] = au
                    if em:
                        markets["emart"] = em
                    if markets:
                        chosen_q = q_try
                        break

                if markets:
                    cq = urllib.parse.quote(chosen_q)
                    markets["coupang"] = {
                        "url": f"https://coupang.com{cq}",
                        "price": 0,
                    }

                series_cache[series_q] = {
                    "in_stock": len(markets) > 0,
                    "best_keyword": chosen_q if markets else "",
                    "min_price": 0,
                    "markets": markets,
                }
                time.sleep(0.5)

            stock_db[key] = series_cache[series_q]

        browser.close()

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
