from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import time

from google import genai
from google.genai import types

ROOT_DIR = Path(__file__).resolve().parent.parent
BOOTS_DB_PATH = ROOT_DIR / "data" / "boots_db.json"
RAW_IN_PATH = ROOT_DIR / "data" / "raw_candidates.json"
CACHE_PATH = ROOT_DIR / "data" / "ai_match_cache.json"
OUT_STOCK_PATH = ROOT_DIR / "data" / "live_stock.json"

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
_ai_client = (
    genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None
)

BRAND_ALIASES = {
    "Atomic": ("atomic", "아토믹"),
    "Head": ("head", "헤드"),
    "Nordica": ("nordica", "노르디카"),
    "Lange": ("lange", "랑게", "랭"),
    "Tecnica": ("tecnica", "테크니카", "테니카"),
    "Rossignol": ("rossignol", "로시뇰", "로시놀"),
    "Dalbello": ("dalbello", "달벨로"),
    "Fischer": ("fischer", "피셔"),
    "K2": ("k2", "케이투"),
}

FLEX_PATTERN = r"\b(70|75|80|85|90|95|100|105|110|115|120|125|130|135|140)\b"


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _clean_title(raw: str) -> str:
    t = re.sub(r"\b(?:20)?\d{2}\s*[/~\-]\s*(?:20)?\d{2}\b", " ", raw)
    t = re.sub(r"\b202[2-7]\b", " ", t)
    t = re.sub(r"[\d,]{4,9}\s*원", " ", t)
    noise = (
        r"당일발송|무료배송|정품보장|백화점|병행수입|해외직구|사은품|"
        r"알파인|성인용|남녀공용|공용|남성용|신형|이월|특가|"
        r"블랙|화이트|레드|블루|그레이|네이비|오렌지|그린|옐로우|실버|"
        r"black|white|red|blue|grey|gray|navy|orange|green|yellow|"
        r"GW|GripWalk|그립워크|BOA|보아"
    )
    t = re.sub(noise, " ", t, flags=re.IGNORECASE)
    t = re.sub(r"[^\w\s가-힣./-]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _verify_strict_match(
    brand_en: str, db_key: str, raw_title: str
) -> bool:
    clean = _clean_title(raw_title)
    low = clean.lower()

    aliases = BRAND_ALIASES.get(brand_en, (brand_en.lower(),))
    if not any(a in low for a in aliases):
        return False

    db_flexes = re.findall(FLEX_PATTERN, db_key)
    title_flexes = re.findall(FLEX_PATTERN, clean)
    if db_flexes and title_flexes:
        if not any(f in title_flexes for f in db_flexes):
            return False

    is_women_db = bool(re.search(r"\bW\b", db_key))
    is_women_item = bool(
        re.search(
            r"(?:\bW\b|우먼|여성|레이디|women|lady)", clean, re.IGNORECASE
        )
    )
    if is_women_db != is_women_item:
        return False

    return True

def _get_active_model() -> str:
    if _ai_client is None:
        return ""

    # 종료된 구형 모델명 제외 목록
    deprecated = {"gemini-2.5-flash", "gemini-2.0-flash-exp"}
    preferred = [
        "gemini-3-flash",
        "gemini-3-flash-preview",
        "gemini-2.5-flash-lite",
        "gemini-2.0-flash",
        "gemini-2.0-flash-lite",
    ]

    candidates: list[str] = []
    try:
        available = [
            str(getattr(m, "name", "")).replace("models/", "")
            for m in _ai_client.models.list()
        ]
        for p in preferred:
            if p in available and p not in deprecated:
                candidates.append(p)
        for name in available:
            if (
                "gemini" in name
                and "flash" in name
                and name not in deprecated
                and name not in candidates
                and not any(
                    b in name
                    for b in ("embedding", "imagen", "tts", "audio", "1.5", "1.0")
                )
            ):
                candidates.append(name)
    except Exception:
        pass

    for fallback in preferred:
        if fallback not in candidates:
            candidates.append(fallback)

    # 실제 호출 가능한 모델인지 1회 검증 후 확정
    for cand in candidates:
        try:
            _ai_client.models.generate_content(model=cand, contents="ok")
            return cand
        except Exception:
            continue

    return "gemini-2.5-flash-lite"

