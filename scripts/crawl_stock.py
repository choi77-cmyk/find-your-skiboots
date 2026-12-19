# noinspection PyBroadException
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import random
import re
import time
import urllib.parse

from google import genai
from google.genai import types
from playwright.sync_api import sync_playwright
from playwright_stealth import Stealth

ROOT_DIR = Path(__file__).resolve().parent.parent
BOOTS_DB_PATH = ROOT_DIR / "data" / "boots_db.json"
OUT_STOCK_PATH = ROOT_DIR / "data" / "live_stock.json"
PROFILE_DIR = ROOT_DIR / ".bot_stealth_profile"

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
_ai_client = (
    genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None
)
_ai_pool_cache: dict[str, dict] = {}
_resolved_models: list[str] = []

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

SERIES_KO_MAP = {
    "Hawx Ultra": "호크스 울트라",
    "Hawx Prime": "호크스 프라임",
    "Hawx Magna": "호크스 마그나",
    "Redster": "레드스터",
    "Mach1": "마하1",
    "Mach Sport": "마하 스포츠",
    "Shadow": "섀도우",
    "Promachine": "프로머신",
    "Speedmachine": "스피드머신",
    "Sportmachine": "스포츠머신",
    "Dobermann": "도베르만",
    "Formula": "포뮬라",
    "Edge LYT": "엣지",
    "Raptor": "랩터",
    "Hi-Speed": "하이스피드",
    "Veloce": "벨로체",
    "Panterra": "판테라",
    "Recon": "리콘",
    "Anthem": "앤섬",
}

AI_MODEL_PRIORITY = [
    "gemini-3-flash",
    "gemini-3-flash-lite",
    "gemini-flash-latest",
    "gemini-4-hydrogen",
    "gemini-4-neon",
]
def _build_url(host: str, path: str, params: dict) -> str:
    clean_path = path if path.startswith("/") else "/" + path
    query_str = urllib.parse.urlencode(params)
    return f"https://{host}{clean_path}?{query_str}"

def _norm_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())

def load_boots_list() -> list[dict]:
    if not BOOTS_DB_PATH.exists():
        print(f"[ERROR] File not found: {BOOTS_DB_PATH}")
        return []
    raw_data = json.loads(BOOTS_DB_PATH.read_text(encoding="utf-8"))
    if isinstance(raw_data, list):
        return raw_data
    if isinstance(raw_data, dict):
        for k in ("boots", "items", "data", "models"):
            if isinstance(raw_data.get(k), list):
                return raw_data[k]
    return []

def _clean_product_title(raw_title: str) -> str:
    t = raw_title
    t = re.sub(r"\b(?:20)?\d{2}\s*[/~\-]\s*(?:20)?\d{2}\b", " ", t)
    t = re.sub(r"\b202[2-7]\b", " ", t)
    t = re.sub(r"[\d,]{4,9}\s*원", " ", t)
    noise_words = (
        r"당일발송|무료배송|정품보장|백화점|병행수입|해외직구|사은품|"
        r"알파인|성인용|남녀공용|공용|남성용|여성용|신형|이월|특가|"
        r"블랙|화이트|레드|블루|그레이|네이비|오렌지|그린|옐로우|실버|"
        r"black|white|red|blue|grey|gray|navy|orange|green|yellow|"
        r"GW|GripWalk|그립워크|BOA|보아"
    )
    t = re.sub(noise_words, " ", t, flags=re.IGNORECASE)
    t = re.sub(r"[^\w\s가-힣./-]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t if len(t) >= 4 else raw_title[:80]

def _get_available_models() -> list[str]:
    global _resolved_models
    if _resolved_models:
        return _resolved_models
    if _ai_client is None:
        return []

    discovered: list[str] = []
    try:
        for m in _ai_client.models.list():
            name = str(getattr(m, "name", "")).replace("models/", "")
            actions = getattr(m, "supported_actions", None) or []
            if "gemini" in name and (
                not actions or "generateContent" in actions
            ):
                if not any(
                    bad in name
                    for bad in ("embedding", "imagen", "tts", "audio", "aqa")
                ):
                    discovered.append(name)
    except Exception as e:
        print(f"[AI INFO] 모델 목록 조회 실패: {e}")

    # 내 계정에서 조회된 실제 모델 중 flash 계열을 최우선 정렬
    flash_first = [n for n in discovered if "flash" in n]
    others = [n for n in discovered if "flash" not in n]
    _resolved_models = (flash_first + others)[:6]
    print(f"[AI INFO] 내 계정 실제 활성 모델: {_resolved_models}")
    return _resolved_models

def _call_gemini_json(prompt: str) -> dict | list | None:
    if _ai_client is None:
        return None
    models_to_try = _get_available_models()
    for model_name in models_to_try:
        for _ in range(2):
            try:
                resp = _ai_client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        temperature=0.0,
                    ),
                )
                raw_text: str = str(resp.text) if resp.text else ""
                txt: str = re.sub(
                    r"^```(?:json)?|```$", "", raw_text.strip()
                ).strip()
                print(f"  [AI OK] ({model_name}) 응답 수신 성공!")
                return json.loads(txt)
            except Exception as e:
                err_msg = str(e)
                if "429" in err_msg or "RESOURCE_EXHAUSTED" in err_msg:
                    print(f"  [AI WAIT] ({model_name}) 8초 대기...")
                    time.sleep(8)
                    continue
                if "404" in err_msg or "NOT_FOUND" in err_msg:
                    break
                print(f"  [AI ERR] ({model_name}) {err_msg[:100]}")
                break
    return None

