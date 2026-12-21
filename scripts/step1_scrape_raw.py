import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import time
import urllib.parse
import urllib.request

from curl_cffi import requests as cffi_requests
from dotenv import find_dotenv, load_dotenv
from playwright.async_api import async_playwright

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(find_dotenv() or (ROOT_DIR / ".env"))

BOOTS_DB_PATH = ROOT_DIR / "data" / "boots_db.json"
RAW_OUT_PATH = ROOT_DIR / "data" / "raw_candidates.json"

NCP_ID = (
    os.getenv("X_NCP_APIGW_API_KEY_ID")
    or os.getenv("NAVER_CLIENT_ID")
    or ""
).strip()
NCP_SEC = (
    os.getenv("X_NCP_APIGW_API_KEY")
    or os.getenv("NAVER_CLIENT_SECRET")
    or ""
).strip()

NCP_HOST = "naverapihub" + ".apigw.ntruss.com"
NCP_WEB = "/search/v1/webkr"
NCP_LAB = "/shopping/v1/categories"

TARGET_SIZES = [
    "220", "225", "230", "235", "240", "245", "250",
    "255", "260", "265", "270", "275", "280", "285",
    "290",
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
STRICT_EXCLUDE = (
    "스키폴", "폴대", "헬멧", "고글", "스키양말",
    "장갑", "왁스", "스키판", "플레이트", "주니어",
    "아동", "유아", "키즈", "스노우보드", "보드부츠",
    "방한화", "패딩부츠", "등산화", "pole", "helmet",
    "goggle", "junior", "kids", "snowboard",
)

DEAD_PHRASES = (
    "현재 판매 중인 상품이 아닙니다",
    "판매가 종료된 상품",
    "판매종료된 상품",
    "상품을 찾을 수 없습니다",
    "존재하지 않는 상품",
    "삭제된 상품",
    "품절된 상품",
)

BOOT_HINTS = (
    "부츠", "boot", "스키화", "알파인", "플렉스",
    "flex", "hawx", "호크스", "혹스", "redster",
    "레드스터", "mach", "마하", "마흐", "shadow",
    "섀도우", "쉐도우", "speedmachine", "스피드머신",
    "promachine", "프로머신", "raptor", "랩터",
    "formula", "포뮬라", "edge", "엣지", "hi-speed",
    "하이스피드", "vizion", "비전", "panterra",
    "판테라", "veloce", "벨로체", "rc4", "ranger",
    "레인저", "recon", "리콘", "anthem", "앤섬",
    "bfc",
)


def _clean_html(text: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", txt).strip()


def _is_boot_cand(
    title: str, br_en: str, br_ko: str
) -> bool:
    low = title.lower()
    if any(bad in low for bad in STRICT_EXCLUDE):
        return False
    bag = r"(부츠\s*가방|부츠\s*백팩|전용\s*인솔|전용\s*깔창)"
    if re.search(bag, low):
        flx = r"(스키\s*부츠|ski\s*boot|\b(90|100|110|120)\b)"
        if not re.search(flx, low):
            return False
    has_br = (br_en.lower() in low) or (br_ko in low)
    has_hint = any(k in low for k in BOOT_HINTS)
    return has_br or has_hint


def _extract_sizes(text: str) -> list[str]:
    found = set()
    for s in TARGET_SIZES:
        cm = f"{s[:2]}.{s[2]}"
        r1 = rf"(?<!\d){s}(?:\s*mm)?(?!\d)"
        r2 = rf"(?<!\d){re.escape(cm)}(?:\s*cm)?(?!\d)"
        if re.search(r1, text, re.I):
            found.add(s)
        elif re.search(r2, text, re.I):
            found.add(s)
    return sorted(found)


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
async def _fetch_gm_auc_deep(
    br_en: str, br_ko: str, score: float
) -> list[dict]:
    collected = []
    seen = set()
    q = urllib.parse.quote(f"{br_ko} 스키부츠")

    ua_m = (
        "Mozilla/5.0 (Linux; Android 13; SM-S918N) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Mobile Safari/537.36"
    )
    ua_pc = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    )
    js_extract = """() => {
      const out = [];
      const q = 'a[href], [data-montelena-goodscode]';
      document.querySelectorAll(q).forEach(el => {
        const href = el.getAttribute('href') || el.href || '';
        const ac = el.getAttribute(
          'data-montelena-goodscode'
        ) || '';
        const ok = /goodscode=|itemno=|\\/vip|\\/vi\\/product\\//i;
        if (!ac && !ok.test(href)) return;
        const card = el.closest(
          'li, div[class*="item"], div[class*="card"]'
        ) || el.parentElement;
        const text = (card ? card.innerText : el.innerText) || '';
        const img = el.querySelector('img');
        const alt = img ? (img.alt || '') : '';
        out.push({ href, ac, text, alt });
      });
      return out;
    }"""

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
            ],
        )

        async def _run_mkt(
            mkt: str,
            urls: list[str],
            rx: str,
            bld,
            is_mob: bool,
        ):
            vp = (
                {"width": 412, "height": 915}
                if is_mob
                else {"width": 1280, "height": 900}
            )
            ctx = await browser.new_context(
                user_agent=ua_m if is_mob else ua_pc,
                locale="ko-KR",
                viewport=vp,
                is_mobile=is_mob,
            )
            await ctx.add_init_script(
                "Object.defineProperty("
                "navigator,'webdriver',{get:()=>undefined})"
            )
            await ctx.route(
                "**/*",
                lambda r: r.abort()
                if r.request.resource_type
                in ("image", "media", "font")
                else r.continue_(),
            )
            page = await ctx.new_page()
            try:
                for url in urls:
                    await page.goto(
                        url,
                        wait_until="domcontentloaded",
                        timeout=15000,
                    )
                    await page.wait_for_timeout(1600)
                    for st in (0.2, 0.4, 0.6, 0.8, 1.0):
                        await page.evaluate(
                            "window.scrollTo(0,"
                            f"document.body.scrollHeight*{st})"
                        )
                        await page.wait_for_timeout(350)

                    cards = await page.evaluate(js_extract)
                    for c in cards:
                        raw_id = (
                            (c.get("ac") or "")
                            .strip()
                            .upper()
                        )
                        if not raw_id:
                            m = re.search(
                                rx,
                                c.get("href", ""),
                                re.I,
                            )
                            if m:
                                raw_id = m.group(1).upper()
                        if not raw_id:
                            continue

                        code = f"{mkt}:{raw_id}"
                        if code in seen:
                            continue

                        lns = [
                            ln.strip()
                            for ln in c.get(
                                "text", ""
                            ).splitlines()
                            if len(ln.strip()) >= 4
                        ]
                        title = c.get("alt", "").strip()
                        if len(title) < 5:
                            for ln in lns:
                                if re.match(
                                    r"^[\d,]+원?$", ln
                                ):
                                    continue
                                bad = (
                                    "배송",
                                    "쿠폰",
                                    "스마일",
                                    "%",
                                )
                                if any(
                                    x in ln for x in bad
                                ):
                                    continue
                                title = ln
                                break
                        title = _clean_html(title)
                        if len(title) < 4:
                            continue
                        if not _is_boot_cand(
                            title, br_en, br_ko
                        ):
                            continue

                        seen.add(code)
                        full = c.get("text", "")
                        pm = re.search(
                            r"([\d,]{5,9})\s*원", full
                        )
                        pr = (
                            int(
                                pm.group(1).replace(
                                    ",", ""
                                )
                            )
                            if pm
                            else 0
                        )
                        collected.append({
                            "market": mkt,
                            "code": code,
                            "url": bld(raw_id),
                            "title": title[:140],
                            "snippet": _clean_html(full)[
                                :160
                            ],
                            "price": pr,
                            "sizes": _extract_sizes(
                                f"{title} {full}"
                            ),
                            "trend_score": round(score, 1),
                        })
            except Exception:
                pass
            finally:
                await page.close()
                await ctx.close()

        gm_urls = [
            "https://m."
            + "gmarket.co.kr"
            + f"/n/search?keyword={q}&p={pg}"
            for pg in (1, 2)
        ]
        au_urls = [
            "https://browse."
            + "auction.co.kr"
            + f"/search?keyword={q}&p={pg}"
            for pg in (1, 2)
        ]
        try:
            await asyncio.gather(
                _run_mkt(
                    "gmarket",
                    gm_urls,
                    r"(?:goodscode=|/vi/product/)(\d{8,14})",
                    lambda c: "https://item."
                    + "gmarket.co.kr"
                    + f"/Item?goodscode={c}",
                    True,
                ),
                _run_mkt(
                    "auction",
                    au_urls,
                    r"(?:itemno=|/vip/|/vi/product/)([A-Z0-9]{8,14})",
                    lambda c: "https://itempage3."
                    + "auction.co.kr"
                    + f"/DetailView.aspx?itemno={c}",
                    False,
                ),
            )
        finally:
            await browser.close()

    return collected
