import json
import tempfile
import unittest
from pathlib import Path

from backend.db.database import connect, initialize
from backend.services.application_service import create_application, transition_application
from backend.services.job_service import add_job, get_job, normalize_url
from backend.services.matching_service import score_job
from backend.services.profile_service import get_profile, import_profile


PROFILE = {
    "identity": {"name": "示例候选人"},
    "application_preferences": {"target_roles": ["Agent 工程师"], "locations": ["北京"]},
    "education": [{"degree": "硕士"}],
    "experience": [{"duration_years": 1}],
    "skills": ["Python", "FastAPI", "LangChain", "RAG"],
    "projects": [{"name": "Agent Runtime", "details": "使用 Python、FastAPI、RAG 和向量检索"}],
    "source_ledger": [
        {"category": "skill", "value": "Python FastAPI RAG", "source": "resume.pdf", "verified": True, "confidence": 1.0}
    ],
}

JOB = {
    "company": "示例科技",
    "title": "Agent 工程师",
    "location": "北京",
    "url": "https://careers.example.com/jobs/123?utm_source=test",
    "jd_raw": """校招岗位，本科及以上。\n负责基于 Python、FastAPI 和 LangGraph 开发 RAG Agent。\nKubernetes 经验优先。""",
}


class MvpTestCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.connection = connect(Path(self.temp_dir.name) / "test.db")
        self.addCleanup(self.connection.close)
        initialize(self.connection)

        profile_path = Path(self.temp_dir.name) / "profile.json"
        profile_path.write_text(json.dumps(PROFILE, ensure_ascii=False), encoding="utf-8")
        import_profile(self.connection, profile_path)
        self.job_result = add_job(self.connection, JOB)

    def test_job_url_is_normalized_and_snapshot_is_deduplicated(self):
        self.assertEqual("https://careers.example.com/jobs/123", normalize_url(JOB["url"]))
        add_job(self.connection, dict(JOB))
        count = self.connection.execute("SELECT COUNT(*) FROM job_snapshots").fetchone()[0]
        self.assertEqual(1, count)

    def test_match_is_transparent_and_evidence_grounded(self):
        result = score_job(get_profile(self.connection), get_job(self.connection, self.job_result["job_id"]))
        self.assertGreater(result["fit_score"], 70)
        self.assertIn("Python", result["matched"])
        self.assertIn("LangGraph", result["partial"])
        self.assertIn("Kubernetes", result["missing"])
        self.assertGreater(result["components"]["resume_evidence"], 0)

    def test_submission_requires_immediate_approval(self):
        application = create_application(self.connection, self.job_result["job_id"])
        application_id = application["application_id"]
        for state in ("PARSED", "SCORED", "SHORTLISTED", "RESUME_READY", "QUEUED", "FILLING", "DRAFT_READY", "AWAITING_APPROVAL"):
            transition_application(self.connection, application_id, state)
        with self.assertRaises(PermissionError):
            transition_application(self.connection, application_id, "SUBMITTING")
        result = transition_application(self.connection, application_id, "SUBMITTING", approval_granted=True)
        self.assertTrue(result["submission_approved"])

    def test_invalid_state_jump_is_rejected(self):
        application = create_application(self.connection, self.job_result["job_id"])
        with self.assertRaises(ValueError):
            transition_application(self.connection, application["application_id"], "SUBMITTED")

    def test_application_creation_is_idempotent_per_job(self):
        first = create_application(self.connection, self.job_result["job_id"])
        second = create_application(self.connection, self.job_result["job_id"])
        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertEqual(first["application_id"], second["application_id"])


if __name__ == "__main__":
    unittest.main()
