import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from datetime import datetime
from unittest.mock import Mock, patch


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


posting = load("tweet_art")
records = load("save_tweet_record")


class PostingTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.log = Path(self.directory.name) / "render_log.json"
        self.log.write_text(json.dumps({
            "video_count": 117,
            "last_render": "2026-11-09T00:38:00+00:00",
            "last_tweeted": {"video": 116},
        }))

    def check(self, instant, *flags):
        clock = Mock()
        clock.now.side_effect = lambda tz: datetime.fromisoformat(instant).astimezone(tz)
        clock.fromisoformat = datetime.fromisoformat
        output = io.StringIO()
        with patch.object(posting, "JSON_PATH", str(self.log)), patch.object(
            posting, "datetime", clock
        ), patch("sys.argv", ["tweet_art", "--check-only", *flags]), contextlib.redirect_stdout(output):
            try:
                posting.main()
            except SystemExit as error:
                self.assertEqual(error.code, 0)
        return output.getvalue()

    def test_target_and_midnight_catchup(self):
        self.assertIn("Waiting", self.check("2026-11-09T17:59:00+01:00"))
        self.assertIn("eligible", self.check("2026-11-09T18:00:00+01:00"))
        self.assertIn("eligible", self.check("2026-11-10T00:30:00+01:00"))

    def test_expiration_even_when_forced(self):
        self.assertIn("24 hours old", self.check("2026-11-10T01:38:00+01:00", "--force"))

    def test_legacy_and_current_duplicate_records(self):
        for record in [117, {"video": 117}]:
            data = json.loads(self.log.read_text())
            data["last_tweeted"] = record
            self.log.write_text(json.dumps(data))
            self.assertIn("already tweeted", self.check("2026-11-09T18:00:00+01:00"))

    def test_replaced_render_does_not_replay_missing_piece(self):
        data = json.loads(self.log.read_text())
        data.update(video_count=118, last_render="2026-11-10T00:38:00+00:00")
        self.log.write_text(json.dumps(data))
        output = self.check("2026-11-10T04:00:00+01:00")
        self.assertIn("Piece #118", output)
        self.assertIn("Waiting", output)

    def test_record_retries_preserve_concurrent_render(self):
        receipt = {"video": 117, "tweet_id": "123"}
        latest = {"video_count": 118, "last_render": "new", "last_tweeted": {"video": 116}}
        previous_directory = os.getcwd()
        self.addCleanup(os.chdir, previous_directory)
        os.chdir(self.directory.name)

        def git(*args):
            if args[0] == "reset":
                self.log.write_text(json.dumps(latest))
            return ""

        with patch.object(records, "git", side_effect=git), patch.object(
            records.subprocess, "run", side_effect=[Mock(returncode=1), Mock(returncode=0)]
        ) as push, patch.object(records.time, "sleep"):
            records.save_record(receipt)
        saved = json.loads(self.log.read_text())
        self.assertEqual(push.call_count, 2)
        self.assertEqual(saved["video_count"], 118)
        self.assertEqual(saved["last_render"], "new")
        self.assertEqual(saved["last_tweeted"], receipt)

    def test_publish_retries_transient_http_rejection(self):
        class HttpError(Exception):
            def __init__(self, status_code, text=""):
                super().__init__(f"{status_code} error")
                self.response = Mock(status_code=status_code, text=text)

        api_v1 = Mock()
        api_v1.media_upload.side_effect = [
            Mock(media_id_string="m1"),
            Mock(media_id_string="m2"),
        ]
        client_v2 = Mock()
        client_v2.create_tweet.side_effect = [
            HttpError(403, '{"title":"Forbidden"}'),
            Mock(data={"id": "999"}),
        ]

        with patch.object(posting.time, "sleep"):
            response = posting.publish_tweet_with_retry(
                api_v1, client_v2, "preview.png", "hello"
            )
        self.assertEqual(response.data["id"], "999")
        self.assertEqual(client_v2.create_tweet.call_count, 2)
        self.assertEqual(api_v1.media_upload.call_count, 2)

    def test_publish_does_not_retry_duplicate_or_timeout(self):
        class HttpError(Exception):
            def __init__(self, status_code, text=""):
                super().__init__(f"{status_code} error")
                self.response = Mock(status_code=status_code, text=text)

        api_v1 = Mock()
        api_v1.media_upload.return_value = Mock(media_id_string="m1")

        client_dup = Mock()
        client_dup.create_tweet.side_effect = HttpError(
            403, '{"detail":"You are not allowed to create a Tweet with duplicate content."}'
        )
        with patch.object(posting.time, "sleep"), self.assertRaises(HttpError):
            posting.publish_tweet_with_retry(api_v1, client_dup, "preview.png", "hello")
        self.assertEqual(client_dup.create_tweet.call_count, 1)

        client_timeout = Mock()
        client_timeout.create_tweet.side_effect = TimeoutError("timed out")
        with patch.object(posting.time, "sleep"), self.assertRaises(TimeoutError):
            posting.publish_tweet_with_retry(api_v1, client_timeout, "preview.png", "hello")
        self.assertEqual(client_timeout.create_tweet.call_count, 1)

    def test_powershell_schedule_matches_python_schedule(self):
        ps_text = Path(__file__).with_name("check_x_post.ps1").read_text(encoding="utf-8")
        expected_hours = [hour for hour, _ in posting.TARGET_HOURS_SCHEDULE]
        expected_literal = "@(" + ", ".join(str(h) for h in expected_hours) + ")"
        self.assertIn(expected_literal, ps_text)


if __name__ == "__main__":
    unittest.main()