def _scrape_ssg_lotteon(
    br_en: str, br_ko: str, score: float
) -> list[dict]:
    collected = []
    sess = cffi_requests.Session(impersonate="chrome131")
    kws = [f"{br_ko} 스키부츠", f"{br_en} 스키부츠"]

    for kw in kws:
        q = urllib.parse.quote(kw)
        for pg in (1, 2, 3):
            ssg_u = (
                "https://m."
                + "ssg.com"
                + f"/search.ssg?target=all&query={q}&page={pg}"
            )
            lot_u = (
                "https://m."
                + "lotteon.com"
                + "/search/search/search.ecn"
                + f"?render=search&platform=m&q={q}&page={pg}"
            )
            targets = [
                (
                    "emart",
                    ssg_u,
                    r"itemId=(\d{10,15})",
                    lambda c: "https://www."
                    + "ssg.com"
                    + f"/item/itemView.ssg?itemId={c}",
                ),
                (
                    "lotteon",
                    lot_u,
                    r"/product/([A-Z]{2}\d{8,14})",
                    lambda c: "https://www."
                    + "lotteon.com"
                    + f"/p/product/{c}",
                ),
            ]
            for mkt, url, rx, bld in targets:
                try:
                    resp = sess.get(url, timeout=8)
                    if resp.status_code != 200:
                        continue
                    seen = set()
                    blks = re.findall(
                        r"<a\b[^>]*>.*?</a>",
                        resp.text,
                        re.S | re.I,
                    )
                    for blk in blks:
                        m = re.search(rx, blk, re.I)
                        if not m:
                            continue
                        raw_id = m.group(1).upper()
                        code = f"{mkt}:{raw_id}"
                        if code in seen:
                            continue
                        alt_m = re.search(
                            r'alt=["\']([^"\']{4,150})["\']',
                            blk,
                            re.I,
                        )
                        txt = _clean_html(blk)
                        title = _clean_html(
                            alt_m.group(1)
                            if alt_m
                            else txt
                        )
                        if len(title) < 4:
                            continue
                        if not _is_boot_cand(
                            title, br_en, br_ko
                        ):
                            continue
                        seen.add(code)
                        pm = re.search(
                            r"([\d,]{5,9})\s*원", txt
                        )
                        pr = (
                            int(
                                pm.group(1).replace(
                                    ",", ""
                                )
                            )
                            if pm
                            else 0
                        )
                        collected.append({
                            "market": mkt,
                            "code": code,
                            "url": bld(raw_id),
                            "title": title[:140],
                            "snippet": txt[:160],
                            "price": pr,
                            "sizes": _extract_sizes(title),
                            "trend_score": round(score, 1),
                        })
                except Exception:
                    continue
    return collected