def _harvest_brand_models_fast(
    brand_en: str,
    brand_ko: str,
    brand_keys: list[str],
    candidates: list[dict],
) -> dict[str, dict]:
    cleaned_list = [
        _clean_product_title(c["title"]) for c in candidates
    ]
    sig = "|".join(t[:24] for t in cleaned_list[:12])
    cache_key = f"{brand_en}|{sig}"
    if cache_key in _ai_pool_cache:
        return _ai_pool_cache[cache_key]

    if _ai_client is None:
        return {"_fallback": {}}

    items_txt = "\n".join(
        f"[{i}] {cleaned_list[i]}" for i in range(len(candidates))
    )
    models_txt = ", ".join(brand_keys)

    prompt = (
        f"스키샵 MD로서 [상품 목록]에서 {brand_en}({brand_ko}) 스키부츠 "
        "본품을 찾아 [보유 모델 DB]와 연결하세요.\n"
        "- LV=Ultra(울트라), MV=Prime(프라임), HV=Magna(마그나). "
        "등급 생략 시 표준(Prime/MV)에 연결.\n"
        "- 플렉스(70~140) 생략 시 100(여성은 85~90)에 연결.\n"
        "- W/우먼/여성은 W 모델, 가방/인솔/폴/헬멧/양말/주니어(JR) 제외.\n\n"
        f"[보유 모델 DB]\n{models_txt}\n\n"
        f"[상품 목록]\n{items_txt}\n\n"
        'JSON 응답: {"items": [{"db_key": "Atomic Hawx Prime 100", '
        '"idx": 0, "grade": "exact"}]}'
    )
    parsed = _call_gemini_json(prompt)
    result: dict[str, dict] = {}

    if isinstance(parsed, list):
        for row in parsed:
            if isinstance(row, dict):
                k = row.get("db_key") or row.get("model") or row.get("name")
                if k is not None and "idx" in row:
                    result[str(k)] = {"idx": row["idx"], "grade": "exact"}
    elif isinstance(parsed, dict):
        items = parsed.get("items") or parsed.get("matches")
        if isinstance(items, list):
            for row in items:
                if isinstance(row, dict):
                    k = (
                        row.get("db_key")
                        or row.get("model")
                        or row.get("name")
                    )
                    if k is not None and "idx" in row:
                        result[str(k)] = {
                            "idx": row["idx"],
                            "grade": "exact",
                        }
        else:
            for k, v in parsed.items():
                if isinstance(v, dict) and "idx" in v:
                    result[str(k)] = v
                elif isinstance(v, int):
                    result[str(k)] = {"idx": v, "grade": "exact"}

    # AI가 실패했거나 0건을 반환하면 즉시 스마트 규칙 폴백으로 줍기 보완
    if not result:
        return {"_fallback": {}}

    _ai_pool_cache[cache_key] = result
    return result

def _is_blocked_page(html: str) -> bool:
    block_signs = (
        "비정상적인 접근",
        "보안문자",
        "자동입력 방지",
        "Access Denied",
        "로봇이 아닙니다",
        "captcha",
        "잠시 후 다시",
    )
    lower = html.lower()
    return any(s.lower() in lower for s in block_signs)

