import importlib.util
import io
import json
import os
import sys
import tempfile
from contextlib import redirect_stdout
from importlib.machinery import SourceFileLoader
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "claude4ever"

# Reads its argv, finds the task file in the prompt, and acts out the next step the scenario gives that task.
FAKE_CLAUDE = """\
import json, os, re, sys, time
from pathlib import Path

calls = Path(CALLS)
args = sys.argv[1:]
prompt = args[args.index("-p") + 1]
task = Path(re.search(r"Work the task (.+?) until its Status line", prompt)[1])
id = task.stem.split("-")[0]
steps = json.loads(Path(SCENARIO).read_text())[id]
done = [json.loads(line)["task"] for line in calls.read_text().splitlines()] if calls.exists() else []
step = steps[min(done.count(id), len(steps) - 1)]
lock = task.parent / "logs" / "run.pid"
keys = ["CLAUDE_EFFORT", "CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS", "CLAUDE_CODE_RETRY_WATCHDOG", "CLAUDE_CODE_OAUTH_TOKEN"]
call = {
    "task": id,
    "argv": args,
    "cwd": os.getcwd(),
    "env": {key: os.environ.get(key) for key in keys},
    "lock": lock.read_text().strip() if lock.exists() else None,
    "pid": os.getpid(),
}
with calls.open("a") as file:
    file.write(json.dumps(call) + "\\n")
if "status" in step:
    text = re.sub(r"^- Status: .*$", "- Status: " + step["status"], task.read_text(), count=1, flags=re.M)
    task.write_text(text)
if "stop" in step:
    (task.parent / "STOP").write_text(step["stop"])
print(json.dumps({"type": "system", "subtype": "init"}, separators=(",", ":")), flush=True)
if "result" in step:
    print(json.dumps(step["result"], separators=(",", ":")), flush=True)
time.sleep(step.get("sleep", 0))
sys.exit(step.get("exit", 0))
"""

# Records its argv. As `security`, it prints FAKE_KEYCHAIN_TOKEN, or fails as a missing item does.
FAKE_TOOL = """\
import json, os, sys
with open(CALLS, "a") as file:
    file.write(json.dumps(sys.argv[1:]) + "\\n")
if NAME == "security":
    token = os.environ.get("FAKE_KEYCHAIN_TOKEN")
    print(token or "", end="")
    sys.exit(0 if token else 44)
"""


def ok(text="Done."):
    return {"type": "result", "subtype": "success", "is_error": False, "result": text}


def failed(text="API Error: 500"):
    return {"type": "result", "subtype": "success", "is_error": True, "result": text}


def usage_limit(text):
    return {"type": "result", "subtype": "success", "is_error": True, "api_error": "usage_limit_reached", "result": text}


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


def write_script(path: Path, body: str, **constants):
    header = "".join(f"{name} = {value!r}\n" for name, value in constants.items())
    path.write_text(f"#!{sys.executable} -I\n{header}{body}")
    path.chmod(0o755)


class Factory:
    """A queue folder, a workspace, and fake tools first on PATH, for running claude4ever end to end."""

    def __init__(self, test, tasks: dict[str, str], scenario: dict[str, list[dict]], config: dict | None = None):
        self.test = test
        self.root = temp_folder(test)
        self.queue = write_files(self.root / "queue", tasks)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        (self.root / "scenario.json").write_text(json.dumps(scenario))
        write_script(self.bin / "claude", FAKE_CLAUDE, CALLS=str(self.root / "claude.jsonl"), SCENARIO=str(self.root / "scenario.json"))
        for name in ["caffeinate", "osascript", "security"]:
            write_script(self.bin / name, FAKE_TOOL, CALLS=str(self.root / f"{name}.jsonl"), NAME=name)
        settings = {"workspace": str(self.workspace), "keychain": "", "shortest_session": 0, "error_wait": 5}
        self.write_config(settings | (config or {}))
        self.env = {"PATH": f"{self.bin}:/usr/bin:/bin:/usr/sbin:/sbin"}

    def write_config(self, config: dict):
        lines = [f"{key} = {json.dumps(value)}" for key, value in config.items()]
        (self.queue / "claude4ever.toml").write_text("\n".join(lines) + "\n")

    def run(self, on_sleep=None) -> list[float]:
        """Runs `claude4ever run` in this process and returns the seconds it slept."""
        sleeps = []

        def sleep(seconds):
            sleeps.append(seconds)
            if on_sleep:
                on_sleep(seconds)

        environ = {key: value for key, value in os.environ.items() if key != "CLAUDE_CODE_OAUTH_TOKEN"} | self.env
        self.output = io.StringIO()
        with mock.patch.dict(os.environ, environ, clear=True), mock.patch("time.sleep", sleep), redirect_stdout(self.output):
            self.code = c4e.main(["run", str(self.queue)])
        return sleeps

    def state(self, id: str) -> str:
        return {task.id: task.state for task in c4e.read_queue(self.queue)}[id]

    def status_line(self, id: str) -> str:
        task = next(task for task in c4e.read_queue(self.queue) if task.id == id)
        return c4e.STATUS.search(task.path.read_text())[0]

    def sessions(self) -> list[dict]:
        calls = self.root / "claude.jsonl"
        return [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []

    def tool_calls(self, name: str) -> list[list[str]]:
        calls = self.root / f"{name}.jsonl"
        return [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []

    def run_log(self) -> str:
        return (self.queue / "logs" / "run.log").read_text()

    def questions(self) -> str:
        return (self.queue / "QUESTIONS.md").read_text()
