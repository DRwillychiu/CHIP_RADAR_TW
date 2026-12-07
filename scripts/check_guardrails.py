"""Offline structural checks for this repo.

Run: python scripts/check_guardrails.py
Exit: 0 when every check passes, 1 otherwise.

These checks lock rules that used to live only in prose:
Windows must run the real test suite, secret filenames stay out,
requirements comments stay ASCII, and the two agent contracts match.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SECRET_NAMES = {".env", "id_rsa", "id_rsa.pub", "credentials.json"}
GITIGNORE_LINES = (".env", ".env.*", "*.pem", "id_rsa", "id_rsa.pub", "credentials.json")
CONTRACT_PHRASES = (
    "python tests/run_all.py",
    "windows-latest",
    "algo_params.yaml",
    "scripts/trading_gate.py",
    ".env",
    "缺點.md",
    "不要下單",
    "CHIP_RADAR_PASSWORD",
)
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv"}


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    fails: list[str] = []

    def check(ok: bool, label: str) -> None:
        print(("OK   " if ok else "FAIL ") + label)
        if not ok:
            fails.append(label)

    gi = (ROOT / ".gitignore").read_text(encoding="utf-8")
    gi_lines = {line.strip() for line in gi.splitlines()}
    for line in GITIGNORE_LINES:
        check(line in gi_lines, f".gitignore 有獨立一行 {line}")

    found: list[str] = []
    for path in ROOT.rglob("*"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if not path.is_file():
            continue
        name = path.name
        if name == ".env.example":
            continue
        if name in SECRET_NAMES or name.startswith(".env") or path.suffix == ".pem":
            found.append(path.relative_to(ROOT).as_posix())
    check(not found, "工作樹沒有 .env / 私鑰 / credentials.json / *.pem" + (f" {found}" if found else ""))

    req_path = ROOT / "requirements.txt"
    non_ascii = []
    for number, line in enumerate(req_path.read_text(encoding="utf-8").splitlines(), 1):
        if any(ord(ch) > 127 for ch in line):
            non_ascii.append(number)
    check(not non_ascii, f"requirements.txt 每一行都是 ASCII {non_ascii or ''}".rstrip())

    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    claude = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    check(agents == claude, "AGENTS.md 與 CLAUDE.md 逐字相同")
    for phrase in CONTRACT_PHRASES:
        check(phrase in agents, f"代理契約含有「{phrase}」")

    tests_yml = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    check("runs-on: windows-latest" in tests_yml, "tests.yml 有 runs-on: windows-latest")
    check("python tests/run_all.py" in tests_yml, "tests.yml 跑的是 python tests/run_all.py")
    check("data/**" in tests_yml, "tests.yml 仍忽略 data/**，爬蟲產物不會觸發測試")
    check("**/*.md" not in tests_yml, "tests.yml 不會略過所有 markdown")
    check("docs/**" not in tests_yml, "tests.yml 不會略過整個 docs/")
    check("pip install -r requirements.txt" in tests_yml, "tests.yml 依 requirements.txt 安裝")
    check(
        "pip install requests cryptography openpyxl pyyaml" not in tests_yml,
        "tests.yml 不再用不設上界的 pip install",
    )

    wf_dir = ROOT / ".github" / "workflows"
    leaked = []
    for path in sorted(wf_dir.glob("*.yml")):
        if path.name == "tests.yml":
            continue
        text = path.read_text(encoding="utf-8")
        if "windows-latest" in text or "ubuntu-latest" in text:
            leaked.append(path.name)
    check(not leaked, "正式排程 workflow 沒有 windows-latest 或 ubuntu-latest" + (f" {leaked}" if leaked else ""))

    onboarding = (ROOT / "docs" / "ONBOARDING.md").read_text(encoding="utf-8")
    architecture = (ROOT / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    check(
        "python test_v3301_gzip_encrypt.py" not in onboarding,
        "ONBOARDING.md 不再指向不存在的根目錄測試",
    )
    check(
        "python test_v3301_gzip_encrypt.py" not in architecture,
        "ARCHITECTURE.md 不再指向不存在的根目錄測試",
    )
    check("python tests/run_all.py" in onboarding, "ONBOARDING.md 的驗證指令是 python tests/run_all.py")
    check(
        'SetEnvironmentVariable("CHIP_RADAR_PASSWORD"' not in onboarding,
        "ONBOARDING.md 不再把測試密碼寫進 Windows 使用者環境變數",
    )

    verify = (ROOT / "verify.cmd").read_text(encoding="utf-8")
    check("tests\\run_all.py" in verify, "verify.cmd 會跑 tests\\run_all.py")
    check("PYTHONUTF8=1" in verify, "verify.cmd 會設 PYTHONUTF8=1")

    skill = ROOT / "skills" / "version-bump-protocol" / "SKILL.md"
    skill_text = skill.read_text(encoding="utf-8")
    check(not (ROOT / "skills" / "SKILL.md").exists(), "skills/SKILL.md 這份重複稿已刪")
    check("python tests/run_all.py" in skill_text, "版號 skill 指向 python tests/run_all.py")

    print()
    if fails:
        print(f"FAIL {len(fails)}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