def _fast_scroll_and_scan(page, duration_sec: float = 1.5):
    steps = 2
    step_delay = int((duration_sec / steps) * 1000)
    try:
        for _ in range(steps):
            page.mouse.move(
                random.randint(300, 900),
                random.randint(200, 600),
                steps=4,
            )
            page.mouse.wheel(0, random.randint(650, 950))
            page.wait_for_timeout(step_delay)
    except Exception:
        pass

def _human_warmup_and_search(
    page,
    market_name: str,
    home_url: str,
    input_selectors: list[str],
    query: str,
) -> str:
    try:
        if home_url not in page.url or market_name == "coupang":
            page.goto(
                home_url, wait_until="domcontentloaded", timeout=12000
            )
            page.wait_for_timeout(random.randint(500, 800))
            page.mouse.wheel(0, random.randint(150, 300))
            page.wait_for_timeout(250)

        if _is_blocked_page(page.content()) and not os.getenv("CI"):
            print(f"[CAPTCHA] {home_url} 보안 확인 대기 (6초)...")
            page.wait_for_timeout(6000)

        search_input = None
        for sel in input_selectors:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible():
                search_input = loc
                break

        if search_input is not None:
            search_input.click()
            page.wait_for_timeout(120)
            search_input.fill("")
            search_input.press_sequentially(
                query, delay=random.randint(25, 45)
            )
            page.wait_for_timeout(150)
            search_input.press("Enter")
            page.wait_for_load_state("domcontentloaded", timeout=12000)
            page.wait_for_timeout(700)
        elif market_name == "coupang":
            search_url = _build_url(
                "https://coupang.com",
                "/np/search",
                {"component": "", "q": query, "channel": "user"},
            )
            page.goto(
                search_url, wait_until="domcontentloaded", timeout=12000
            )
            page.wait_for_timeout(900)
        else:
            return ""

        res_html = page.content()
        if _is_blocked_page(res_html):
            print(f"  [BLOCK/{market_name}] 차단 페이지 감지됨")
            return ""

        _fast_scroll_and_scan(page, duration_sec=1.5)
        return page.content()
    except Exception:
        return ""

def _collect_market_pool(
    page,
    market_name: str,
    home_url: str,
    input_selectors: list[str],
    query: str,
    link_regex: str,
    item_url_builder,
) -> list[dict]:
    html = _human_warmup_and_search(
        page=page,
        market_name=market_name,
        home_url=home_url,
        input_selectors=input_selectors,
        query=query,
    )
    if not html or _is_blocked_page(html):
        return []

    try:
        raw_links = page.eval_on_selector_all(
            "a[href]",
            """els => els.map(e => {
                const imgAlt = (e.querySelector('img')?.alt || '').trim();
                const titleAttr = (e.getAttribute('title') || '').trim();
                const ownTxt = (e.innerText || '').trim();
                const cardTxt = (
                    e.closest('li, div[class*="item"]')
                    ?.innerText || ''
                ).trim();
                let picked = ownTxt;
                if (picked.length < 5 || picked.includes('원')) {
                    if (imgAlt.length >= 5) picked = imgAlt;
                    else if (titleAttr.length >= 5) picked = titleAttr;
                }
                return {
                    href: e.href || '',
                    bestTitle: picked,
                    cardTxt: cardTxt
                };
            })""",
        )
    except Exception:
        return []

    candidates: list[dict] = []
    seen_codes: set[str] = set()
    for item in raw_links:
        href = item.get("href", "")
        m = re.search(link_regex, href, re.IGNORECASE)
        if not m:
            continue
        code = m.group(1).upper()
        if code in seen_codes:
            continue

        title = re.sub(r"\s+", " ", item.get("bestTitle", "")).strip()
        card_txt = re.sub(r"\s+", " ", item.get("cardTxt", "")).strip()
        if len(title) < 5:
            title = card_txt[:100]
        if len(title) < 5:
            continue

        seen_codes.add(code)
        price_m = re.search(r"([\d,]{5,9})\s*원", card_txt or title)
        price_val = (
            int(price_m.group(1).replace(",", "")) if price_m else 0
        )
        sizes_in_title = [
            sz
            for sz in TARGET_SIZES
            if re.search(rf"(?<!\d){sz}(?!\d)", title)
        ]
        candidates.append({
            "code": code,
            "url": item_url_builder(code),
            "title": title[:120],
            "price": price_val,
            "sizes": sizes_in_title,
        })
        if len(candidates) >= 45:
            break

    print(
        f"  [SCAN/{market_name}] '{query}' -> 후보 {len(candidates)}개"
    )
    return candidates

