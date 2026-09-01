import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "app"))
from sources import (  # noqa: E402
    AshbyAdapter,
    GreenhouseAdapter,
    LeverAdapter,
    SmartRecruitersAdapter,
    TelegramSourceAdapter,
    WorkableAdapter,
    detect_custom_type,
    normalize_ashby,
    normalize_greenhouse,
    normalize_lever,
    normalize_smartrecruiters,
    normalize_workable,
)


class SourceTests(unittest.TestCase):
    def test_detects_supported_urls(self):
        self.assertEqual(detect_custom_type("https://boards.greenhouse.io/acme"), "greenhouse")
        self.assertEqual(detect_custom_type("https://jobs.lever.co/acme"), "lever")
        self.assertEqual(detect_custom_type("https://jobs.ashbyhq.com/acme"), "ashby")
        self.assertEqual(detect_custom_type("https://apply.workable.com/acme"), "workable")
        self.assertEqual(detect_custom_type("https://jobs.smartrecruiters.com/acme"), "smartrecruiters")
        self.assertIsNone(detect_custom_type("https://example.com/jobs"))
        self.assertEqual(detect_custom_type("https://t.me/remote_jobs"), "telegram")

    def test_telegram_adapter_is_explicitly_blocked_without_mtproto(self):
        with self.assertRaisesRegex(RuntimeError, "MTProto credentials"):
            TelegramSourceAdapter().fetch("https://t.me/remote_jobs")

    def test_normalizes_required_fields(self):
        greenhouse = normalize_greenhouse({"id": 1, "title": "Project Manager", "absolute_url": "https://boards.greenhouse.io/acme/jobs/1", "location": {"name": "Remote"}, "content": "<p>Lead projects</p>"}, "acme")
        lever = normalize_lever({"id": "l1", "text": "Operations Manager", "hostedUrl": "https://jobs.lever.co/acme/l1", "categories": {"location": "Remote"}, "descriptionPlain": "Run operations"}, "acme")
        ashby = normalize_ashby({"jobId": "a1", "title": "Executive Assistant", "jobUrl": "https://jobs.ashbyhq.com/acme/a1", "location": "Remote", "descriptionHtml": "<p>Support a team</p>"}, "acme")
        workable = normalize_workable({"id": "w1", "shortcode": "w1", "title": "Project Manager", "location": {"city": "Remote"}, "description": "<p>Lead projects</p>"}, "acme")
        smartrecruiters = normalize_smartrecruiters({"id": "s1", "name": "Operations Manager", "location": {"city": "Remote"}, "jobAd": {"sections": {"jobDescription": {"text": "Run operations"}}}}, "acme")
        for job in (greenhouse, lever, ashby, workable, smartrecruiters):
            for field in ("external_id", "title", "company", "location", "description", "source_url", "source"):
                self.assertIn(field, job)
                self.assertIsNotNone(job[field])

    @patch("sources._get_json")
    def test_adapters_use_public_endpoints(self, get_json):
        get_json.side_effect = [{"jobs": []}, [], {"jobs": []}]
        self.assertEqual(GreenhouseAdapter().fetch("https://boards.greenhouse.io/acme"), [])
        self.assertEqual(LeverAdapter().fetch("https://jobs.lever.co/acme"), [])
        self.assertEqual(AshbyAdapter().fetch("https://jobs.ashbyhq.com/acme"), [])
        self.assertEqual(get_json.call_args_list[0].args[0], "https://boards-api.greenhouse.io/v1/boards/acme/jobs?content=true")
        self.assertEqual(get_json.call_args_list[1].args[0], "https://api.lever.co/v0/postings/acme?mode=json")
        self.assertEqual(get_json.call_args_list[2].args[0], "https://api.ashbyhq.com/posting-api/job-board/acme")

    @patch("sources._get_json")
    def test_workable_and_smartrecruiters_use_public_endpoints(self, get_json):
        get_json.side_effect = [{"jobs": []}, {"content": []}]
        self.assertEqual(WorkableAdapter().fetch("https://apply.workable.com/acme"), [])
        self.assertEqual(SmartRecruitersAdapter().fetch("https://jobs.smartrecruiters.com/acme"), [])
        self.assertEqual(get_json.call_args_list[0].args[0], "https://www.workable.com/api/accounts/acme?details=true")
        self.assertEqual(get_json.call_args_list[1].args[0], "https://api.smartrecruiters.com/v1/companies/acme/postings?limit=100")


if __name__ == "__main__":
    unittest.main()
