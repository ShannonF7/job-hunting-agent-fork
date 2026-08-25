import json
import tempfile
import unittest
from pathlib import Path

from backend.db.database import connect, initialize
from backend.services.application_service import (
    build_application_queue,
    create_application,
    get_application,
    sync_application_queue,
    transition_application,
)
from backend.services.job_service import add_job, get_job, normalize_url
from backend.services.matching_service import score_job
from backend.services.profile_service import get_profile, import_profile
from backend.services.resume_service import select_resume
from backend.services.workflow_service import prepare_application


PROFILE = {
    "identity": {"name": "示例候选人"},
    "application_preferences": {"target_roles": ["Agent 工程师"], "locations": ["北京"]},
    "education": [{"degree": "硕士"}],
    "experience": [{"duration_years": 1}],
    "skills": ["Python", "FastAPI", "LangChain", "RAG"],
    "projects": [{"name": "Agent Runtime", "details": "使用 Python、FastAPI、RAG 和向量检索"}],
    "resumes": [],
    "source_ledger": [
        {"id": "skill-python", "category": "skill", "value": "Python FastAPI RAG", "source": "resume.pdf", "verified": True, "confidence": 1.0}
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
        agent_resume = Path(self.temp_dir.name) / "resume-agent.pdf"
        backend_resume = Path(self.temp_dir.name) / "resume-backend.pdf"
        agent_resume.write_bytes(b"%PDF-agent")
        backend_resume.write_bytes(b"%PDF-backend")
        profile = json.loads(json.dumps(PROFILE, ensure_ascii=False))
        profile["resumes"] = [
            {
                "id": "resume-agent",
                "file_path": str(agent_resume),
                "target_roles": ["Agent 工程师"],
                "skills": ["Agent", "Python", "FastAPI", "RAG", "LangChain"],
                "evidence_ids": ["skill-python"],
                "verified": True,
            },
            {
                "id": "resume-backend",
                "file_path": str(backend_resume),
                "target_roles": ["Python 后端工程师"],
                "skills": ["Python", "Django", "MySQL"],
                "verified": True,
            },
        ]
        profile_path.write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")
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

    def test_resume_selector_picks_role_specific_variant(self):
        selection = select_resume(get_profile(self.connection), get_job(self.connection, self.job_result["job_id"]))
        self.assertEqual("resume-agent", selection["resume_id"])
        self.assertGreater(selection["selection_score"], 80)

    def test_resume_selector_rejects_unverified_evidence_reference(self):
        profile = get_profile(self.connection)
        profile["resumes"][0]["evidence_ids"] = ["missing-evidence"]
        with self.assertRaises(ValueError):
            select_resume(profile, get_job(self.connection, self.job_result["job_id"]))

    def test_prepare_application_stops_below_threshold(self):
        result = prepare_application(self.connection, self.job_result["job_id"], min_fit_score=99)
        self.assertFalse(result["recommended"])
        self.assertEqual("SCORED", result["state"])
        self.assertEqual([], build_application_queue(self.connection)["applications"])

    def test_prepare_application_selects_resume_and_exports_queue(self):
        result = prepare_application(self.connection, self.job_result["job_id"], min_fit_score=70)
        self.assertTrue(result["recommended"])
        self.assertEqual("QUEUED", result["state"])
        self.assertEqual("resume-agent", result["resume"]["resume_id"])
        queue = build_application_queue(self.connection, "workspace/candidate-profile.json")
        self.assertEqual(1, len(queue["applications"]))
        self.assertEqual("pending", queue["applications"][0]["status"])
        self.assertEqual("resume-agent", queue["applications"][0]["resume_variant"])
        self.assertFalse(queue["applications"][0]["submission_confirmed"])

    def test_queue_sync_imports_verified_draft(self):
        prepare_application(self.connection, self.job_result["job_id"], min_fit_score=70)
        queue = build_application_queue(self.connection)
        queue["applications"][0].update({"status": "draft_saved", "draft_verified": True})

        result = sync_application_queue(self.connection, queue)

        self.assertEqual(1, result["updated"])
        self.assertEqual("AWAITING_APPROVAL", result["applications"][0]["state"])

    def test_queue_sync_rejects_forged_submission_without_explicit_approval(self):
        prepared = prepare_application(self.connection, self.job_result["job_id"], min_fit_score=70)
        queue = build_application_queue(self.connection)
        queue["applications"][0].update({"status": "draft_saved", "draft_verified": True})
        sync_application_queue(self.connection, queue)
        queue["applications"][0].update({"status": "submitted", "submission_confirmed": True})

        with self.assertRaises(PermissionError):
            sync_application_queue(self.connection, queue)

        application = get_application(self.connection, prepared["application_id"])
        self.assertEqual("AWAITING_APPROVAL", application["state"])
        self.assertFalse(application["submission_approved"])

    def test_queue_sync_imports_explicitly_approved_submission(self):
        prepared = prepare_application(self.connection, self.job_result["job_id"], min_fit_score=70)
        queue = build_application_queue(self.connection)
        queue["applications"][0].update({"status": "draft_saved", "draft_verified": True})
        sync_application_queue(self.connection, queue)
        queue["applications"][0].update({"status": "submitted", "submission_confirmed": True})

        result = sync_application_queue(self.connection, queue, [prepared["application_id"]])

        application = get_application(self.connection, prepared["application_id"])
        self.assertEqual("SUBMITTED", result["applications"][0]["state"])
        self.assertEqual("SUBMITTED", application["state"])
        self.assertTrue(application["submission_approved"])

    def test_queue_sync_rejects_identity_mismatch_without_state_change(self):
        prepared = prepare_application(self.connection, self.job_result["job_id"], min_fit_score=70)
        queue = build_application_queue(self.connection)
        queue["applications"][0].update(
            {"company": "伪造公司", "status": "draft_saved", "draft_verified": True}
        )

        with self.assertRaises(ValueError):
            sync_application_queue(self.connection, queue)

        self.assertEqual("QUEUED", get_application(self.connection, prepared["application_id"])["state"])


if __name__ == "__main__":
    unittest.main()