def _fallback_harvest(
    candidates: list[dict],
    brand_en: str,
    brand_ko: str,
    target_models: list[str],
) -> dict[str, dict]:
    exclude_words = (
        "가방", "백팩", "파우치", "인솔", "깔창", "부츠끈",
        "스키폴", "헬멧", "고글", "양말", "bag", "backpack",
    )
    found: dict[str, dict] = {}
    for idx, cand in enumerate(candidates):
        title = _clean_product_title(cand["title"])
        lower = title.lower()
        if any(w in lower for w in exclude_words):
            continue
        if not ((brand_ko in title) or (brand_en.lower() in lower)):
            continue

        for m_name in target_models:
            if m_name in found:
                continue
            nums = re.findall(r"\b(\d{2,3})\b", m_name)
            if nums and not any(
                re.search(rf"(?<!\d){n}(?!\d)", title) for n in nums
            ):
                continue
            core = re.sub(
                r"\b(LV|MV|HV|W|\d{2,3})\b", "", m_name
            ).strip()
            ko_core = SERIES_KO_MAP.get(core, core).lower()
            if core.lower() in lower or ko_core in lower:
                found[m_name] = {"idx": idx, "grade": "exact"}
    return found
def harvest_brand_on_market(
    page,
    market_name: str,
    brand_en: str,
    brand_ko: str,
    brand_keys: list[str],
    norm_to_real_key: dict[str, str],
) -> dict[str, dict]:
    if market_name == "gmarket":
        home = "https://gmarket.co.kr"
        inputs = [
            'input[name="keyword"]',
            'input[title*="검색"]',
            "#form__search-keyword",
        ]
        regex = r"goodscode=(\d{8,12})"
        builder = lambda c: _build_url(
            "item.gmarket.co.kr", "/Item", {"goodscode": c}
        )
    elif market_name == "auction":
        home = "https://auction.co.kr"
        inputs = [
            'input[name="keyword"]',
            'input[title*="검색"]',
            "#txtKeyword",
            "input[type='text']",
        ]
        regex = r"itemno=([A-Z0-9]{8,12})"
        builder = lambda c: _build_url(
            "itempage3.auction.co.kr",
            "/DetailView.aspx",
            {"itemno": c},
        )
    elif market_name == "coupang":
        home = "https://coupang.com"
        inputs = [
            'input[name="q"]',
            'input[placeholder*="쿠팡"]',
            'input[type="search"]',
            "#headerSearchKeyword",
        ]
        regex = r"/vp/products/(\d{6,14})"
        builder = lambda c: _build_url(
            "https://coupang.com", f"/vp/products/{c}", {}
        ).rstrip("?")
    else:
        home = "https://ssg.com"
        inputs = [
            "#ssg-query",
            'input[name="query"]',
            'input[title*="검색"]',
        ]
        regex = r"itemId=(\d{10,15})"
        builder = lambda c: _build_url(
            "https://ssg.com", "/item/itemView.ssg", {"itemId": c}
        )

    query = f"{brand_ko} 스키부츠"
    candidates = _collect_market_pool(
        page=page,
        market_name=market_name,
        home_url=home,
        input_selectors=inputs,
        query=query,
        link_regex=regex,
        item_url_builder=builder,
    )
    if not candidates:
        return {}

    ai_map = _harvest_brand_models_fast(
        brand_en=brand_en,
        brand_ko=brand_ko,
        brand_keys=brand_keys,
        candidates=candidates,
    )
    if "_fallback" in ai_map:
        brand_only = [k.split(" ", 1)[1] for k in brand_keys]
        fb_raw = _fallback_harvest(
            candidates=candidates,
            brand_en=brand_en,
            brand_ko=brand_ko,
            target_models=brand_only,
        )
        ai_map = {f"{brand_en} {m}": v for m, v in fb_raw.items()}

    harvested: dict[str, dict] = {}
    for raw_key, info in ai_map.items():
        if not isinstance(info, dict):
            continue
        nk = _norm_key(raw_key)
        real_key = norm_to_real_key.get(nk)
        if not real_key:
            real_key = norm_to_real_key.get(
                _norm_key(f"{brand_en} {raw_key}")
            )
        if not real_key or real_key in harvested:
            continue

        idx = int(info.get("idx", -1))
        grade = str(info.get("grade", "series"))
        if 0 <= idx < len(candidates):
            chosen = candidates[idx]
            sizes = chosen.get("sizes", [])
            level = (
                f"{grade}_with_size" if sizes else f"{grade}_model"
            )
            harvested[real_key] = {
                "url": chosen["url"],
                "price": chosen.get("price", 0),
                "match_level": level,
                "available_sizes": sizes,
            }
            print(
                f"  [HIT/{market_name}] {chosen['title'][:26]} "
                f"-> {real_key}"
            )

    return harvested