def _call_ncp(
    path: str,
    params: dict | None = None,
    body: dict | None = None,
) -> dict:
    if not NCP_ID or not NCP_SEC:
        return {}
    qs = (
        ("?" + urllib.parse.urlencode(params))
        if params
        else ""
    )
    url = f"https://{NCP_HOST}{path}{qs}"
    raw_b = (
        json.dumps(body, ensure_ascii=False).encode(
            "utf-8"
        )
        if body
        else None
    )
    headers = {
        "X-NCP-APIGW-API-KEY-ID": NCP_ID,
        "X-NCP-APIGW-API-KEY": NCP_SEC,
        "Content-Type": "application/json",
    }
    req = urllib.request.Request(
        url, data=raw_b, headers=headers
    )
    try:
        with urllib.request.urlopen(
            req, timeout=12
        ) as resp:
            return json.loads(
                resp.read().decode("utf-8")
            )
    except Exception:
        return {}


def _fetch_ncp_web(
    query: str,
    br_en: str,
    br_ko: str,
    score: float,
    max_pages: int = 1,
) -> list[dict]:
    results = []
    for pg in range(max_pages):
        start_idx = 1 + pg * 100
        data = _call_ncp(
            NCP_WEB,
            params={
                "query": query,
                "display": 100,
                "start": start_idx,
                "format": "json",
            },
        )
        items = data.get("items", [])
        if not items:
            break
        for it in items:
            title = _clean_html(str(it.get("title", "")))
            desc = _clean_html(
                str(it.get("description", ""))
            )
            if len(title) < 4:
                continue
            if not _is_boot_cand(title, br_en, br_ko):
                continue
            low = f"{title} {desc}".lower()
            if any(p in low for p in DEAD_PHRASES):
                continue
            link = str(it.get("link", "")).strip()
            mkt = _detect_market(link)
            if not mkt:
                continue

            raw_id = ""
            if mkt == "gmarket":
                m = re.search(
                    r"(?:goodscode=|/vi/product/)(\d{8,14})",
                    link,
                    re.I,
                )
                if m:
                    raw_id = m.group(1)
                    link = (
                        "https://item."
                        + "gmarket.co.kr"
                        + f"/Item?goodscode={raw_id}"
                    )
            elif mkt == "auction":
                m = re.search(
                    r"(?:itemno=|/vi/product/)([A-Z0-9]{8,14})",
                    link,
                    re.I,
                )
                if m:
                    raw_id = m.group(1).upper()
                    link = (
                        "https://itempage3."
                        + "auction.co.kr"
                        + f"/DetailView.aspx?itemno={raw_id}"
                    )

            pid = raw_id or (
                hashlib.md5(
                    (link or title).encode("utf-8")
                )
                .hexdigest()[:10]
                .upper()
            )
            comb = f"{title} {desc}"
            pm = re.search(r"([\d,]{5,9})\s*원", comb)
            pr = (
                int(pm.group(1).replace(",", ""))
                if pm
                else 0
            )
            results.append({
                "market": mkt,
                "code": f"{mkt}:{pid}",
                "url": link,
                "title": title[:140],
                "snippet": desc[:160],
                "price": pr,
                "sizes": _extract_sizes(comb),
                "trend_score": round(score, 1),
            })
        time.sleep(0.06)
    return results


