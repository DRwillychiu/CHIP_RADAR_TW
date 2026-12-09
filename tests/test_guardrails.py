"""結構檢查：秘密檔、Windows 全套測試、代理契約。離線。

同一句叮嚀第二次出現時改成這支檢查，不再只寫在文件裡。
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
result = subprocess.run(
    [sys.executable, str(ROOT / "scripts" / "check_guardrails.py")],
    cwd=str(ROOT),
    env=env,
)
sys.exit(result.returncode)