def _save_stock_snapshot(stock_db: dict[str, dict]):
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

def run_crawler():
    boots = load_boots_list()
    if not boots:
        print("[ERROR] boots_db.json empty")
        return

    is_ci = bool(os.getenv("CI"))
    mode_msg = (
        "Gemini AI 초고속 브랜드별(40개 단위) 정품 크롬 스캔 모드"
        if _ai_client
        else "규칙 기반 스캔 모드"
    )
    print(f"[INFO] {mode_msg}로 실행합니다.")

    brand_to_keys: dict[str, list[str]] = {}
    norm_to_real_key: dict[str, str] = {}
    stock_db: dict[str, dict] = {}
    total_targets = 0

    for b in boots:
        if not isinstance(b, dict):
            continue
        brand = str(b.get("brand", "")).strip()
        model = str(b.get("model", "")).strip()
        if not brand or not model:
            continue

        full_key = f"{brand} {model}"
        stock_db[full_key] = {
            "in_stock": False,
            "best_keyword": "",
            "min_price": 0,
            "markets": {},
        }
        if "salomon" in brand.lower():
            continue

        brand_to_keys.setdefault(brand, []).append(full_key)
        norm_to_real_key[_norm_key(full_key)] = full_key
        total_targets += 1

    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    start_ts = time.time()

    launch_kwargs = {
        "user_data_dir": str(PROFILE_DIR),
        "headless": is_ci,
        "locale": "ko-KR",
        "timezone_id": "Asia/Seoul",
        "viewport": {"width": 1366, "height": 900},
        "args": [
            "--disable-blink-features=AutomationControlled",
            "--no-sandbox",
        ],
    }
    if not is_ci:
        launch_kwargs["channel"] = "chrome"

    with Stealth().use_sync(sync_playwright()) as p:
        try:
            context = p.chromium.launch_persistent_context(
                **launch_kwargs
            )
        except Exception:
            launch_kwargs.pop("channel", None)
            context = p.chromium.launch_persistent_context(
                **launch_kwargs
            )

        page = context.pages[0] if context.pages else context.new_page()
        brands_list = list(brand_to_keys.keys())

        for b_idx, brand_en in enumerate(brands_list, start=1):
            if page.is_closed():
                page = context.new_page()

            brand_ko = BRAND_KO_MAP.get(brand_en, brand_en)
            b_keys = brand_to_keys[brand_en]

            for m_name in ("gmarket", "auction", "emart", "coupang"):
                found_map = harvest_brand_on_market(
                    page=page,
                    market_name=m_name,
                    brand_en=brand_en,
                    brand_ko=brand_ko,
                    brand_keys=b_keys,
                    norm_to_real_key=norm_to_real_key,
                )
                for full_key, info in found_map.items():
                    entry = stock_db[full_key]
                    entry["in_stock"] = True
                    prev = entry["markets"].get(m_name)
                    if prev and prev.get("match_level", "").startswith(
                        "exact"
                    ):
                        continue
                    entry["markets"][m_name] = info
                    if not entry["best_keyword"]:
                        entry["best_keyword"] = f"{full_key} 스키부츠"
                    p_val = info.get("price", 0)
                    if p_val > 0 and (
                        entry["min_price"] == 0
                        or p_val < entry["min_price"]
                    ):
                        entry["min_price"] = p_val

            _save_stock_snapshot(stock_db)
            total_hit = sum(
                1 for v in stock_db.values() if v.get("in_stock")
            )
            elapsed = int(time.time() - start_ts)
            print(
                f"[{b_idx}/{len(brands_list)}] {brand_en}({brand_ko}) 완료 "
                f"-> 누적 확보: {total_hit}/{total_targets}개 "
                f"({elapsed}초 경과, live_stock.json 저장됨)"
            )

        context.close()

    in_stock_count = sum(
        1 for v in stock_db.values() if v.get("in_stock")
    )
    print(
        f"[SUCCESS] 전체 {len(stock_db)}개 중 "
        f"{in_stock_count}개 모델 재고 확보 완료!"
    )

if __name__ == "__main__":
    run_crawler()
