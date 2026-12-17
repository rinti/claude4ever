import http.client
import io
import json
import os
import re
import select
import subprocess
import sys
import threading
import unittest
from contextlib import redirect_stderr

from helpers import SCRIPT, c4e, temp_folder, write_files


def assistant(*content):
    return json.dumps({
        "type": "assistant",
        "message": {"model": "claude-opus-4-5", "id": "msg_01", "type": "message", "role": "assistant", "content": list(content)},
        "parent_tool_use_id": None,
        "session_id": "6f0c1c52",
        "uuid": "de28d6f5",
    })


def tool(name, **input):
    return {"type": "tool_use", "id": "toolu_01", "name": name, "input": input}


def text(value):
    return {"type": "text", "text": value}


QUEUE = {
    "01-first.md": "# 01. First\n\n- Status: done (2026-12-01).\n\nDone long ago.\n",
    "02-second.md": "# 02. Second\n\n- Status: in progress.\n- Depends on: 01.\n\n| Field | Rule |\n|---|---|\n| `a \\| b` | either |\n",
    "02-second.todo.md": "# 02 plan\n\n- [x] 1. Read the task.\n- [ ] 2. Build it.\n",
    "03-third.md": "# 03. Third\n\n- Status: not started.\n- Depends on: 02 (the field).\n",
    "04-fourth.md": "# Fourth\n\n- Status: blocked: 2 sessions ended with the task unbuilt\n- Depends on: 03.\n",
    "README.md": "# Readme\n\nNo Status line, so no task.\n",
    "QUESTIONS.md": (
        "# What needs the human\n\n"
        "- [ ] **only you** 02: run `git push`.\n\n"
        "- [x] **outward** 01: sent.\n\n"
        "## [ ] 03, product call: an item in the older heading form\n\n"
        "  - [ ] a sub-step, which is no item of its own\n"
    ),
    "logs/run.log": (
        "2026-12-16 10:00:00 start 01 session 1\n"
        "2026-12-16 10:20:00 end 01 session 1 after 20 min: exit 0, ok, status built\n"
        "2026-12-16 10:20:00 start 02 session 1\n"
    ),
    "logs/01-1.jsonl": assistant(text("First session.")) + "\n",
    "logs/02-1.jsonl": assistant(text("Reading the task.")) + "\n" + assistant(tool("Read", file_path="/q/02-second.md")) + "\n",
}


class MarkdownTest(unittest.TestCase):
    def test_a_table_cell_keeps_an_escaped_pipe_in_text_and_in_a_code_span(self):
        html = c4e.markdown("| Field | Rule |\n|---|---|\n| `a \\| b` | either \\| or |\n")
        self.assertEqual(
            html,
            '<div class="table"><table><thead><tr><th>Field</th><th>Rule</th></tr></thead>'
            "<tbody><tr><td><code>a | b</code></td><td>either | or</td></tr></tbody></table></div>",
        )

    def test_bullet_and_numbered_lists_nest_by_indentation(self):
        self.assertEqual(
            c4e.markdown("- one\n  - two\n    1. three\n- four\n"),
            "<ul><li>one\n<ul><li>two\n<ol><li>three</li></ol></li></ul></li><li>four</li></ul>",
        )

    def test_a_numbered_item_holds_an_indented_paragraph_after_a_blank_line(self):
        self.assertEqual(
            c4e.markdown("12. **Centurion.** Pick it.\n13. **Corporate.**\n\n    Add a step.\n"),
            '<ol start="12"><li><p><strong>Centurion.</strong> Pick it.</p></li>'
            "<li><p><strong>Corporate.</strong></p>\n<p>Add a step.</p></li></ol>",
        )

    def test_a_code_span_keeps_its_text_as_written(self):
        self.assertEqual(
            c4e.markdown("Run `ls *.md` and `snake_case_name`, not *this*."),
            "<p>Run <code>ls *.md</code> and <code>snake_case_name</code>, not <em>this</em>.</p>",
        )

    def test_html_in_the_source_shows_as_text(self):
        html = c4e.markdown(
            '<script>alert(1)</script>\n\n<img src=x onerror="alert(1)">\n\n'
            "```\n<details>\n```\n\n| a |\n|---|\n| <b>x</b> |\n"
        )
        self.assertNotIn("<script", html)
        self.assertNotIn("<img", html)
        self.assertNotIn("<details", html)
        self.assertNotIn("<b>", html)
        self.assertIn("<p>&lt;script&gt;alert(1)&lt;/script&gt;</p>", html)
        self.assertIn("<pre><code>&lt;details&gt;\n</code></pre>", html)

    def test_an_entity_the_file_wrote_shows_as_its_character_outside_code(self):
        self.assertEqual(
            c4e.markdown("A `&lt;time>` placeholder: &lt;time>."),
            "<p>A <code>&amp;lt;time&gt;</code> placeholder: &lt;time&gt;.</p>",
        )

    def test_links_with_a_script_scheme_stay_text(self):
        self.assertEqual(
            c4e.markdown("[guide](README.md#try-it) [site](https://example.com/a_b) [bad](javascript:alert)"),
            '<p><a href="README.md#try-it">guide</a> <a href="https://example.com/a_b">site</a> [bad](javascript:alert)</p>',
        )

    def test_checklist_items_headings_quotes_and_fences(self):
        html = c4e.markdown("# Plan #\n\n- [ ] open\n- [x] done\n\n> - quoted\n\n~~~\n  kept\n~~~\n")
        self.assertEqual(
            html,
            "<h1>Plan</h1>\n"
            '<ul><li class="task"><input type="checkbox" disabled> open</li>'
            '<li class="task"><input type="checkbox" disabled checked> done</li></ul>\n'
            "<blockquote><ul><li>quoted</li></ul></blockquote>\n"
            "<pre><code>  kept\n</code></pre>",
        )


