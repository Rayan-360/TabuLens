"""Run every check with one command. Prints one line per check; exits with 1 if any fails.

    cd backend
    python scripts/check_all.py
"""

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
PY = [sys.executable, "-X", "utf8"]
modules = sorted(p.stem for p in (BACKEND / "app/core").glob("*.py") if "def _self_check" in p.read_text(encoding="utf-8"))
quick = {m: (PY + ["-m", f"app.core.{m}"], BACKEND) for m in modules}
quick["check_reading"] = (PY + ["scripts/check_reading.py"], BACKEND)
quick["website tests"] = ("npm test", BACKEND.parent / "frontend")
quick["website types"] = ("npx --no-install tsc --noEmit", BACKEND.parent / "frontend")


def run(name: str, command, folder: Path) -> bool:
    r = subprocess.run(command, cwd=folder, shell=isinstance(command, str), capture_output=True, text=True, encoding="utf-8", errors="replace")
    print("ok    " if r.returncode == 0 else "FAILED", name, flush=True)
    if r.returncode:
        print((r.stdout + r.stderr)[-3000:], flush=True)
    return r.returncode == 0


with ThreadPoolExecutor(4) as pool:
    results = list(pool.map(lambda x: run(x[0], *x[1]), quick.items()))
results.append(run("whole API, with the real models", PY + ["scripts/check_api.py"], BACKEND))       # alone: it needs the GPU
print(f"{sum(results)} of {len(results)} checks passed")
sys.exit(not all(results))
