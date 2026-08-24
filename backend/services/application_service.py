import uuid


STATES = {
    "DISCOVERED",
    "PARSED",
    "SCORED",
    "SHORTLISTED",
    "RESUME_READY",
    "QUEUED",
    "FILLING",
    "NEEDS_USER",
    "DRAFT_READY",
    "AWAITING_APPROVAL",
    "SUBMITTING",
    "SUBMITTED",
    "ASSESSMENT",
    "INTERVIEW",
    "OFFER",
    "REJECTED",
    "CLOSED",
    "SKIPPED",
    "FAILED",
    "WITHDRAWN",
}

NEXT_STATES = {
    "DISCOVERED": {"PARSED"},
    "PARSED": {"SCORED"},
    "SCORED": {"SHORTLISTED"},
    "SHORTLISTED": {"RESUME_READY"},
    "RESUME_READY": {"QUEUED"},
    "QUEUED": {"FILLING"},
    "FILLING": {"NEEDS_USER", "DRAFT_READY"},
    "NEEDS_USER": {"FILLING", "DRAFT_READY"},
    "DRAFT_READY": {"AWAITING_APPROVAL"},
    "AWAITING_APPROVAL": {"SUBMITTING"},
    "SUBMITTING": {"SUBMITTED", "FAILED"},
    "SUBMITTED": {"ASSESSMENT", "INTERVIEW", "REJECTED"},
    "ASSESSMENT": {"INTERVIEW", "REJECTED"},
    "INTERVIEW": {"OFFER", "REJECTED"},
}

TERMINAL_OR_ESCAPE_STATES = {"REJECTED", "CLOSED", "SKIPPED", "FAILED", "WITHDRAWN", "OFFER"}

QUEUE_STATUS = {
    "QUEUED": "pending",
    "FILLING": "in_progress",
    "NEEDS_USER": "needs_user",
    "DRAFT_READY": "draft_saved",
    "AWAITING_APPROVAL": "draft_saved",
    "SUBMITTING": "in_progress",
    "SUBMITTED": "submitted",
    "SKIPPED": "skipped",
    "FAILED": "failed",
}


def create_application(connection, job_id):
    if connection.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone() is None:
        raise ValueError("Job {!r} does not exist".format(job_id))
    existing = connection.execute("SELECT id, state FROM applications WHERE job_id = ?", (job_id,)).fetchone()
    if existing is not None:
        return {"application_id": existing["id"], "job_id": job_id, "state": existing["state"], "created": False}
    application_id = "app_" + uuid.uuid4().hex[:12]
    connection.execute("INSERT INTO applications (id, job_id, state) VALUES (?, ?, 'DISCOVERED')", (application_id, job_id))
    connection.execute(
        "INSERT INTO application_events (application_id, from_state, to_state, note) VALUES (?, NULL, 'DISCOVERED', ?)",
        (application_id, "Application tracking started"),
    )
    connection.commit()
    return {"application_id": application_id, "job_id": job_id, "state": "DISCOVERED", "created": True}


def get_application(connection, application_id):
    row = connection.execute("SELECT * FROM applications WHERE id = ?", (application_id,)).fetchone()
    if row is None:
        raise ValueError("Application {!r} does not exist".format(application_id))
    return dict(row)


def attach_resume_version(connection, application_id, resume_version_id):
    application = get_application(connection, application_id)
    resume = connection.execute(
        "SELECT job_id FROM resume_versions WHERE id = ?", (resume_version_id,)
    ).fetchone()
    if resume is None:
        raise ValueError("Resume version {!r} does not exist".format(resume_version_id))
    if resume["job_id"] != application["job_id"]:
        raise ValueError("Resume version belongs to a different job")
    connection.execute(
        "UPDATE applications SET resume_version_id = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        (resume_version_id, application_id),
    )
    connection.commit()


def transition_application(connection, application_id, to_state, note="", approval_granted=False):
    to_state = to_state.upper()
    if to_state not in STATES:
        raise ValueError("Unknown application state {!r}".format(to_state))
    row = connection.execute("SELECT state, submission_approved FROM applications WHERE id = ?", (application_id,)).fetchone()
    if row is None:
        raise ValueError("Application {!r} does not exist".format(application_id))
    from_state = row["state"]
    allowed = set(NEXT_STATES.get(from_state, set()))
    if from_state not in TERMINAL_OR_ESCAPE_STATES:
        allowed.update({"CLOSED", "SKIPPED", "FAILED", "WITHDRAWN"})
    if to_state not in allowed:
        raise ValueError("Invalid transition {} -> {}".format(from_state, to_state))
    if to_state == "SUBMITTING" and not approval_granted:
        raise PermissionError("Immediate user approval is required before SUBMITTING")

    approved = int(bool(row["submission_approved"] or (to_state == "SUBMITTING" and approval_granted)))
    connection.execute(
        "UPDATE applications SET state = ?, submission_approved = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        (to_state, approved, application_id),
    )
    connection.execute(
        "INSERT INTO application_events (application_id, from_state, to_state, note) VALUES (?, ?, ?, ?)",
        (application_id, from_state, to_state, note),
    )
    connection.commit()
    return {"application_id": application_id, "from_state": from_state, "state": to_state, "submission_approved": bool(approved)}


def summarize_applications(connection):
    rows = connection.execute("SELECT state, COUNT(*) AS count FROM applications GROUP BY state ORDER BY state").fetchall()
    return {row["state"]: row["count"] for row in rows}


def build_application_queue(connection, default_profile="candidate-profile.json"):
    states = tuple(QUEUE_STATUS)
    placeholders = ",".join("?" for _ in states)
    rows = connection.execute(
        """
        SELECT
            a.id,
            a.state,
            a.submission_approved,
            j.company,
            j.title,
            j.url,
            rv.base_resume_id,
            rv.file_path,
            (SELECT fit_score FROM job_matches WHERE job_id = j.id ORDER BY id DESC LIMIT 1) AS fit_score,
            (SELECT COUNT(*) FROM application_events WHERE application_id = a.id AND to_state = 'FILLING') AS attempts
        FROM applications AS a
        JOIN jobs AS j ON j.id = a.job_id
        JOIN resume_versions AS rv ON rv.id = a.resume_version_id
        WHERE a.state IN ({})
        ORDER BY fit_score DESC, a.created_at ASC
        """.format(placeholders),
        states,
    ).fetchall()
    applications = []
    for priority, row in enumerate(rows, start=1):
        applications.append(
            {
                "id": row["id"],
                "company": row["company"],
                "role": row["title"],
                "url": row["url"],
                "status": QUEUE_STATUS[row["state"]],
                "priority": priority,
                "resume_variant": row["base_resume_id"],
                "resume_path": row["file_path"],
                "portfolio_items": [],
                "attempts": row["attempts"],
                "last_checked_at": None,
                "draft_verified": row["state"] in {"DRAFT_READY", "AWAITING_APPROVAL", "SUBMITTING", "SUBMITTED"},
                "submission_confirmed": bool(row["submission_approved"]),
                "fit_score": row["fit_score"],
                "notes": ["application_state: {}".format(row["state"])],
            }
        )
    return {
        "schema_version": 1,
        "mode": "verified_draft",
        "default_profile": default_profile,
        "applications": applications,
    }