class LogTest(unittest.TestCase):
    def test_assistant_text_and_tool_uses_as_the_jq_filter_prints_them(self):
        lines = [
            json.dumps({"type": "system", "subtype": "init", "session_id": "6f0c1c52"}),
            assistant({"type": "thinking", "thinking": "", "signature": "CAQSjgYK"}),
            assistant(text("Fresh start (this is session 25-1).\nSetting status.")),
            assistant(tool("Bash", command="ls", description="List the queue"), tool("Read", file_path="/q/25.md")),
            assistant(tool("Edit", description=None, file_path="/q/26.md"), tool("Grep", description=7)),
            json.dumps({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "ok"}]}}),
            json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "Done."}),
            '{"type":"assistant","message":{"content":[{"type":"text","te',
        ]
        self.assertEqual(
            c4e.formatted(lines),
            [
                "> Fresh start (this is session 25-1).\nSetting status.",
                "  Bash: List the queue",
                "  Read: /q/25.md",
                "  Edit: /q/26.md",
                "  Grep: 7",
            ],
        )

    def test_a_tool_use_with_no_description_or_file_path_is_left_out(self):
        lines = [
            assistant(tool("Bash", command="git status"), text("Checked.")),
            assistant(tool("TodoWrite", todos=[]), tool("Edit", description="", file_path="/q/25.md")),
            assistant(tool("ToolSearch", query="select:Monitor", description=None, file_path=False)),
            assistant(tool("SubagentHandback", message="Done."), tool("Read", file_path="/q/25.md")),
        ]
        self.assertEqual(c4e.formatted(lines), ["> Checked.", "  Read: /q/25.md"])


