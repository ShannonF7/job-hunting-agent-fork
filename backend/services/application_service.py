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
