"""Parse untrusted files in an isolated child process (F-053).

The child runs in isolated mode (-I) with an empty environment and a hard timeout,
receives bytes on stdin and returns JSON on stdout. A crash or hang in a parser
(malformed or hostile file) kills only the child, never the API or worker.
Tasks are plain functions in taxai/sandbox_tasks.py (feature modules may add more).
"""
import json
import subprocess
import sys
from pathlib import Path

PKG_ROOT = str(Path(__file__).resolve().parent.parent)
_BOOT = (
    "import sys; sys.path.insert(0, {root!r}); "
    "from taxai.sandbox_tasks import main; main({task!r})"
)


class SandboxError(Exception):
    pass


def run(task: str, data: bytes, timeout: int = 90, **params) -> dict:
    payload = json.dumps(params).encode() + b"\n" + data
    env = {"PYTHONIOENCODING": "utf-8", "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", "")}
    try:
        p = subprocess.run([sys.executable, "-I", "-c", _BOOT.format(root=PKG_ROOT, task=task)],
                           input=payload, capture_output=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        raise SandboxError(f"{task}: parser timed out after {timeout}s")
    if p.returncode != 0:
        raise SandboxError(f"{task}: parser failed: {p.stderr.decode(errors='replace')[-500:]}")
    return json.loads(p.stdout)