def _fallback_match_one(
    brand_en: str, db_list: list[str], raw_title: str
) -> str:
    clean = _clean_title(raw_title)
    low = clean.lower()
    aliases = BRAND_ALIASES.get(brand_en, (brand_en.lower(),))
    if not any(a in low for a in aliases):
        return ""

    title_flexes = re.findall(FLEX_PATTERN, clean)
    is_women_item = bool(
        re.search(
            r"(?:\bW\b|우먼|여성|레이디|women|lady)", clean, re.IGNORECASE
        )
    )

    series_ko = {
        "hawx ultra": ("호크스 울트라", "호크스울트라", "울트라", "lv"),
        "hawx prime": ("호크스 프라임", "호크스프라임", "프라임", "mv"),
        "hawx magna": ("호크스 마그나", "호크스마그나", "마그나", "hv"),
        "redster": ("레드스터",),
        "mach1": ("마하1", "마하 1"),
        "mach sport": ("마하 스포츠", "마하스포츠"),
        "promachine": ("프로머신",),
        "speedmachine": ("스피드머신",),
        "sportmachine": ("스포츠머신",),
        "dobermann": ("도베르만",),
        "formula": ("포뮬라", "포뮬러"),
        "edge": ("엣지",),
        "raptor": ("랩터",),
        "shadow": ("섀도우", "쉐도우"),
        "rs": ("rs",),
        "rx": ("rx",),
        "lx": ("lx",),
        "xt3": ("xt3",),
        "hi-speed": ("하이스피드",),
        "veloce": ("벨로체",),
        "panterra": ("판테라",),
        "recon": ("리콘",),
        "anthem": ("앤섬",),
    }

    for fk in db_list:
        is_women_db = bool(re.search(r"\bW\b", fk))
        if is_women_db != is_women_item:
            continue

        db_flexes = re.findall(FLEX_PATTERN, fk)
        if not db_flexes or not title_flexes:
            continue
        if not any(f in title_flexes for f in db_flexes):
            continue

        model_part = fk[len(brand_en) :].strip().lower()
        core = re.sub(r"\b(lv|mv|hv|w|\d{2,3})\b", "", model_part).strip()
        core = re.sub(r"\s+", " ", core)

        matched_series = bool(core and (core in low))
        if not matched_series:
            for k_en, ko_list in series_ko.items():
                if k_en in model_part and any(
                    kw in low for kw in ko_list
                ):
                    matched_series = True
                    break

        if matched_series and _verify_strict_match(brand_en, fk, raw_title):
            return fk

    return ""


def _ask_ai_batch(
    model_name: str,
    brand_en: str,
    db_keys: list[str],
    batch: list[dict],
) -> dict[str, str]:
    if _ai_client is None or not batch:
        return {}

    items_txt = "\n".join(
        f"[{i}] {_clean_title(x['title'])}" for i, x in enumerate(batch)
    )
    models_txt = ", ".join(db_keys)

    prompt = (
        f"당신은 {brand_en} 스키부츠 전문 MD입니다.\n"
        "[상품 목록]의 각 항목을 [보유 모델 DB]에서 정확히 일치하는 모델과 연결하세요.\n"
        "[규칙]\n"
        "1. 브랜드와 시리즈명이 일치해야 합니다.\n"
        "2. 플렉스 숫자(70~140)가 있으면 반드시 일치하는 숫자 모델에 연결하세요.\n"
        "3. 플렉스 숫자가 없으면 표준 플렉스(남성 100, 여성 85/90)에 연결하세요.\n"
        "4. LV=Ultra, MV=Prime, HV=Magna. W/여성은 W 모델에만 연결하세요.\n\n"
        f"[보유 모델 DB]\n{models_txt}\n\n"
        f"[상품 목록]\n{items_txt}\n\n"
        'JSON만 출력: {"matches": [{"idx": 0, "db_key": "Atomic Hawx Prime 100"}]}'
    )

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
            txt = re.sub(
                r"^```(?:json)?|```$", "", raw_text.strip()
            ).strip()
            parsed = json.loads(txt)

            rows = []
            if isinstance(parsed, list):
                rows = parsed
            elif isinstance(parsed, dict):
                rows = (
                    parsed.get("matches")
                    or parsed.get("items")
                    or parsed.get("results")
                    or []
                )
                if not rows:
                    for k, v in parsed.items():
                        if str(k).isdigit() and isinstance(v, str):
                            rows.append({"idx": int(k), "db_key": v})

            out: dict[str, str] = {}
            for r in rows:
                if isinstance(r, dict) and "idx" in r:
                    val = (
                        r.get("db_key")
                        or r.get("model")
                        or r.get("name")
                        or ""
                    )
                    idx = int(r["idx"])
                    if 0 <= idx < len(batch) and val:
                        out[batch[idx]["code"]] = str(val)
            return out
        except Exception as e:
            err = str(e)
            if "429" in err or "RESOURCE_EXHAUSTED" in err:
                print("  [AI WAIT] 한도 대기 8초...")
                time.sleep(8)
                continue
            print(f"  [AI ERR] {err[:100]}")
            break
    return {}
