import json
from pathlib import Path
from typing import Dict, Any, List, Optional


ROOT_DIR = Path(__file__).resolve().parents[2]
BOOTS_DB_PATH = ROOT_DIR / "data" / "boots_db.json"


def load_boots_database() -> List[Dict[str, Any]]:
    if not BOOTS_DB_PATH.exists():
        raise FileNotFoundError(f"부츠 데이터 파일이 없습니다: {BOOTS_DB_PATH}")
    with open(BOOTS_DB_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def normalize_user_anatomy(
    anatomy: Dict[str, Any],
    user_tier: str = "beginner",
) -> Dict[str, Any]:
    """초급·중급·고급 3가지 분류 모두 몬도포인트 기준으로 발 치수를 정밀 보정합니다."""
    gender = anatomy.get("gender", "male")
    default_mondo = 240 if gender == "female" else 265

    # 1. 몬도포인트 및 실제 발 길이(mm) 확정 (운동화 사이즈만 있는 경우 -10mm 보정)
    mondo = anatomy.get("recommended_mondopoint") or anatomy.get("mondopoint")
    if not mondo and anatomy.get("shoe_size_mm"):
        mondo = int(anatomy["shoe_size_mm"]) - 10
    mondo = int(mondo or default_mondo)

    foot_len = float(anatomy.get("measured_length_mm") or mondo)

    # 2. 발볼(Last) 265mm 기준 정밀 환산 (몬도포인트 비례 보정)
    raw_width = anatomy.get("measured_width_mm")
    selected_last = anatomy.get("selected_last") or anatomy.get("equivalent_last_265")

    if raw_width:
        # 발 길이가 265mm에서 10mm 변할 때마다 실제 발볼 폭 약 2mm 비례 보정
        eq_last = float(raw_width) - ((foot_len - 265.0) * 0.2)
    elif selected_last:
        eq_last = float(selected_last)
    else:
        # 초급(자동 추천) 기본값: 한국인 표준 와이드 핏
        eq_last = 101.5 if gender == "female" else 102.0

    # 초급 유형은 장시간 착화 피로도를 줄이기 위해 여유 볼륨(+0.5mm) 반영
    if user_tier in ("beginner", "quick") and not selected_last:
        eq_last += 0.5

    eq_last = round(max(95.0, min(106.0, eq_last)), 1)

    # 3. 발등 높이(Instep) 추정 및 분류 (몬도포인트 대비 약 24.5% 비율 기준)
    instep_class = anatomy.get("instep_class") or "보통"
    instep_mm = anatomy.get("instep_height_mm")
    if not instep_mm:
        base_ratio = 0.242 if gender == "female" else 0.248
        offset = 3.5 if "높음" in instep_class else (-3.5 if "낮음" in instep_class else 0.0)
        instep_mm = round((foot_len * base_ratio) + offset, 1)

    return {
        "gender": gender,
        "recommended_mondopoint": mondo,
        "measured_length_mm": foot_len,
        "equivalent_last_265": eq_last,
        "instep_class": instep_class,
        "instep_height_mm": instep_mm,
    }


def calculate_target_flex(
    skill: str,
    gender: str,
    weight_kg: float,
    foot_length_mm: float,
) -> float:
    """고객 분류(실력) + 성별 + 체중 + 몬도포인트(지렛대 효과)를 반영한 목표 플렉스 계산."""
    # 웹 UI의 3단계 분류(beginner/intermediate/advanced)와 5단계 세부 분류 모두 호환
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
    """5가지 피팅 포인트를 계산하여 TOP 5 부츠와 알기 쉬운 상세 사유를 반환합니다."""
    all_boots = load_boots_database()
    norm = normalize_user_anatomy(anatomy, user_tier=skill_level)

    gender = norm["gender"]
    gender_boots = [
        b for b in all_boots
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
            "spec_summary": f"발볼 {boot_last}mm ({boot_vol}) | 강도 Flex {boot_flex}",
            "match_reasons": [r_last, r_flex, r_instep, r_heel, r_energy],
        })

    scored_list.sort(key=lambda x: x["match_rate_percent"], reverse=True)
    return scored_list[:10]

