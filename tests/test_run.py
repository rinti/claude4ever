import io
import json
import os
import signal
import subprocess
import sys
import time
import unittest
from contextlib import redirect_stderr
from datetime import UTC, datetime, timedelta

from helpers import ROOT, SCRIPT, Rig, c4e, failed, ok, task, temp_folder, usage_limit, write_files

BUILT = {"result": ok(), "status": "built"}


class RunTest(unittest.TestCase):
    def test_a_dependency_chain_is_built_in_order(self):
        rig = Rig(
            self,
            {"01-a.md": task(depends="02"), "02-b.md": task(depends="03."), "03-c.md": task(depends="nothing.")},
            {"01": [BUILT], "02": [BUILT], "03": [BUILT]},
        )
        rig.run()
        self.assertEqual(rig.sleeps, [])
        self.assertEqual([s["task"] for s in rig.sessions()], ["03", "02", "01"])
        self.assertEqual([rig.state(id) for id in ["01", "02", "03"]], ["built"] * 3)
        self.assertIn("no task can run", rig.run_log())
        self.assertNotIn("- [ ]", rig.questions())

    def test_a_limit_sleeps_until_the_reset_and_counts_as_neither_error_nor_session(self):
        now = datetime.now(UTC)
        at = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=3)
        text = f"You've hit your limit · resets {at.hour % 12 or 12}{'am' if at.hour < 12 else 'pm'} (UTC)"
        rig = Rig(
            self,
            {"01-a.md": task()},
            {"01": [{"result": usage_limit(text), "exit": 1}, BUILT]},
            {"sessions_per_task": 1, "errors_in_a_row": 1, "shortest_session": 3600},
        )
        rig.run()
        sleeps = rig.sleeps
        self.assertEqual(len(sleeps), 1)
        self.assertAlmostEqual(sleeps[0], (at - now).total_seconds() + 120, delta=10)
        self.assertEqual(rig.state("01"), "built")
        self.assertEqual(len(rig.sessions()), 2)
        self.assertNotIn("- [ ]", rig.questions())

    def test_a_task_never_built_is_blocked_and_holds_back_only_its_dependents(self):
        rig = Rig(
            self,
            {"01-a.md": task(), "02-b.md": task(depends="01"), "03-c.md": task(depends="none")},
            {"01": [{"result": ok()}], "03": [BUILT]},
            {"sessions_per_task": 2},
        )
        rig.run()
        self.assertEqual(rig.sleeps, [])
        self.assertEqual([s["task"] for s in rig.sessions()], ["01", "01", "03"])
        reason = "2 sessions ended with the task unbuilt, logs logs/01-*.jsonl"
        self.assertEqual(rig.status_line("01"), f"- Status: blocked: {reason}")
        self.assertIn(f"\n- [ ] **blocked** 01: {reason}. Read the last log", rig.questions())
        self.assertIn("blocked 01", rig.run_log())
        self.assertEqual(rig.state("02"), "not started")
        self.assertEqual(rig.state("03"), "built")

    def test_errors_in_a_row_stop_the_factory_with_an_item(self):
        rig = Rig(self, {"01-a.md": task()}, {"01": [{"exit": 1}]}, {"errors_in_a_row": 3, "error_wait": 5})
        rig.run()
        self.assertEqual(rig.sleeps, [5, 5])
        self.assertEqual(len(rig.sessions()), 3)
        self.assertIn("\n- [ ] **only you** 01: The factory stopped after 3 sessions in a row", rig.questions())
        self.assertIn("stopping after 3 errors in a row", rig.run_log())

    def test_an_item_shows_a_tag_in_the_error_as_text_in_obsidian(self):
        rig = Rig(self, {"01-a.md": task()}, {"01": [{"result": failed("API Error: 502 <html> Bad Gateway")}]}, {"errors_in_a_row": 1})
        rig.run()
        self.assertIn("API Error: 502 &lt;html> Bad Gateway", rig.questions())
        self.assertNotIn("<html>", rig.questions())

    def test_what_counts_as_an_error(self):
        cases = {
            "a non-zero exit": ({"result": ok(), "exit": 1}, 0),
            "an error result": ({"result": failed()}, 0),
            "no result": ({}, 0),
            "a short session": ({"result": ok()}, 3600),
        }
        for name, (step, shortest) in cases.items():
            with self.subTest(name):
                rig = Rig(
                    self,
                    {"01-a.md": task()},
                    {"01": [step]},
                    {"errors_in_a_row": 2, "sessions_per_task": 5, "shortest_session": shortest, "error_wait": 7},
                )
                rig.run()
                self.assertEqual(rig.sleeps, [7])
                self.assertIn("**only you** 01", rig.questions())

    def test_a_built_task_is_no_error_whatever_the_session_ended_on(self):
        rig = Rig(
            self,
            {"01-a.md": task(), "02-b.md": task()},
            {"01": [{"result": failed(), "status": "built", "exit": 1}], "02": [BUILT]},
            {"errors_in_a_row": 1, "shortest_session": 3600},
        )
        rig.run()
        self.assertEqual(rig.sleeps, [])
        self.assertEqual(rig.state("02"), "built")

    def test_a_session_that_ends_well_resets_the_error_count(self):
        rig = Rig(
            self,
            {"01-a.md": task(), "02-b.md": task()},
            {"01": [{"exit": 1}, BUILT], "02": [{"exit": 1}, BUILT]},
            {"errors_in_a_row": 2, "error_wait": 5},
        )
        rig.run()
        self.assertEqual(rig.sleeps, [5, 5])
        self.assertEqual([rig.state("01"), rig.state("02")], ["built", "built"])

    def test_stop_with_an_id_stops_once_that_task_can_no_longer_run(self):
        rig = Rig(self, {"01-a.md": task(), "02-b.md": task(), "03-c.md": task()}, {id: [BUILT] for id in ["01", "02", "03"]})
        (rig.queue / "STOP").write_text("02\n")
        rig.run()
        self.assertEqual([s["task"] for s in rig.sessions()], ["01", "02"])
        self.assertEqual(rig.state("03"), "not started")
        self.assertIn("STOP names 02, which can no longer run", rig.run_log())

    def test_an_empty_stop_stops_before_the_next_session(self):
        rig = Rig(self, {"01-a.md": task(), "02-b.md": task()}, {"01": [BUILT | {"stop": ""}], "02": [BUILT]})
        rig.run()
        self.assertEqual([s["task"] for s in rig.sessions()], ["01"])
        self.assertIn("STOP file found", rig.run_log())

    def test_a_new_run_deletes_a_stop_that_would_end_it_at_once(self):
        for stop in ["", "01"]:
            with self.subTest(stop=stop):
                rig = Rig(self, {"01-a.md": task("built"), "02-b.md": task()}, {"02": [BUILT]})
                (rig.queue / "STOP").write_text(stop)
                rig.run()
                self.assertEqual(rig.state("02"), "built")
                self.assertFalse((rig.queue / "STOP").exists())

    def test_a_stale_lock_is_taken_over_and_removed_at_the_end(self):
        rig = Rig(self, {"01-a.md": task()}, {"01": [BUILT]})
        dead = subprocess.Popen(["/usr/bin/true"])
        dead.wait()
        write_files(rig.queue, {"logs/run.pid": f"{dead.pid}\n"})
        rig.run()
        self.assertEqual(rig.sessions()[0]["lock"], str(os.getpid()))
        self.assertFalse((rig.queue / "logs" / "run.pid").exists())

    def test_a_lock_whose_pid_is_alive_refuses_to_run(self):
        rig = Rig(self, {"01-a.md": task()}, {"01": [BUILT]})
        alive = subprocess.Popen(["/bin/sleep", "60"])
        self.addCleanup(alive.wait)
        self.addCleanup(alive.kill)
        write_files(rig.queue, {"logs/run.pid": f"{alive.pid}\n"})
        with redirect_stderr(io.StringIO()) as err:
            rig.run()
        self.assertEqual(rig.code, 1)
        self.assertIn(str(alive.pid), err.getvalue())
        self.assertEqual(rig.sessions(), [])
        self.assertEqual((rig.queue / "logs" / "run.pid").read_text(), f"{alive.pid}\n")

    def test_the_session_command(self):
        rig = Rig(
            self,
            {"01-hello.md": task(), "playbook.md": "# Playbook\n"},
            {"01": [{"result": ok()}, BUILT]},
            {"skill": "/plugin:mode", "playbook": "playbook.md", "effort": "low", "bg_wait_ceiling_ms": 1234},
        )
        rig.run()
        queue = rig.queue
        prompt = (
            f'/plugin:mode Work the task {queue}/01-hello.md until its Status line starts with "built". '
            f"Follow {ROOT}/UNATTENDED.md and the project playbook {queue}/playbook.md. "
            f"{queue}/QUESTIONS.md is the only channel to the human."
        )
        again = f" An earlier factory session on this task stopped before the task was built. Its log is {queue}/logs/01-1.jsonl."
        flags = ["--effort", "low", "--permission-mode", "auto", "--permission-prompts", "none"]
        first, second = rig.sessions()
        self.assertEqual(first["argv"], ["-p", prompt, *flags, "--name", "queue-01-1", "--output-format", "stream-json", "--verbose"])
        self.assertEqual(second["argv"][1], prompt + again)
        self.assertEqual(second["argv"][9], "queue-01-2")
        self.assertEqual(first["cwd"], str(rig.workspace))
        env = {
            "CLAUDE_EFFORT": "low",
            "CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS": "1234",
            "CLAUDE_CODE_RETRY_WATCHDOG": "1",
            "CLAUDE_CODE_OAUTH_TOKEN": None,
        }
        self.assertEqual(first["env"], env)
        self.assertIn('"type":"result"', (queue / "logs" / "01-1.jsonl").read_text())
        self.assertTrue((queue / "logs" / "01-1.err").exists())

    def test_the_prompt_without_skill_or_playbook(self):
        rig = Rig(self, {"01-a.md": task()}, {"01": [BUILT]}, {"skill": "", "name": "proj"})
        rig.run()
        queue = rig.queue
        prompt = (
            f'Work the task {queue}/01-a.md until its Status line starts with "built". '
            f"Follow {ROOT}/UNATTENDED.md. {queue}/QUESTIONS.md is the only channel to the human."
        )
        self.assertEqual(rig.sessions()[0]["argv"][1], prompt)
        self.assertEqual(rig.sessions()[0]["argv"][9], "proj-01-1")

    def test_the_keychain_token_reaches_the_session_and_nothing_prints_it(self):
        rig = Rig(self, {"01-a.md": task()}, {"01": [BUILT]}, {"keychain": "my-service"})
        rig.env["FAKE_KEYCHAIN_TOKEN"] = "sk-ant-oat01-SECRET"
        rig.run()
        self.assertEqual(rig.sessions()[0]["env"]["CLAUDE_CODE_OAUTH_TOKEN"], "sk-ant-oat01-SECRET")
        self.assertEqual(rig.tool_calls("security"), [["find-generic-password", "-a", os.environ["USER"], "-s", "my-service", "-w"]])
        self.assertNotIn("SECRET", rig.output.getvalue() + rig.run_log())

    def test_a_keychain_item_with_no_oauth_token_stops_before_any_session(self):
        rig = Rig(self, {"01-a.md": task()}, {"01": [BUILT]}, {"keychain": "my-service"})
        rig.env["FAKE_KEYCHAIN_TOKEN"] = "sk-ant-api03-SECRET"
        rig.run()
        self.assertEqual(rig.sessions(), [])
        self.assertIn("the keychain item my-service holds no sk-ant-oat token", rig.run_log())
        self.assertNotIn("SECRET", rig.output.getvalue() + rig.run_log())

    def test_no_keychain_item_or_no_keychain_runs_with_the_usual_login(self):
        for keychain, security_calls in [("my-service", 1), ("", 0)]:
            with self.subTest(keychain=keychain):
                rig = Rig(self, {"01-a.md": task()}, {"01": [BUILT]}, {"keychain": keychain})
                rig.run()
                self.assertIsNone(rig.sessions()[0]["env"]["CLAUDE_CODE_OAUTH_TOKEN"])
                self.assertEqual(len(rig.tool_calls("security")), security_calls)

    def test_the_preflight_runs_in_the_workspace(self):
        rig = Rig(self, {"01-a.md": task()}, {"01": [BUILT]}, {"preflight": "pwd > preflight.txt"})
        rig.run()
        self.assertEqual((rig.workspace / "preflight.txt").read_text().strip(), str(rig.workspace))
        self.assertEqual(rig.state("01"), "built")

    def test_a_failing_preflight_stops_before_any_session(self):
        rig = Rig(self, {"01-a.md": task()}, {"01": [BUILT]}, {"preflight": "exit 3"})
        rig.run()
        self.assertEqual(rig.sessions(), [])
        self.assertIn("the preflight 'exit 3' exited 3", rig.run_log())

    def test_it_keeps_the_mac_awake_and_ends_with_the_list_and_a_notification(self):
        rig = Rig(self, {"01-a.md": task(), "02-b.md": task("blocked: x")}, {"01": [BUILT]}, {"name": "proj"})
        rig.run()
        self.assertEqual(rig.tool_calls("caffeinate"), [["-is", "-w", str(os.getpid())]])
        header = f"# proj factory: what needs the human\n\nItems follow the rules in {ROOT}/UNATTENDED.md. Tick an item when it is handled.\n"
        self.assertEqual(rig.questions(), header)
        self.assertTrue(rig.run_log().endswith("no task can run\n01   built\n02   blocked\n"))
        [notification] = rig.tool_calls("osascript")
        self.assertEqual(notification[-2:], [f"The queue stopped. Read {rig.queue}/QUESTIONS.md.", "claude4ever proj"])

    def test_a_task_file_gone_bad_mid_run_is_logged_with_its_name(self):
        rig = Rig(self, {"01-a.md": task(), "02-b.md": task()}, {"01": [{"result": ok(), "status": "finished"}]})
        rig.run()
        self.assertEqual(rig.code, 0)
        self.assertIn("01-a.md: Status 'finished'", rig.run_log())
        self.assertEqual(len(rig.tool_calls("osascript")), 1)

    def earlier_session(self, name):
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "--name", name])
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def test_a_session_an_earlier_run_left_running_is_waited_for_and_reported(self):
        rig = Rig(
            self,
            {"01-a.md": task("built"), "02-b.md": task("in progress")},
            {"02": [BUILT]},
            {"name": "proj", "unread_reset_wait": 33},
        )
        write_files(rig.queue, {"logs/02-1.jsonl": json.dumps(usage_limit("Limit reached."), separators=(",", ":"))})
        earlier = self.earlier_session("proj-02-1")

        def end_it(seconds):
            if seconds == 60:
                earlier.terminate()
                earlier.wait()

        rig.run(on_sleep=end_it)
        self.assertEqual(rig.sleeps, [60, 33])
        log = rig.run_log()
        self.assertIn("waiting for the session an earlier run started", log)
        self.assertIn("end 02 session 1 (started by an earlier run): usage limit, status in progress", log)
        [session] = rig.sessions()
        self.assertEqual(session["argv"][9], "proj-02-2")

    def test_sessions_of_another_queue_are_not_waited_for(self):
        rig = Rig(self, {"01-a.md": task()}, {"01": [BUILT]}, {"name": "proj"})
        self.earlier_session("proj2-01-1")
        self.earlier_session("proj-x-01-1")
        rig.run()
        self.assertEqual(rig.sleeps, [])
        self.assertEqual(rig.state("01"), "built")

    def test_no_claude_on_path_stops_before_any_session(self):
        rig = Rig(self, {"01-a.md": task()}, {"01": [BUILT]})
        (rig.bin / "claude").unlink()
        rig.run()
        self.assertIn("claude is not on PATH", rig.run_log())


