from app.reconstruction.anatomical_analyzer import analyze_foot_anatomy
from app.matching.recommender import recommend_boots


def test_auto_estimation_pipeline():
    """1. 발 길이만 입력했을 때 발볼·발등 자동 계산 및 추천 테스트"""
    anatomy = analyze_foot_anatomy(
        foot_length_mm=265.0,
        gender="male",
        forefoot_width_mm=None,
        instep_height_mm=None,
        skill_level="intermediate",
    )
    assert anatomy["is_width_estimated"] is True
    assert anatomy["is_instep_estimated"] is True

    results = recommend_boots(anatomy, skill_level="intermediate", weight_kg=72.0)
    assert len(results) == 10
    assert all("salomon" not in r["brand"].lower() for r in results)


def test_manual_input_pipeline():
    """2. 발 길이 + 넓은 발볼 + 높은 발등을 직접 입력했을 때 추천 테스트"""
    anatomy = analyze_foot_anatomy(
        foot_length_mm=265.0,
        gender="male",
        forefoot_width_mm=103.0,
        instep_height_mm=67.0,
        skill_level="intermediate",
    )
    assert anatomy["is_width_estimated"] is False
    assert "HV" in anatomy["volume_class"]

    results = recommend_boots(anatomy, skill_level="intermediate", weight_kg=75.0)
    assert len(results) == 10


if __name__ == "__main__":
    test_auto_estimation_pipeline()
    test_manual_input_pipeline()
    print("✅ 모든 파이프라인 테스트 통과!")
