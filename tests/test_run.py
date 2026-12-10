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

from helpers import ROOT, SCRIPT, Factory, c4e, failed, ok, task, temp_folder, usage_limit, write_files

BUILT = {"result": ok(), "status": "built"}


class RunTest(unittest.TestCase):
    def test_a_dependency_chain_is_built_in_order(self):
        factory = Factory(
            self,
            {"01-a.md": task(depends="02"), "02-b.md": task(depends="03."), "03-c.md": task(depends="nothing.")},
            {"01": [BUILT], "02": [BUILT], "03": [BUILT]},
        )
        self.assertEqual(factory.run(), [])
        self.assertEqual([s["task"] for s in factory.sessions()], ["03", "02", "01"])
        self.assertEqual([factory.state(id) for id in ["01", "02", "03"]], ["built"] * 3)
        self.assertIn("no task can run", factory.run_log())
        self.assertNotIn("- [ ]", factory.questions())

    def test_a_limit_sleeps_until_the_reset_and_counts_as_neither_error_nor_session(self):
        now = datetime.now(UTC)
        at = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=3)
        text = f"You've hit your limit · resets {at.hour % 12 or 12}{'am' if at.hour < 12 else 'pm'} (UTC)"
        factory = Factory(
            self,
            {"01-a.md": task()},
            {"01": [{"result": usage_limit(text), "exit": 1}, BUILT]},
            {"sessions_per_task": 1, "errors_in_a_row": 1, "shortest_session": 3600},
        )
        sleeps = factory.run()
        self.assertEqual(len(sleeps), 1)
        self.assertAlmostEqual(sleeps[0], (at - now).total_seconds() + 120, delta=10)
        self.assertEqual(factory.state("01"), "built")
        self.assertEqual(len(factory.sessions()), 2)
        self.assertNotIn("- [ ]", factory.questions())

    def test_a_task_never_built_is_blocked_and_holds_back_only_its_dependents(self):
        factory = Factory(
            self,
            {"01-a.md": task(), "02-b.md": task(depends="01"), "03-c.md": task(depends="none")},
            {"01": [{"result": ok()}], "03": [BUILT]},
            {"sessions_per_task": 2},
        )
        self.assertEqual(factory.run(), [])
        self.assertEqual([s["task"] for s in factory.sessions()], ["01", "01", "03"])
        reason = "2 sessions ended with the task unbuilt, logs logs/01-*.jsonl"
        self.assertEqual(factory.status_line("01"), f"- Status: blocked: {reason}")
        self.assertIn(f"\n- [ ] **blocked** 01: {reason}. Read the last log", factory.questions())
        self.assertIn("blocked 01", factory.run_log())
        self.assertEqual(factory.state("02"), "not started")
        self.assertEqual(factory.state("03"), "built")

    def test_errors_in_a_row_stop_the_factory_with_an_item(self):
        factory = Factory(self, {"01-a.md": task()}, {"01": [{"exit": 1}]}, {"errors_in_a_row": 3, "error_wait": 5})
        self.assertEqual(factory.run(), [5, 5])
        self.assertEqual(len(factory.sessions()), 3)
        self.assertIn("\n- [ ] **only you** 01: The factory stopped after 3 sessions in a row", factory.questions())
        self.assertIn("stopping after 3 errors in a row", factory.run_log())

    def test_what_counts_as_an_error(self):
        cases = {
            "a non-zero exit": ({"result": ok(), "exit": 1}, 0),
            "an error result": ({"result": failed()}, 0),
            "no result": ({}, 0),
            "a short session": ({"result": ok()}, 3600),
        }
        for name, (step, shortest) in cases.items():
            with self.subTest(name):
                factory = Factory(
                    self,
                    {"01-a.md": task()},
                    {"01": [step]},
                    {"errors_in_a_row": 2, "sessions_per_task": 5, "shortest_session": shortest, "error_wait": 7},
                )
                self.assertEqual(factory.run(), [7])
                self.assertIn("**only you** 01", factory.questions())

    def test_a_built_task_is_no_error_whatever_the_session_ended_on(self):
        factory = Factory(
            self,
            {"01-a.md": task(), "02-b.md": task()},
            {"01": [{"result": failed(), "status": "built", "exit": 1}], "02": [BUILT]},
            {"errors_in_a_row": 1, "shortest_session": 3600},
        )
        self.assertEqual(factory.run(), [])
        self.assertEqual(factory.state("02"), "built")

    def test_a_session_that_ends_well_resets_the_error_count(self):
        factory = Factory(
            self,
            {"01-a.md": task(), "02-b.md": task()},
            {"01": [{"exit": 1}, BUILT], "02": [{"exit": 1}, BUILT]},
            {"errors_in_a_row": 2, "error_wait": 5},
        )
        self.assertEqual(factory.run(), [5, 5])
        self.assertEqual([factory.state("01"), factory.state("02")], ["built", "built"])

    def test_stop_with_an_id_stops_once_that_task_can_no_longer_run(self):
        factory = Factory(self, {"01-a.md": task(), "02-b.md": task(), "03-c.md": task()}, {id: [BUILT] for id in ["01", "02", "03"]})
        (factory.queue / "STOP").write_text("02\n")
        factory.run()
        self.assertEqual([s["task"] for s in factory.sessions()], ["01", "02"])
        self.assertEqual(factory.state("03"), "not started")
        self.assertIn("STOP names 02, which can no longer run", factory.run_log())

    def test_an_empty_stop_stops_before_the_next_session(self):
        factory = Factory(self, {"01-a.md": task(), "02-b.md": task()}, {"01": [BUILT | {"stop": ""}], "02": [BUILT]})
        factory.run()
        self.assertEqual([s["task"] for s in factory.sessions()], ["01"])
        self.assertIn("STOP file found", factory.run_log())

    def test_a_new_run_deletes_a_stop_that_would_end_it_at_once(self):
        for stop in ["", "01"]:
            with self.subTest(stop=stop):
                factory = Factory(self, {"01-a.md": task("built"), "02-b.md": task()}, {"02": [BUILT]})
                (factory.queue / "STOP").write_text(stop)
                factory.run()
                self.assertEqual(factory.state("02"), "built")
                self.assertFalse((factory.queue / "STOP").exists())

    def test_a_stale_lock_is_taken_over_and_removed_at_the_end(self):
        factory = Factory(self, {"01-a.md": task()}, {"01": [BUILT]})
        dead = subprocess.Popen(["/usr/bin/true"])
        dead.wait()
        write_files(factory.queue, {"logs/run.pid": f"{dead.pid}\n"})
        factory.run()
        self.assertEqual(factory.sessions()[0]["lock"], str(os.getpid()))
        self.assertFalse((factory.queue / "logs" / "run.pid").exists())

    def test_a_lock_whose_pid_is_alive_refuses_to_run(self):
        factory = Factory(self, {"01-a.md": task()}, {"01": [BUILT]})
        alive = subprocess.Popen(["/bin/sleep", "60"])
        self.addCleanup(alive.wait)
        self.addCleanup(alive.kill)
        write_files(factory.queue, {"logs/run.pid": f"{alive.pid}\n"})
        with redirect_stderr(io.StringIO()) as err:
            factory.run()
        self.assertEqual(factory.code, 1)
        self.assertIn(str(alive.pid), err.getvalue())
        self.assertEqual(factory.sessions(), [])
        self.assertEqual((factory.queue / "logs" / "run.pid").read_text(), f"{alive.pid}\n")

    def test_the_session_command(self):
        factory = Factory(
            self,
            {"01-hello.md": task(), "playbook.md": "# Playbook\n"},
            {"01": [{"result": ok()}, BUILT]},
            {"skill": "/plugin:mode", "playbook": "playbook.md", "effort": "low", "bg_wait_ceiling_ms": 1234},
        )
        factory.run()
        queue = factory.queue
        prompt = (
            f'/plugin:mode Work the task {queue}/01-hello.md until its Status line starts with "built". '
            f"Follow {ROOT}/UNATTENDED.md and the project playbook {queue}/playbook.md. "
            f"{queue}/QUESTIONS.md is the only channel to the human."
        )
        again = f" An earlier factory session on this task stopped before the task was built. Its log is {queue}/logs/01-1.jsonl."
        flags = ["--effort", "low", "--permission-mode", "auto", "--permission-prompts", "none"]
        first, second = factory.sessions()
        self.assertEqual(first["argv"], ["-p", prompt, *flags, "--name", "queue-01-1", "--output-format", "stream-json", "--verbose"])
        self.assertEqual(second["argv"][1], prompt + again)
        self.assertEqual(second["argv"][9], "queue-01-2")
        self.assertEqual(first["cwd"], str(factory.workspace))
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
        factory = Factory(self, {"01-a.md": task()}, {"01": [BUILT]}, {"skill": "", "name": "proj"})
        factory.run()
        queue = factory.queue
        prompt = (
            f'Work the task {queue}/01-a.md until its Status line starts with "built". '
            f"Follow {ROOT}/UNATTENDED.md. {queue}/QUESTIONS.md is the only channel to the human."
        )
        self.assertEqual(factory.sessions()[0]["argv"][1], prompt)
        self.assertEqual(factory.sessions()[0]["argv"][9], "proj-01-1")

    def test_the_keychain_token_reaches_the_session_and_nothing_prints_it(self):
        factory = Factory(self, {"01-a.md": task()}, {"01": [BUILT]}, {"keychain": "my-service"})
        factory.env["FAKE_KEYCHAIN_TOKEN"] = "sk-ant-oat01-SECRET"
        factory.run()
        self.assertEqual(factory.sessions()[0]["env"]["CLAUDE_CODE_OAUTH_TOKEN"], "sk-ant-oat01-SECRET")
        self.assertEqual(factory.tool_calls("security"), [["find-generic-password", "-a", os.environ["USER"], "-s", "my-service", "-w"]])
        self.assertNotIn("SECRET", factory.output.getvalue() + factory.run_log())

    def test_a_keychain_item_with_no_oauth_token_stops_before_any_session(self):
        factory = Factory(self, {"01-a.md": task()}, {"01": [BUILT]}, {"keychain": "my-service"})
        factory.env["FAKE_KEYCHAIN_TOKEN"] = "sk-ant-api03-SECRET"
        factory.run()
        self.assertEqual(factory.sessions(), [])
        self.assertIn("the keychain item my-service holds no sk-ant-oat token", factory.run_log())
        self.assertNotIn("SECRET", factory.output.getvalue() + factory.run_log())

    def test_no_keychain_item_or_no_keychain_runs_with_the_usual_login(self):
        for keychain, security_calls in [("my-service", 1), ("", 0)]:
            with self.subTest(keychain=keychain):
                factory = Factory(self, {"01-a.md": task()}, {"01": [BUILT]}, {"keychain": keychain})
                factory.run()
                self.assertIsNone(factory.sessions()[0]["env"]["CLAUDE_CODE_OAUTH_TOKEN"])
                self.assertEqual(len(factory.tool_calls("security")), security_calls)

    def test_the_preflight_runs_in_the_workspace(self):
        factory = Factory(self, {"01-a.md": task()}, {"01": [BUILT]}, {"preflight": "pwd > preflight.txt"})
        factory.run()
        self.assertEqual((factory.workspace / "preflight.txt").read_text().strip(), str(factory.workspace))
        self.assertEqual(factory.state("01"), "built")

    def test_a_failing_preflight_stops_before_any_session(self):
        factory = Factory(self, {"01-a.md": task()}, {"01": [BUILT]}, {"preflight": "exit 3"})
        factory.run()
        self.assertEqual(factory.sessions(), [])
        self.assertIn("the preflight 'exit 3' exited 3", factory.run_log())

    def test_it_keeps_the_mac_awake_and_ends_with_the_list_and_a_notification(self):
        factory = Factory(self, {"01-a.md": task(), "02-b.md": task("blocked: x")}, {"01": [BUILT]}, {"name": "proj"})
        factory.run()
        self.assertEqual(factory.tool_calls("caffeinate"), [["-is", "-w", str(os.getpid())]])
        self.assertTrue(factory.run_log().endswith("no task can run\n01   built\n02   blocked\n"))
        [notification] = factory.tool_calls("osascript")
        self.assertEqual(notification[-2:], [f"The queue stopped. Read {factory.queue}/QUESTIONS.md.", "claude4ever proj"])

    def test_a_task_file_gone_bad_mid_run_is_logged_with_its_name(self):
        factory = Factory(self, {"01-a.md": task(), "02-b.md": task()}, {"01": [{"result": ok(), "status": "finished"}]})
        factory.run()
        self.assertEqual(factory.code, 0)
        self.assertIn("01-a.md: Status 'finished'", factory.run_log())
        self.assertEqual(len(factory.tool_calls("osascript")), 1)

    def earlier_session(self, name):
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "--name", name])
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def test_a_session_an_earlier_run_left_running_is_waited_for_and_reported(self):
        factory = Factory(
            self,
            {"01-a.md": task("built"), "02-b.md": task("in progress")},
            {"02": [BUILT]},
            {"name": "proj", "unread_reset_wait": 33},
        )
        write_files(factory.queue, {"logs/02-1.jsonl": json.dumps(usage_limit("Limit reached."), separators=(",", ":"))})
        earlier = self.earlier_session("proj-02-1")

        def end_it(seconds):
            if seconds == 60:
                earlier.terminate()
                earlier.wait()

        self.assertEqual(factory.run(on_sleep=end_it), [60, 33])
        log = factory.run_log()
        self.assertIn("waiting for the session an earlier run started", log)
        self.assertIn("end 02 session 1 (started by an earlier run): usage limit, status in progress", log)
        [session] = factory.sessions()
        self.assertEqual(session["argv"][9], "proj-02-2")

    def test_sessions_of_another_queue_are_not_waited_for(self):
        factory = Factory(self, {"01-a.md": task()}, {"01": [BUILT]}, {"name": "proj"})
        self.earlier_session("proj2-01-1")
        self.earlier_session("proj-x-01-1")
        self.assertEqual(factory.run(), [])
        self.assertEqual(factory.state("01"), "built")

    def test_no_claude_on_path_stops_before_any_session(self):
        factory = Factory(self, {"01-a.md": task()}, {"01": [BUILT]})
        (factory.bin / "claude").unlink()
        factory.run()
        self.assertIn("claude is not on PATH", factory.run_log())


