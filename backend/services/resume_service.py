import hashlib
import json
import re
from pathlib import Path

from .matching_service import extract_skills


def _all_text(value):
    if isinstance(value, dict):
        return " ".join(_all_text(item) for item in value.values())
    if isinstance(value, list):
        return " ".join(_all_text(item) for item in value)
    return "" if value is None else str(value)


def _normalize_role(value):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", str(value).lower())


def _role_score(target_roles, job_title):
    if not target_roles:
        return 50.0
    normalized_title = _normalize_role(job_title)
    return 100.0 if any(
        normalized and (normalized in normalized_title or normalized_title in normalized)
        for normalized in (_normalize_role(role) for role in target_roles)
    ) else 0.0


def select_resume(profile, job, require_existing=True):
    variants = profile.get("resumes", [])
    if not variants:
        raise ValueError("Candidate profile does not define any base resumes")

    verified_evidence_ids = {
        str(item.get("id"))
        for item in profile.get("source_ledger", [])
        if isinstance(item, dict) and item.get("id") and item.get("verified")
    }
    job_skills = set(job["parsed"].get("skills", []))
    ranked = []
    missing_files = []
    for variant in variants:
        resume_id = str(variant.get("id", "")).strip()
        file_path = str(variant.get("file_path", "")).strip()
        if not resume_id or not file_path:
            raise ValueError("Every resume requires id and file_path")
        if not variant.get("verified", False):
            continue
        evidence_ids = {str(value) for value in variant.get("evidence_ids", [])}
        unknown_evidence = evidence_ids - verified_evidence_ids
        if unknown_evidence:
            raise ValueError(
                "Resume {} references unverified evidence: {}".format(
                    resume_id, ", ".join(sorted(unknown_evidence))
                )
            )
        if require_existing and not Path(file_path).is_file():
            missing_files.append(file_path)
            continue

        resume_skills = set(extract_skills(_all_text(variant.get("skills", []))))
        matched_skills = job_skills.intersection(resume_skills)
        skill_score = 50.0 if not job_skills else 100.0 * len(matched_skills) / len(job_skills)
        role_score = _role_score(variant.get("target_roles", []), job["title"])
        selection_score = 0.60 * role_score + 0.40 * skill_score
        ranked.append(
            {
                "resume_id": resume_id,
                "resume_name": variant.get("name") or resume_id,
                "file_path": file_path,
                "selection_score": round(selection_score, 2),
                "components": {"role_match": round(role_score, 2), "skill_match": round(skill_score, 2)},
                "matched_skills": sorted(matched_skills),
                "evidence_ids": sorted(evidence_ids),
            }
        )

    if not ranked:
        if missing_files:
            raise FileNotFoundError("No verified resume file exists: {}".format(", ".join(sorted(missing_files))))
        raise ValueError("Candidate profile has no verified base resume")
    return sorted(ranked, key=lambda item: (-item["selection_score"], item["resume_id"]))[0]


def persist_resume_selection(connection, profile_id, job_id, selection):
    seed = "|".join((profile_id, job_id, selection["resume_id"], selection["file_path"]))
    version_id = "rv_" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:12]
    connection.execute(
        """
        INSERT INTO resume_versions (id, profile_id, base_resume_id, job_id, file_path, evidence_json)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            file_path = excluded.file_path,
            evidence_json = excluded.evidence_json
        """,
        (
            version_id,
            profile_id,
            selection["resume_id"],
            job_id,
            selection["file_path"],
            json.dumps(selection.get("evidence_ids", []), ensure_ascii=False),
        ),
    )
    connection.commit()
    return version_id