def _fetch_trend(br_ko: str) -> float:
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
    res = _call_ncp(NCP_LAB, body=payload)
    try:
        pts = res["results"][0]["data"]
        if pts:
            return float(pts[-1].get("ratio", 50.0))
    except Exception:
        pass
    return 50.0


def _extract_series_and_combos(
    boots: list[dict], br_en: str
) -> tuple[list[str], list[str]]:
    counts: dict[str, int] = {}
    combos: set[str] = set()
    for b in boots:
        if (
            str(b.get("brand", "")).strip().lower()
            != br_en.lower()
        ):
            continue
        mod = str(b.get("model", ""))
        words = [
            w
            for w in re.split(r"[\s\-_/]+", mod)
            if len(w) >= 3 and not w.isdigit()
        ]
        if words:
            w0 = words[0]
            counts[w0] = counts.get(w0, 0) + 1
            flx = re.search(
                r"\b(80|90|95|100|105|110|115|120|130)\b",
                mod,
            )
            if flx:
                combos.add(f"{w0} {flx.group(1)}")
    ranked = sorted(
        counts.items(), key=lambda x: x[1], reverse=True
    )[:5]
    return [s[0] for s in ranked], sorted(combos)[:6]


def run_step1():
    boots = json.loads(
        BOOTS_DB_PATH.read_text(encoding="utf-8")
    )
    brands = []
    for b in boots:
        br = str(b.get("brand", "")).strip()
        if (
            br
            and "salomon" not in br.lower()
            and br not in brands
        ):
            brands.append(br)

    start_ts = time.time()
    all_by_brand: dict[str, list[dict]] = {}

    for idx, br_en in enumerate(brands, 1):
        br_ko = BRAND_KO_MAP.get(br_en, br_en)
        score = _fetch_trend(br_ko)
        series, combos = _extract_series_and_combos(
            boots, br_en
        )

        pool = []
        seen = set()
        cnts = {
            "coupang": 0,
            "emart": 0,
            "lotteon": 0,
            "gmarket": 0,
            "auction": 0,
        }

        def _push(items: list[dict]):
            for it in items:
                if it["code"] not in seen:
                    seen.add(it["code"])
                    pool.append(it)
                    cnts[it["market"]] += 1

        _push(
            asyncio.run(
                _fetch_gm_auc_deep(br_en, br_ko, score)
            )
        )
        _push(_scrape_ssg_lotteon(br_en, br_ko, score))

        deep_queries = [
            f"{br_ko} 스키부츠",
            f"{br_en} 스키부츠",
            f"{br_ko} 스키부츠 쿠팡",
            f"site:lotteon.com {br_ko} 스키부츠",
            f"site:ssg.com {br_ko} 스키부츠",
        ]
        for q in deep_queries:
            _push(
                _fetch_ncp_web(
                    q, br_en, br_ko, score, max_pages=2
                )
            )

        sub_queries = (
            [
                f"site:gmarket.co.kr {br_ko} 스키부츠",
                f"site:auction.co.kr {br_ko} 스키부츠",
            ]
            + [f"{br_ko} {ser} 스키부츠" for ser in series]
            + [f"{br_ko} {cb}" for cb in combos]
        )
        for q in sub_queries:
            _push(
                _fetch_ncp_web(
                    q, br_en, br_ko, score, max_pages=1
                )
            )

        stat = " ".join(
            f"{k}:{v}" for k, v in cnts.items()
        )
        all_by_brand[br_en] = pool
        el = int(time.time() - start_ts)
        print(
            f"[STEP1 {idx}/{len(brands)}] {br_en}({br_ko}) "
            f"-> 총 {len(pool)}개 ({stat}) [{el}초]"
        )

    RAW_OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    out_obj = {
        "scraped_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "brands": all_by_brand,
    }
    RAW_OUT_PATH.write_text(
        json.dumps(out_obj, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"[STEP1 완료] {RAW_OUT_PATH} 저장 완료!")


if __name__ == "__main__":
    run_step1()
