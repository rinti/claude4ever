import importlib.util
import tempfile
from importlib.machinery import SourceFileLoader
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "claude4ever"


def load():
    loader = SourceFileLoader("claude4ever", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


c4e = load()


def task(status="not started", depends=None):
    lines = ["# A task", "", f"- Status: {status}"]
    if depends is not None:
        lines.append(f"- Depends on: {depends}")
    return "\n".join(lines + ["", "Do the thing.", ""])


def temp_folder(test) -> Path:
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    return Path(tmp.name).resolve()


def write_files(folder: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")
    return folder
