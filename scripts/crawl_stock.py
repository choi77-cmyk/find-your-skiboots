from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.step1_scrape_raw import run_step1
from scripts.step2_ai_match import run_step2


def run_crawler():
    print("=== [1/2단계] 쇼핑몰 후보군 초고속 수집 시작 ===")
    run_step1()
    print("\n=== [2/2단계] AI 정밀 매칭 및 오매칭 하드 가드 검증 시작 ===")
    run_step2()


if __name__ == "__main__":
    run_crawler()