def run_step2():
    if not RAW_IN_PATH.exists():
        print("[ERROR] raw_candidates.json이 없습니다. step1을 먼저 실행하세요.")
        return

    boots = json.loads(BOOTS_DB_PATH.read_text(encoding="utf-8"))
    raw_data = json.loads(RAW_IN_PATH.read_text(encoding="utf-8")).get(
        "brands", {}
    )
    old_cache: dict[str, str] = (
        json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        if CACHE_PATH.exists()
        else {}
    )
    cache = {k: v for k, v in old_cache.items() if v != "__NONE__"}

    brand_keys: dict[str, list[str]] = {}
    norm_to_real: dict[str, str] = {}
    stock_db: dict[str, dict] = {}

    for b in boots:
        br = str(b.get("brand", "")).strip()
        md = str(b.get("model", "")).strip()
        if not br or not md:
            continue
        fk = f"{br} {md}"
        stock_db[fk] = {
            "in_stock": False,
            "best_keyword": "",
            "min_price": 0,
            "markets": {},
        }
        if "salomon" not in br.lower():
            brand_keys.setdefault(br, []).append(fk)
            norm_to_real[_norm(fk)] = fk
            norm_to_real[_norm(md)] = fk

    model_name = _get_active_model()
    print(f"[STEP2 시작] 사용 모델: {model_name or '규칙 단독 모드'}")

    for br_en, db_list in brand_keys.items():
        candidates = raw_data.get(br_en, [])
        if not candidates:
            continue

        uncached = [c for c in candidates if c["code"] not in cache]
        for i in range(0, len(uncached), 45):
            batch = uncached[i : i + 45]
            matched = _ask_ai_batch(model_name, br_en, db_list, batch)
            for item in batch:
                code = item["code"]
                raw_k = matched.get(code, "")
                real_k = norm_to_real.get(_norm(raw_k), "")
                if not real_k and raw_k:
                    real_k = norm_to_real.get(
                        _norm(f"{br_en} {raw_k}"), ""
                    )

                if real_k and _verify_strict_match(
                    br_en, real_k, item["title"]
                ):
                    cache[code] = real_k
                else:
                    fb_k = _fallback_match_one(
                        br_en, db_list, item["title"]
                    )
                    cache[code] = fb_k if fb_k else "__NONE__"

        br_hits = 0
        for item in candidates:
            real_k = cache.get(item["code"], "__NONE__")
            if real_k == "__NONE__" or real_k not in stock_db:
                continue
            if not _verify_strict_match(br_en, real_k, item["title"]):
                cache[item["code"]] = "__NONE__"
                continue

            entry = stock_db[real_k]
            if not entry["in_stock"]:
                br_hits += 1
            entry["in_stock"] = True
            mkt = item["market"]
            prev = entry["markets"].get(mkt)
            p_val = item.get("price", 0)
            if not prev or (
                p_val > 0 and (prev["price"] == 0 or p_val < prev["price"])
            ):
                entry["markets"][mkt] = {
                    "url": item["url"],
                    "price": p_val,
                    "match_level": "exact_verified",
                    "available_sizes": item.get("sizes", []),
                }
            if not entry["best_keyword"]:
                entry["best_keyword"] = f"{real_k} 스키부츠"
            if p_val > 0 and (
                entry["min_price"] == 0 or p_val < entry["min_price"]
            ):
                entry["min_price"] = p_val

        print(f"  -> {br_en}: {br_hits}개 모델 검증 통과")

    CACHE_PATH.write_text(
        json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    OUT_STOCK_PATH.write_text(
        json.dumps(
            {
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "total_models": len(stock_db),
                "items": stock_db,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    hits = sum(1 for v in stock_db.values() if v["in_stock"])
    print(f"[STEP2 완료] 정밀 검증 통과 모델: {hits}/{len(stock_db)}개 저장 완료!")


if __name__ == "__main__":
    run_step2()
