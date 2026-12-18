import json
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from helpers import c4e, temp_folder

SPEND_LIMIT = Path(__file__).with_name("spend-limit.jsonl")
STOCKHOLM = ZoneInfo("Europe/Stockholm")
UTC = ZoneInfo("UTC")


def line(**fields):
    return json.dumps(fields, separators=(",", ":"))


def refused(window, resets):
    """A rate_limit_event as Claude Code writes it when a limit refuses a request."""
    info = {"status": "rejected", "resetsAt": int(resets.timestamp()), "rateLimitType": window, "overageStatus": "rejected"}
    return line(type="rate_limit_event", rate_limit_info=info)


def result(**fields):
    return line(**{"type": "result", "subtype": "success", "is_error": False, "result": "Done."} | fields)


class OutcomeTest(unittest.TestCase):
    def outcome(self, *lines, unread_wait=1800, now=None):
        log = temp_folder(self) / "01-1.jsonl"
        log.write_text("".join(f"{text}\n" for text in lines), encoding="utf-8")
        return c4e.read_outcome(log, unread_wait, now)

    def test_the_real_spend_limit_line_is_a_limit_until_its_reset_plus_two_minutes(self):
        now = datetime(2026, 12, 10, 8, 1, 13, tzinfo=STOCKHOLM)
        outcome = c4e.read_outcome(SPEND_LIMIT, 1800, now)
        self.assertEqual(outcome, c4e.Limit((18 * 60 + 47) + 120))

    def test_a_limit_text_that_resets_is_a_limit_without_api_error(self):
        now = datetime(2026, 12, 10, 14, 0, tzinfo=UTC)
        text = "You've hit your limit · resets 3pm (UTC)"
        self.assertEqual(self.outcome(result(is_error=True, result=text), now=now), c4e.Limit(3600 + 120))

    def test_a_limit_with_no_reset_time_waits_the_unread_wait(self):
        outcome = self.outcome(result(is_error=True, api_error="usage_limit_reached", result="Limit."), unread_wait=777)
        self.assertEqual(outcome, c4e.Limit(777))

    def test_reset_times(self):
        cases = [
            ("resets 8:20am (Europe/Stockholm)", datetime(2026, 12, 10, 7, 0, tzinfo=STOCKHOLM), 80 * 60),
            ("resets 9am (UTC)", datetime(2026, 12, 10, 10, 0, tzinfo=UTC), 23 * 3600),
            ("resets 12am (UTC)", datetime(2026, 12, 10, 23, 0, tzinfo=UTC), 3600),
            ("resets 12pm (UTC)", datetime(2026, 12, 10, 11, 0, tzinfo=UTC), 3600),
            ("resets 1:30pm (UTC)", datetime(2026, 12, 10, 11, 0, tzinfo=UTC), 2.5 * 3600),
            ("resets Dec 13, 3am (UTC)", datetime(2026, 12, 10, 8, 0, tzinfo=UTC), 2 * 86400 + 19 * 3600),
            ("resets Jan 2 at 1am (UTC)", datetime(2026, 12, 31, 23, 0, tzinfo=UTC), 26 * 3600),
        ]
        for text, now, seconds in cases:
            with self.subTest(text):
                outcome = self.outcome(result(is_error=True, api_error="usage_limit_reached", result=text), now=now)
                self.assertEqual(outcome, c4e.Limit(int(seconds) + 120))

    def test_a_dated_reset_earlier_today_waits_a_minute(self):
        now = datetime(2026, 12, 10, 8, 0, tzinfo=UTC)
        outcome = self.outcome(result(api_error="usage_limit_reached", result="resets Dec 10, 3am (UTC)"), now=now)
        self.assertEqual(outcome, c4e.Limit(60))

    def test_a_weekly_limit_waits_until_the_reset_its_log_reports(self):
        # The message names a weekday the text parser cannot place; the refused request's event gives the time.
        now = datetime(2026, 12, 18, 19, 30, tzinfo=STOCKHOLM)
        wednesday = datetime(2026, 12, 23, 21, 0, tzinfo=STOCKHOLM)
        text = "You've hit your individual spend limit · your weekly limit resets Wed 9pm (Europe/Stockholm)"
        outcome = self.outcome(
            refused("seven_day", wednesday), result(is_error=True, api_error="usage_limit_reached", result=text), now=now
        )
        self.assertEqual(outcome, c4e.Limit(int((wednesday - now).total_seconds()) + 120))

    def test_with_two_limits_refusing_it_waits_for_the_later_reset(self):
        now = datetime(2026, 12, 18, 10, 0, tzinfo=STOCKHOLM)
        noon = datetime(2026, 12, 18, 12, 0, tzinfo=STOCKHOLM)
        wednesday = datetime(2026, 12, 23, 21, 0, tzinfo=STOCKHOLM)
        text = "You've hit your individual spend limit · your 5-hour limit resets 12pm (Europe/Stockholm)"
        outcome = self.outcome(
            refused("seven_day", wednesday),
            refused("five_hour", noon),
            result(is_error=True, api_error="usage_limit_reached", result=text),
            now=now,
        )
        self.assertEqual(outcome, c4e.Limit(int((wednesday - now).total_seconds()) + 120))

    def test_a_refusal_whose_reset_has_passed_leaves_the_wait_to_the_message(self):
        now = datetime(2026, 12, 10, 14, 0, tzinfo=UTC)
        outcome = self.outcome(
            refused("five_hour", datetime(2026, 12, 10, 9, 0, tzinfo=UTC)),
            result(is_error=True, api_error="usage_limit_reached", result="resets 3pm (UTC)"),
            now=now,
        )
        self.assertEqual(outcome, c4e.Limit(3600 + 120))

    def test_a_warning_event_sets_no_wait(self):
        now = datetime(2026, 12, 10, 14, 0, tzinfo=UTC)
        warning = line(
            type="rate_limit_event",
            rate_limit_info={"status": "allowed_warning", "resetsAt": int(datetime(2026, 12, 15, tzinfo=UTC).timestamp())},
        )
        outcome = self.outcome(warning, result(is_error=True, api_error="usage_limit_reached", result="resets 3pm (UTC)"), now=now)
        self.assertEqual(outcome, c4e.Limit(3600 + 120))

    def test_a_log_with_no_result_is_an_error(self):
        self.assertIsInstance(self.outcome(line(type="system", subtype="init")), c4e.Error)
        self.assertIsInstance(c4e.read_outcome(temp_folder(self) / "missing.jsonl", 1800), c4e.Error)

    def test_an_error_result_is_an_error(self):
        self.assertIsInstance(self.outcome(result(is_error=True, result="API Error: 401")), c4e.Error)
        self.assertIsInstance(self.outcome(result(subtype="error_max_turns")), c4e.Error)

    def test_a_successful_result_is_ok(self):
        self.assertEqual(self.outcome(line(type="system", subtype="init"), result()), c4e.Ok())

    def test_the_last_result_line_counts(self):
        self.assertEqual(self.outcome(result(is_error=True), result()), c4e.Ok())
        self.assertIsInstance(self.outcome(result(), result(is_error=True)), c4e.Error)

    def test_a_cut_off_last_line_does_not_hide_the_result_before_it(self):
        self.assertEqual(self.outcome(result(), '{"type":"result","subtype":"succ'), c4e.Ok())


if __name__ == "__main__":
    unittest.main()