class StateTest(unittest.TestCase):
    def state(self, files):
        folder = write_files(temp_folder(self), QUEUE | files)
        state = c4e.dashboard_state(folder)
        for task in state["tasks"]:
            self.assertIsInstance(task.pop("modified"), float)
        if state["questions"]:
            self.assertIsInstance(state["questions"].pop("modified"), float)
        return folder, state

    def test_the_state_of_a_queue_with_a_run_in_progress(self):
        folder, state = self.state({"logs/run.pid": f"{os.getpid()}\n"})
        self.assertEqual(
            state,
            {
                "queue": str(folder),
                "error": None,
                "run": os.getpid(),
                "session": {"log": "02-1.jsonl", "task": "02", "n": 1, "started": "2026-12-16 10:20:00", "running": True},
                "questions": {"open": 2},
                "tasks": [
                    {"id": "01", "file": "01-first.md", "title": "01. First", "status": "done (2026-12-01).",
                     "state": "done", "waits": [], "todo": False},
                    {"id": "02", "file": "02-second.md", "title": "02. Second", "status": "in progress.",
                     "state": "in progress", "waits": [], "todo": True},
                    {"id": "03", "file": "03-third.md", "title": "03. Third", "status": "not started.",
                     "state": "not started", "waits": ["02"], "todo": False},
                    {"id": "04", "file": "04-fourth.md", "title": "Fourth",
                     "status": "blocked: 2 sessions ended with the task unbuilt", "state": "blocked", "waits": [], "todo": False},
                ],
            },
        )

    def test_no_live_lock_means_no_running_session(self):
        dead = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True).stdout
        _, state = self.state({"logs/run.pid": dead})
        self.assertIsNone(state["run"])
        self.assertFalse(state["session"]["running"])

    def test_an_ended_session_is_not_running_while_the_run_waits(self):
        ended = QUEUE["logs/run.log"] + "2026-12-16 10:50:00 end 02 session 1 after 30 min: exit 1, usage limit, status in progress\n"
        _, state = self.state({"logs/run.pid": f"{os.getpid()}\n", "logs/run.log": ended})
        self.assertEqual((state["session"]["log"], state["session"]["running"]), ("02-1.jsonl", False))

    def test_without_a_run_log_the_session_is_the_newest_jsonl(self):
        folder = write_files(temp_folder(self), QUEUE)
        (folder / "logs" / "run.log").unlink()
        os.utime(folder / "logs" / "02-1.jsonl", (1_000_000, 1_000_000))
        self.assertEqual(c4e.dashboard_state(folder)["session"]["log"], "01-1.jsonl")

    def test_a_task_file_the_queue_cannot_read_is_an_error_not_a_crash(self):
        _, state = self.state({"05-broken.md": "# Broken\n\n- Status: finished\n"})
        self.assertIn("05-broken.md", state["error"])
        self.assertEqual(state["tasks"], [])


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.queue = write_files(temp_folder(self), QUEUE)
        self.server = c4e.Dashboard(self.queue, 0)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def connect(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        self.addCleanup(connection.close)
        return connection

    def get(self, path, **headers):
        connection = self.connect()
        connection.request("GET", path, headers=headers)
        response = connection.getresponse()
        return response.status, response.getheader("Content-Type"), response.read().decode()

    def events(self, response):
        name = None
        while line := response.readline().decode():
            if line.startswith("event: "):
                name = line.removeprefix("event: ").strip()
            elif line.startswith("data: "):
                yield name, json.loads(line.removeprefix("data: "))

    def test_the_page_the_state_a_task_and_the_questions(self):
        status, kind, page = self.get("/")
        self.assertEqual((status, kind), (200, "text/html; charset=utf-8"))
        self.assertTrue(page.startswith("<!doctype html>"))
        status, kind, body = self.get("/state")
        self.assertEqual((status, kind), (200, "application/json; charset=utf-8"))
        self.assertEqual([task["id"] for task in json.loads(body)["tasks"]], ["01", "02", "03", "04"])
        status, _, task = self.get("/task/02")
        self.assertEqual(status, 200)
        self.assertIn("<h1>02. Second</h1>", task)
        self.assertIn("<td><code>a | b</code></td>", task)
        self.assertIn('<p class="file">02-second.todo.md</p>', task)
        self.assertIn('<input type="checkbox" disabled> 2. Build it.', task)
        status, _, questions = self.get("/questions")
        self.assertEqual(status, 200)
        self.assertIn("<code>git push</code>", questions)

    def test_a_path_that_names_no_task_or_view_is_not_found(self):
        for path in ["/task/99", "/task/README", "/QUESTIONS.md", "/01-first.md", "/logs/run.log", "/task/..%2F..%2Fetc%2Fpasswd", "/../../etc/passwd"]:
            with self.subTest(path):
                status, _, body = self.get(path)
                self.assertEqual((status, body), (404, "Not found."))

    def test_a_request_for_another_host_name_is_refused(self):
        status, _, _ = self.get("/state", Host=f"attacker.example:{self.server.server_port}")
        self.assertEqual(status, 403)

    def test_the_log_streams_appended_lines_and_switches_to_a_new_session(self):
        connection = self.connect()
        connection.request("GET", "/log")
        response = connection.getresponse()
        self.assertEqual(response.getheader("Content-Type"), "text/event-stream")
        events = self.events(response)
        self.assertEqual(next(events), ("run", {"reset": True, "lines": QUEUE["logs/run.log"].splitlines()}))
        self.assertEqual(
            next(events),
            ("log", {"file": "02-1.jsonl", "reset": True, "lines": ["> Reading the task.", "  Read: /q/02-second.md"]}),
        )

        with (self.queue / "logs" / "02-1.jsonl").open("a") as log:
            log.write(assistant(text("Appended after connecting.")) + "\n")
        self.assertEqual(next(events), ("log", {"file": "02-1.jsonl", "reset": False, "lines": ["> Appended after connecting."]}))

        write_files(self.queue, {"logs/03-1.jsonl": assistant(tool("Bash", description="Start task 03")) + "\n"})
        with (self.queue / "logs" / "run.log").open("a") as log:
            log.write("2026-12-16 11:00:00 start 03 session 1\n")
        received = [next(events), next(events)]
        self.assertIn(("log", {"file": "03-1.jsonl", "reset": True, "lines": ["  Bash: Start task 03"]}), received)
        self.assertIn(("run", {"reset": False, "lines": ["2026-12-16 11:00:00 start 03 session 1"]}), received)


class CommandTest(unittest.TestCase):
    def test_dashboard_prints_its_url_on_127_0_0_1(self):
        queue = write_files(temp_folder(self), QUEUE)
        process = subprocess.Popen(
            [sys.executable, "-I", str(SCRIPT), "dashboard", str(queue), "--port", "0"], stdout=subprocess.PIPE, text=True
        )
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.terminate)
        ready, _, _ = select.select([process.stdout], [], [], 10)
        self.assertTrue(ready, "the dashboard printed nothing within 10 s")
        url = re.match(r"http://127\.0\.0\.1:([0-9]+)/ ", process.stdout.readline())
        self.assertIsNotNone(url)
        connection = http.client.HTTPConnection("127.0.0.1", int(url[1]), timeout=5)
        self.addCleanup(connection.close)
        connection.request("GET", "/state")
        self.assertEqual(json.loads(connection.getresponse().read())["queue"], str(queue))

    def test_a_port_that_is_no_number_shows_the_usage(self):
        with redirect_stderr(io.StringIO()) as usage:
            self.assertEqual(c4e.main(["dashboard", "--port", "http"]), 2)
        self.assertIn("claude4ever dashboard [<queue>] [--port N]", usage.getvalue())


if __name__ == "__main__":
    unittest.main()
