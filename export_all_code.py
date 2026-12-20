from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
OUTPUT_FILE = ROOT_DIR / "clean_all_code.txt"

# 크롬 프로필 및 불필요한 폴더 완벽 제외
IGNORE_DIRS = {
    ".git",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".idea",
    ".vscode",
    ".bot_stealth_profile",
    ".chrome_crawler_profile",
    ".chrome_real_profile",
    "node_modules",
}

IGNORE_FILES = {
    "all_code.txt",
    "clean_all_code.txt",
    "clean_code.txt",
    "export_all_code.py",
    ".env",
    "raw_candidates.json",
    "ai_match_cache.json",
    "live_stock.json",
}

TARGET_EXTS = {
    ".py",
    ".html",
    ".css",
    ".js",
    ".json",
    ".txt",
    ".md",
    ".yml",
    ".yaml",
    ".toml",
}


def build_clean_file():
    collected_files = []

    for path in sorted(ROOT_DIR.rglob("*")):
        # '.'으로 시작하는 숨김 폴더 제외 (.github만 예외 허용)
        if any(
            part.startswith(".") and part != ".github"
            for part in path.relative_to(ROOT_DIR).parts[:-1]
        ):
            continue
        if any(part in IGNORE_DIRS for part in path.parts):
            continue
        if not path.is_file():
            continue
        if path.name in IGNORE_FILES:
            continue
        if path.suffix.lower() not in TARGET_EXTS:
            continue

        rel_path = path.relative_to(ROOT_DIR).as_posix()
        collected_files.append((rel_path, path))

    lines = []
    lines.append("=" * 80)
    lines.append("CLEAN PROJECT STRUCTURE")
    lines.append("=" * 80)
    for rel_path, _ in collected_files:
        lines.append(f"- {rel_path}")
    lines.append("\n")

    for rel_path, file_path in collected_files:
        lines.append("=" * 80)
        lines.append(f"FILE: {rel_path}")
        lines.append("=" * 80)
        try:
            content = file_path.read_text(encoding="utf-8")
            if file_path.name in {"boots_db.json", "boots.json"} and len(content) > 15000:
                lines.append(
                    content[:8000]
                    + "\n\n... [중략: JSON 데이터 샘플링] ...\n"
                )
            else:
                lines.append(content)
        except Exception as e:
            lines.append(f"[읽기 오류: {e}]")
        lines.append("\n")

    OUTPUT_FILE.write_text("\n".join(lines), encoding="utf-8")
    size_kb = OUTPUT_FILE.stat().st_size / 1024
    print(f"✅ 추출 완료: {OUTPUT_FILE}")
    print(f"📄 총 {len(collected_files)}개 핵심 파일 포함 ({size_kb:.1f} KB)")


if __name__ == "__main__":
    build_clean_file()
