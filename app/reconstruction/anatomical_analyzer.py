from typing import Dict, Any, Optional


def estimate_missing_dimensions(
    foot_length_mm: float,
    gender: str = "male",
    forefoot_width_mm: Optional[float] = None,
    instep_height_mm: Optional[float] = None,
    skill_level: str = "beginner",
) -> Dict[str, Any]:
    """누락된 발볼·발등 치수를 성별 및 실력 기준 표준 비율로 추정합니다."""
    is_width_est = False
    is_instep_est = False

    # 265mm 기준 한국인 표준 라스트(남성 102.0mm, 여성 98.0mm) 기반 역산
    base_last_265 = 98.0 if gender == "female" else 102.0
    if skill_level in ("beginner", "quick"):
        base_last_265 += 0.5  # 입문자는 장시간 착화 피로 방지를 위해 여유 볼륨

    size_steps = (foot_length_mm - 265.0) / 5.0
    if forefoot_width_mm is None or forefoot_width_mm <= 0:
        forefoot_width_mm = round(base_last_265 + (size_steps * 1.2), 1)
        is_width_est = True

    instep_ratio = 0.232 if gender == "female" else 0.236
    if instep_height_mm is None or instep_height_mm <= 0:
        instep_height_mm = round(foot_length_mm * instep_ratio, 1)
        is_instep_est = True

    return {
        "foot_length_mm": round(foot_length_mm, 1),
        "forefoot_width_mm": round(forefoot_width_mm, 1),
        "instep_height_mm": round(instep_height_mm, 1),
        "is_width_estimated": is_width_est,
        "is_instep_estimated": is_instep_est,
    }


def analyze_foot_anatomy(
    foot_length_mm: float,
    gender: str,
    forefoot_width_mm: Optional[float],
    instep_height_mm: Optional[float],
    skill_level: str,
) -> Dict[str, Any]:
    """확정된 치수를 265mm 기준 라스트, 몬도포인트, 볼륨 등급으로 변환합니다."""
    dims = estimate_missing_dimensions(
        foot_length_mm, gender, forefoot_width_mm,
        instep_height_mm, skill_level
    )
    length_mm = dims["foot_length_mm"]
    width_mm = dims["forefoot_width_mm"]
    instep_mm = dims["instep_height_mm"]

    base_mondo = round(length_mm / 5.0) * 5
    if skill_level in ("beginner", "novice") and (length_mm - base_mondo) > 1.0:
        rec_mondo = base_mondo + 5
    elif skill_level in ("advanced", "expert") and (base_mondo - length_mm) > 1.5:
        rec_mondo = base_mondo - 5
    else:
        rec_mondo = base_mondo

    # 표준 비례식 통일: 265mm 기준 5mm당 1.2mm 보정
    size_diff_steps = (rec_mondo - 265.0) / 5.0
    raw_eq_last = width_mm - (size_diff_steps * 1.2)
    eq_last_265 = round(max(95.0, min(106.0, raw_eq_last)), 1)

    if eq_last_265 <= 98.5:
        vol_class = "LV (Low Volume / 좁은 발볼)"
    elif eq_last_265 <= 101.5:
        vol_class = "MV (Medium Volume / 보통 발볼)"
    else:
        vol_class = "HV (High Volume / 넓은 발볼)"

    instep_ratio = instep_mm / max(length_mm, 1.0)
    if instep_ratio > 0.244:
        instep_class = "높음 (High)"
    elif instep_ratio < 0.222:
        instep_class = "낮음 (Low)"
    else:
        instep_class = "보통 (Normal)"

    return {
        "gender": gender,
        "measured_length_mm": length_mm,
        "recommended_mondopoint": int(rec_mondo),
        "forefoot_width_mm": width_mm,
        "is_width_estimated": dims["is_width_estimated"],
        "equivalent_last_265": eq_last_265,
        "volume_class": vol_class,
        "instep_height_mm": instep_mm,
        "is_instep_estimated": dims["is_instep_estimated"],
        "instep_class": instep_class,
    }