class ProcessTest(unittest.TestCase):
    def cli(self, rig, *args, **popen):
        env = {key: value for key, value in os.environ.items() if key != "CLAUDE_CODE_OAUTH_TOKEN"} | rig.env
        return subprocess.Popen([sys.executable, "-I", str(SCRIPT), *args, str(rig.queue)], env=env, **popen)

    def wait_for(self, check, seconds=20):
        deadline = time.monotonic() + seconds
        while not check():
            self.assertLess(time.monotonic(), deadline, "timed out")
            time.sleep(0.05)

    def test_sigterm_removes_the_lock_and_leaves_the_session_running(self):
        rig = Rig(self, {"01-a.md": task()}, {"01": [{"sleep": 60}]})
        runner = self.cli(rig, "run", stdout=subprocess.DEVNULL)
        self.addCleanup(runner.wait)
        self.addCleanup(runner.kill)
        self.wait_for(rig.sessions)
        session = rig.sessions()[0]["pid"]
        self.addCleanup(os.kill, session, signal.SIGKILL)
        self.assertTrue((rig.queue / "logs" / "run.pid").exists())
        runner.terminate()
        self.assertEqual(runner.wait(10), 128 + signal.SIGTERM)
        self.assertFalse((rig.queue / "logs" / "run.pid").exists())
        os.kill(session, 0)

    def test_start_works_the_queue_in_a_detached_process_and_prints_its_pid(self):
        rig = Rig(self, {"01-a.md": task(), "02-b.md": task(depends="01")}, {"01": [BUILT | {"sleep": 1}], "02": [BUILT]})
        starter = self.cli(rig, "start", stdout=subprocess.PIPE, text=True)
        out, _ = starter.communicate(timeout=10)
        self.assertEqual(starter.returncode, 0)
        pid = int(out)
        self.assertEqual(os.getsid(pid), pid)
        self.wait_for(lambda: not alive(pid))
        self.assertEqual([rig.state("01"), rig.state("02")], ["built", "built"])
        self.assertIn("no task can run", (rig.queue / "logs" / "nohup.out").read_text())

    def test_start_refuses_while_a_run_holds_the_lock(self):
        rig = Rig(self, {"01-a.md": task()}, {"01": [BUILT]})
        holder = subprocess.Popen(["/bin/sleep", "60"])
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        write_files(rig.queue, {"logs/run.pid": f"{holder.pid}\n"})
        starter = self.cli(rig, "start", stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        out, err = starter.communicate(timeout=10)
        self.assertEqual((starter.returncode, out), (1, ""))
        self.assertIn(str(holder.pid), err)
        self.assertFalse((rig.queue / "logs" / "nohup.out").exists())


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class StopTest(unittest.TestCase):
    def setUp(self):
        self.queue = write_files(temp_folder(self), {"01-a.md": task(), "02-b.md": task()})

    def test_stop_writes_an_empty_stop_or_one_holding_the_id(self):
        self.assertEqual(c4e.main(["stop", str(self.queue)]), 0)
        self.assertEqual((self.queue / "STOP").read_text(), "")
        self.assertEqual(c4e.main(["stop", str(self.queue), "02"]), 0)
        self.assertEqual((self.queue / "STOP").read_text(), "02")

    def test_stop_with_only_an_id_stops_the_queue_in_the_current_folder(self):
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.queue)
        self.assertEqual(c4e.main(["stop", "02"]), 0)
        self.assertEqual((self.queue / "STOP").read_text(), "02")

    def test_stop_refuses_an_id_that_is_no_task(self):
        with redirect_stderr(io.StringIO()):
            self.assertEqual(c4e.main(["stop", str(self.queue), "03"]), 1)
        self.assertFalse((self.queue / "STOP").exists())