class ProcessTest(unittest.TestCase):
    def cli(self, factory, *args, **popen):
        env = {key: value for key, value in os.environ.items() if key != "CLAUDE_CODE_OAUTH_TOKEN"} | factory.env
        return subprocess.Popen([sys.executable, "-I", str(SCRIPT), *args, str(factory.queue)], env=env, **popen)

    def wait_for(self, check, seconds=20):
        deadline = time.monotonic() + seconds
        while not check():
            self.assertLess(time.monotonic(), deadline, "timed out")
            time.sleep(0.05)

    def test_sigterm_removes_the_lock_and_leaves_the_session_running(self):
        factory = Factory(self, {"01-a.md": task()}, {"01": [{"sleep": 60}]})
        runner = self.cli(factory, "run", stdout=subprocess.DEVNULL)
        self.addCleanup(runner.wait)
        self.addCleanup(runner.kill)
        self.wait_for(factory.sessions)
        session = factory.sessions()[0]["pid"]
        self.addCleanup(os.kill, session, signal.SIGKILL)
        self.assertTrue((factory.queue / "logs" / "run.pid").exists())
        runner.terminate()
        self.assertEqual(runner.wait(10), 128 + signal.SIGTERM)
        self.assertFalse((factory.queue / "logs" / "run.pid").exists())
        os.kill(session, 0)

    def test_start_works_the_queue_in_a_detached_process_and_prints_its_pid(self):
        factory = Factory(self, {"01-a.md": task(), "02-b.md": task(depends="01")}, {"01": [BUILT | {"sleep": 1}], "02": [BUILT]})
        starter = self.cli(factory, "start", stdout=subprocess.PIPE, text=True)
        out, _ = starter.communicate(timeout=10)
        self.assertEqual(starter.returncode, 0)
        pid = int(out)
        self.assertEqual(os.getsid(pid), pid)
        self.wait_for(lambda: not alive(pid))
        self.assertEqual([factory.state("01"), factory.state("02")], ["built", "built"])
        self.assertIn("no task can run", (factory.queue / "logs" / "nohup.out").read_text())

    def test_start_refuses_while_a_run_holds_the_lock(self):
        factory = Factory(self, {"01-a.md": task()}, {"01": [BUILT]})
        holder = subprocess.Popen(["/bin/sleep", "60"])
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        write_files(factory.queue, {"logs/run.pid": f"{holder.pid}\n"})
        starter = self.cli(factory, "start", stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        out, err = starter.communicate(timeout=10)
        self.assertEqual((starter.returncode, out), (1, ""))
        self.assertIn(str(holder.pid), err)
        self.assertFalse((factory.queue / "logs" / "nohup.out").exists())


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
    def test_an_unknown_or_mistyped_key_fails_at_start_and_names_the_key(self):
        for config, key in [({"sessions": 2}, "sessions"), ({"sessions_per_task": "2"}, "sessions_per_task")]:
            with self.subTest(key):
                factory = Factory(self, {"01-a.md": task()}, {"01": [BUILT]}, config)
                with redirect_stderr(io.StringIO()) as err:
                    factory.run()
                self.assertEqual(factory.code, 1)
                self.assertIn(key, err.getvalue())
                self.assertEqual(factory.sessions(), [])

    def test_a_relative_workspace_resolves_against_the_queue_folder(self):
        factory = Factory(self, {"01-a.md": task()}, {"01": [BUILT]})
        factory.write_config({"workspace": "../workspace", "keychain": ""})
        factory.run()
        self.assertEqual(factory.sessions()[0]["cwd"], str(factory.workspace))

    def test_the_default_workspace_is_the_git_top_level_else_the_queue_folder(self):
        factory = Factory(self, {"01-a.md": task()}, {"01": [BUILT]})
        factory.write_config({"keychain": ""})
        factory.run()
        self.assertEqual(factory.sessions()[0]["cwd"], str(factory.queue))

        factory = Factory(self, {"01-a.md": task()}, {"01": [BUILT]})
        factory.write_config({"keychain": ""})
        subprocess.run(["git", "init", "-q", str(factory.root)], check=True)
        factory.run()
        self.assertEqual(factory.sessions()[0]["cwd"], str(factory.root))


if __name__ == "__main__":
    unittest.main()
