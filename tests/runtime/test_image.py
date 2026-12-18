import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = ROOT / "src" / "runtime" / "Dockerfile"

_spec = importlib.util.spec_from_file_location("_console_dockerfile", ROOT / "tests" / "console" / "test_dockerfile.py")
_helpers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_helpers)


def test_dockerfile_copies_everything_the_workers_import(tmp_path):
    """Dockerfile COPY 목록과 .dockerignore만으로 /app을 재현해 워커와 핸들러 모듈을 import한다."""
    app = tmp_path / "app"
    for line in DOCKERFILE.read_text(encoding="utf-8").splitlines():
        m = re.match(r"COPY (src/\S+) (/app/\S+)$", line)
        if m:
            _helpers._copy(ROOT / m.group(1), app / m.group(2).removeprefix("/app/"))
    assert not list(app.rglob("__pycache__"))
    assert not (app / "orchestrator" / "function_app.py").exists()
    # 편집 설치(.pth)가 저장소 src를 sys.path에 넣으므로, /app 재현본 말고 다른 소스 경로는 지운다.
    keep = [str(app), str(app / "orchestrator")]
    code = (
        "import sys, pathlib; "
        f"sys.path[:] = [p for p in sys.path if p in {keep!r} or not (pathlib.Path(p) / 'shared').is_dir()]; "
        "sys.modules.update({m: None for m in ('azure.durable_functions', 'azure.functions', 'azure.storage.queue')}); "
        "import runtime.__main__, runtime.worker, journey.adapters, journey.wake, journey.publishing, "
        "journey.agent_steps, journey.consent_graph, journey.monitoring, runtime.cutover"
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(keep)}
    result = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