class ConfigTest(unittest.TestCase):
    def test_a_bad_setting_fails_at_start_and_names_the_key_or_path(self):
        cases = [
            ({"sessions": 2}, "sessions"),
            ({"sessions_per_task": "2"}, "sessions_per_task"),
            ({"workspace": "nowhere"}, "nowhere"),
            ({"playbook": "nope.md"}, "nope.md"),
        ]
        for config, key in cases:
            with self.subTest(key):
                rig = Rig(self, {"01-a.md": task()}, {"01": [BUILT]}, config)
                with redirect_stderr(io.StringIO()) as err:
                    rig.run()
                self.assertEqual(rig.code, 1)
                self.assertIn(key, err.getvalue())
                self.assertEqual(rig.sessions(), [])

    def test_a_relative_workspace_resolves_against_the_queue_folder(self):
        rig = Rig(self, {"01-a.md": task()}, {"01": [BUILT]})
        rig.write_config({"workspace": "../workspace", "keychain": ""})
        rig.run()
        self.assertEqual(rig.sessions()[0]["cwd"], str(rig.workspace))

    def test_the_default_workspace_is_the_git_top_level_else_the_queue_folder(self):
        rig = Rig(self, {"01-a.md": task()}, {"01": [BUILT]})
        rig.write_config({"keychain": ""})
        rig.run()
        self.assertEqual(rig.sessions()[0]["cwd"], str(rig.queue))

        rig = Rig(self, {"01-a.md": task()}, {"01": [BUILT]})
        rig.write_config({"keychain": ""})
        subprocess.run(["git", "init", "-q", str(rig.root)], check=True)
        rig.run()
        self.assertEqual(rig.sessions()[0]["cwd"], str(rig.root))


if __name__ == "__main__":
    unittest.main()
