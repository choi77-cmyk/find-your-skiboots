import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.reconstruction.anatomical_analyzer import analyze_foot_anatomy


ROOT_DIR = Path(__file__).resolve().parents[2]
BOOTS_DB_PATH = ROOT_DIR / "data" / "boots_db.json"
LIVE_STOCK_PATH = ROOT_DIR / "data" / "live_stock.json"


def load_boots_database() -> List[Dict[str, Any]]:
    if not BOOTS_DB_PATH.exists():
        raise FileNotFoundError(f"부츠 데이터 파일이 없습니다: {BOOTS_DB_PATH}")
    with open(BOOTS_DB_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _load_in_stock_models() -> Dict[str, Dict[str, Any]]:
    """live_stock.json에서 현재 국내 실재고가 확인된 모델 목록을 불러옵니다."""
    if not LIVE_STOCK_PATH.exists():
        return {}
    try:
        data = json.loads(LIVE_STOCK_PATH.read_text(encoding="utf-8"))
        items = data.get("items", {})
        return {
            k: v
            for k, v in items.items()
            if isinstance(v, dict) and v.get("in_stock")
        }
    except Exception:
        return {}


def ensure_anatomy_summary(
    anatomy: Dict[str, Any],
    user_tier: str = "beginner",
) -> Dict[str, Any]:
    """이미 분석된 결과가 있으면 그대로 사용하고, 없으면 표준 분석기를 호출합니다."""
    if (
        "equivalent_last_265" in anatomy
        and "recommended_mondopoint" in anatomy
        and "instep_class" in anatomy
    ):
        return anatomy

    gender = anatomy.get("gender", "male")
    default_mondo = 240.0 if gender == "female" else 265.0
    foot_len = float(
        anatomy.get("measured_length_mm")
        or anatomy.get("foot_length_mm")
        or (int(anatomy["shoe_size_mm"]) - 10 if anatomy.get("shoe_size_mm") else 0)
        or default_mondo
    )
    return analyze_foot_anatomy(
        foot_length_mm=foot_len,
        gender=gender,
        forefoot_width_mm=anatomy.get("forefoot_width_mm"),
        instep_height_mm=anatomy.get("instep_height_mm"),
        skill_level=user_tier,
    )


def calculate_target_flex(
    skill: str,
    gender: str,
    weight_kg: float,
    foot_length_mm: float,
) -> float:
    """실력 + 성별 + 체중 + 몬도포인트(지렛대 효과)를 반영한 목표 플렉스 계산."""
    male_base = {
        "quick": 82.0,
        "beginner": 82.0,
        "novice": 92.0,
        "intermediate": 102.0,
        "advanced": 118.0,
        "custom": 118.0,
        "expert": 130.0,
    }
    female_base = {
        "quick": 68.0,
        "beginner": 68.0,
        "novice": 76.0,
        "intermediate": 86.0,
        "advanced": 98.0,
        "custom": 98.0,
        "expert": 115.0,
    }

    if gender == "female":
        base = female_base.get(skill, 86.0)
        weight_adj = (weight_kg - 56.0) * 0.45
        leverage_adj = (foot_length_mm - 240.0) * 0.15
        return round(max(60.0, min(125.0, base + weight_adj + leverage_adj)), 1)

    base = male_base.get(skill, 102.0)
    weight_adj = (weight_kg - 72.0) * 0.45
    leverage_adj = (foot_length_mm - 265.0) * 0.15
    return round(max(70.0, min(140.0, base + weight_adj + leverage_adj)), 1)


def recommend_boots(
    anatomy: Dict[str, Any],
    skill_level: str,
    weight_kg: float,
    preferred_flex: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """5가지 피팅 포인트 + 국내 실재고 여부를 반영하여 TOP 10 부츠를 반환합니다."""
    all_boots = load_boots_database()
    in_stock_map = _load_in_stock_models()
    norm = ensure_anatomy_summary(anatomy, user_tier=skill_level)

    gender = norm["gender"]
    gender_boots = [
        b
        for b in all_boots
        if b.get("gender") == gender
        and "salomon" not in str(b.get("brand", "")).lower()
    ]

    target_last = norm["equivalent_last_265"]
    foot_len = norm["measured_length_mm"]
    user_instep = norm["instep_class"]
    instep_mm = norm["instep_height_mm"]

    if preferred_flex is not None:
        target_flex = float(preferred_flex)
        flex_label = f"직접 선택하신 희망 강도(Flex {int(target_flex)})"
    else:
        target_flex = calculate_target_flex(skill_level, gender, weight_kg, foot_len)
        flex_label = f"체중({weight_kg}kg)·실력·발 길이에 맞춘 권장 강도(Flex {target_flex})"

    scored_list: List[Dict[str, Any]] = []
    for boot in gender_boots:
        boot_last = float(boot["last_265"])
        boot_flex = int(boot["flex"])
        boot_vol = boot["volume"]
        boot_instep = boot.get("instep", "normal")
        full_name = f"{boot['brand']} {boot['model']}"
        has_live_stock = full_name in in_stock_map

        # 1. 발볼 너비 맞춤도 (35점 만점)
        last_diff = abs(boot_last - target_last)
        s_last = max(0.0, 35.0 - (last_diff * 7.5))
        r_last = {
            "title": f"발볼 너비 맞춤도 ({round(s_last, 1)}/35점)",
            "detail": (
                f"몬도 {norm['recommended_mondopoint']}mm 기준 환산 발볼({target_last}mm)과 "
                f"부츠 내부 폭({boot_last}mm, {boot_vol})의 차이가 {round(last_diff, 1)}mm로 "
                f"발 저림이나 헛돌기를 최소화합니다."
            ),
        }

        # 2. 부츠 강도(플렉스) 밸런스 (25점 만점)
        flex_diff = abs(boot_flex - target_flex)
        s_flex = max(0.0, 25.0 - (flex_diff * 1.1))
        r_flex = {
            "title": f"부츠 단단함(플렉스) 밸런스 ({round(s_flex, 1)}/25점)",
            "detail": (
                f"{flex_label}와 이 부츠 강도(Flex {boot_flex})가 조화를 이루어 "
                f"무릎을 굽혀 턴할 때 힘을 안정적으로 전달합니다."
            ),
        }

        # 3. 발등 눌림 방지 (15점 만점)
        is_exact_instep = (
            ("높음" in user_instep and boot_instep == "high")
            or ("낮음" in user_instep and boot_instep == "low")
            or ("보통" in user_instep and boot_instep == "normal")
        )
        is_opposite_instep = (
            ("높음" in user_instep and boot_instep == "low")
            or ("낮음" in user_instep and boot_instep == "high")
        )

        if is_exact_instep:
            s_instep = 15.0
            instep_desc = (
                f"발등 높이({instep_mm}mm, {user_instep})에 맞춰 설계된 모델이라 "
                f"버클을 채워도 발등 압박이나 저림을 줄여줍니다."
            )
        elif is_opposite_instep:
            s_instep = 5.0
            instep_desc = (
                f"발등({user_instep})과 부츠 발등 공간에 차이가 있어 "
                f"이너부츠 패드나 버클 강도 조절을 권장합니다."
            )
        else:
            s_instep = 11.5
            instep_desc = (
                f"발등({user_instep})을 무리 없이 감싸주는 표준 높이 설계라 "
                f"일상 라이딩에서 답답함 없이 신으실 수 있습니다."
            )
        r_instep = {
            "title": f"발등 압박감 및 여유 공간 ({round(s_instep, 1)}/15점)",
            "detail": instep_desc,
        }

        # 4. 뒤꿈치 고정 및 발목 안정감 (15점 만점)
        if skill_level in ("advanced", "custom", "expert"):
            s_heel = 15.0 if boot_vol == "LV" else (13.0 if boot_vol == "MV" else 10.0)
            heel_desc = (
                f"강한 카빙 턴에서도 뒤꿈치가 들리지 않도록 "
                f"{boot_vol} 쉘이 발목과 뒤꿈치를 단단히 고정합니다."
            )
        elif skill_level == "intermediate":
            s_heel = 14.5 if boot_vol == "MV" else 12.5
            heel_desc = (
                f"중급 슬로프 연속 턴에서 발목 피로를 줄이면서 "
                f"뒤꿈치를 안정적으로 받쳐주는 {boot_vol} 구조입니다."
            )
        else:
            s_heel = 14.5 if boot_vol in ("MV", "HV") else 11.0
            heel_desc = (
                f"입문·초급 단계에서도 발목이 뻐근하지 않도록 "
                f"부드럽게 감싸주는 {boot_vol} 핏 설계입니다."
            )
        r_heel = {
            "title": f"뒤꿈치 고정 및 발목 안정감 ({round(s_heel, 1)}/15점)",
            "detail": heel_desc,
        }

        # 5. 열성형(발 맞춤) 여유도 (10점 만점)
        s_energy = 9.5 if last_diff <= 1.5 and flex_diff <= 10 else 7.8
        r_energy = {
            "title": f"추후 발 맞춤(열성형) 여유도 ({round(s_energy, 1)}/10점)",
            "detail": (
                f"기본 핏이 잘 맞아 그대로 신으셔도 좋으며, 필요시 "
                f"{boot['brand']} 전용 열성형으로 미세 피팅하기 좋은 모델입니다."
            ),
        }

        raw_total = s_last + s_flex + s_instep + s_heel + s_energy
        total_score = round(min(99.5, max(60.0, raw_total)), 1)

        scored_list.append({
            "brand": boot["brand"],
            "model": boot["model"],
            "gender": boot.get("gender", gender),
            "recommended_size_mm": norm["recommended_mondopoint"],
            "calculated_last_mm": target_last,
            "calculated_instep": user_instep,
            "target_flex": target_flex,
            "match_rate_percent": total_score,
            "has_live_stock": has_live_stock,
            "spec_summary": f"발볼 {boot_last}mm ({boot_vol}) | 강도 Flex {boot_flex}",
            "match_reasons": [r_last, r_flex, r_instep, r_heel, r_energy],
        })

    # 스펙 적합도 75점 이상 모델 중 국내 실재고가 확인된 부츠를 최우선 노출
    scored_list.sort(
        key=lambda x: (
            x["match_rate_percent"]
            + (12.0 if x["has_live_stock"] and x["match_rate_percent"] >= 75.0 else 0.0)
        ),
        reverse=True,
    )
    return scored_list[:10]
