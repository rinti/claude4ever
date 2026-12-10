import io
import unittest
from contextlib import redirect_stdout

from helpers import ROOT, c4e, task, temp_folder, write_files

PARITY_20 = (
    "00 to 18. Every journey ticket and 18 add to or change the export setting, so this one comes after them "
    "and the form covers the whole setting. No ticket depends on this one."
)


class QueueTest(unittest.TestCase):
    def queue(self, files):
        return c4e.read_queue(write_files(temp_folder(self), files))

    def test_tasks_come_in_natural_order_of_file_names(self):
        tasks = self.queue({name: task() for name in ["10-x.md", "08-y.md", "2-x.md", "07b-y.md", "07a-y.md"]})
        self.assertEqual([t.id for t in tasks], ["2", "07a", "07b", "08", "10"])

    def test_id_is_the_name_before_the_first_dash_or_the_whole_stem(self):
        tasks = self.queue({"07a-card-cancellation.md": task(), "hello.md": task()})
        self.assertEqual([t.id for t in tasks], ["07a", "hello"])

    def test_only_top_level_md_files_with_a_status_line_are_tasks(self):
        tasks = self.queue({
            "01-withdrawal.md": task(),
            "01-withdrawal-checklist.md": "# Checklist\n\n- [ ] walk it\n",
            "01-withdrawal.todo.md": task("in progress"),
            "README.md": "# Readme\n",
            "QUESTIONS.md": "# Questions\n",
            "notes.txt": task(),
            "sub/02-nested.md": task(),
        })
        self.assertEqual([t.path.name for t in tasks], ["01-withdrawal.md"])

    def test_states_are_prefixes_of_the_status_text(self):
        tasks = self.queue({
            "1-a.md": task("done (2026-11-21)."),
            "2-b.md": task("built, waiting for the product owner's walk (`2-b-checklist.md`)."),
            "3-c.md": task("blocked: 2 sessions ended with the task unbuilt"),
            "4-d.md": task("in progress."),
            "5-e.md": task("not started."),
        })
        self.assertEqual([t.state for t in tasks], ["done", "built", "blocked", "in progress", "not started"])

    def test_an_unknown_state_is_an_error_that_names_the_file(self):
        with self.assertRaises(c4e.QueueError) as raised:
            self.queue({"1-a.md": task(), "2-finished.md": task("finished")})
        self.assertIn("2-finished.md", str(raised.exception))

    def test_dependencies_in_the_journey_parity_forms(self):
        names = ["00-a", "01-b", "02-c", "03-d", "07a-e", "07b-f", "18-g", "19-h", "20-i", "21-j"]
        files = {f"{name}.md": task() for name in names}
        files["00-a.md"] = task(depends="nothing.")
        files["03-d.md"] = task(depends="00, 01 (P12 key and message), 02 (P3, P7).")
        files["19-h.md"] = task(depends="none")
        files["20-i.md"] = task(depends=PARITY_20)
        depends = {t.id: t.depends for t in self.queue(files)}
        self.assertEqual(depends["00"], ())
        self.assertEqual(depends["03"], ("00", "01", "02"))
        self.assertEqual(depends["19"], ())
        self.assertEqual(depends["20"], ("00", "01", "02", "03", "07a", "07b", "18"))
        self.assertEqual(depends["21"], ())

    def test_an_unknown_dependency_is_an_error_that_names_the_file(self):
        for line in ["00, 04 (P3).", "00 to 18."]:
            with self.subTest(line), self.assertRaises(c4e.QueueError) as raised:
                self.queue({"00-a.md": task(), "05-b.md": task(depends=line)})
            self.assertIn("05-b.md", str(raised.exception))

    def test_a_backwards_range_is_an_error_that_names_the_file(self):
        with self.assertRaises(c4e.QueueError) as raised:
            self.queue({"00-a.md": task(), "01-b.md": task(), "02-c.md": task(depends="01 to 00.")})
        self.assertIn("02-c.md", str(raised.exception))

    def test_two_files_with_one_id_are_an_error(self):
        with self.assertRaises(c4e.QueueError) as raised:
            self.queue({"01-a.md": task(), "01-b.md": task()})
        self.assertIn("01-b.md", str(raised.exception))

    def test_next_is_the_first_runnable_task_whose_dependencies_are_done_or_built(self):
        tasks = self.queue({
            "1-a.md": task("done"),
            "2-b.md": task("built"),
            "3-c.md": task("blocked: no login"),
            "4-d.md": task("not started", depends="1, 2"),
        })
        self.assertEqual(c4e.next_task(tasks).id, "4")

    def test_a_blocked_task_holds_back_its_dependents_but_not_independent_tasks(self):
        tasks = self.queue({
            "1-a.md": task("blocked: no login"),
            "2-b.md": task("in progress", depends="1"),
            "3-c.md": task("not started", depends="nothing."),
        })
        self.assertEqual(c4e.next_task(tasks).id, "3")

    def test_no_task_can_run(self):
        tasks = self.queue({"1-a.md": task("blocked: x"), "2-b.md": task(depends="1"), "3-c.md": task("built")})
        self.assertIsNone(c4e.next_task(tasks))

    def test_list_shows_ids_states_and_what_runnable_tasks_wait_on(self):
        folder = write_files(temp_folder(self), {
            "1-a.md": task("built"),
            "2-b.md": task("blocked: no login", depends="3"),
            "3-c.md": task("not started", depends="1, 2"),
            "15a-d.md": task("in progress", depends="1 to 3"),
        })
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(c4e.main(["list", str(folder)]), 0)
        self.assertEqual(out.getvalue().splitlines(), [
            "1    built",
            "2    blocked",
            "3    not started  waits on 2",
            "15a  in progress  waits on 2, 3",
        ])


class ExampleTest(unittest.TestCase):
    def test_the_example_is_a_queue_of_two_tasks_with_a_valid_config(self):
        example = ROOT / "example"
        self.assertEqual([(t.id, t.depends) for t in c4e.read_queue(example)], [("01", ()), ("02", ("01",))])
        self.assertEqual(c4e.load_config(example).workspace, str(example))


if __name__ == "__main__":
    unittest.main()
