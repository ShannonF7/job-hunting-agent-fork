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


def _validate_transition_path(current_state, transitions):
    simulated = current_state
    for to_state, approval_granted in transitions:
        allowed = set(NEXT_STATES.get(simulated, set()))
        if simulated not in TERMINAL_OR_ESCAPE_STATES:
            allowed.update({"CLOSED", "SKIPPED", "FAILED", "WITHDRAWN"})
        if to_state not in allowed:
            raise ValueError("Invalid queue transition {} -> {}".format(simulated, to_state))
        if to_state == "SUBMITTING" and not approval_granted:
            raise PermissionError("Immediate user approval is required before SUBMITTING")
        simulated = to_state


def _queue_transition_plan(current_state, submission_approved, item, approval_granted=False):
    status = item.get("status")
    draft_verified = item.get("draft_verified")
    submission_confirmed = item.get("submission_confirmed")
    if not isinstance(draft_verified, bool) or not isinstance(submission_confirmed, bool):
        raise ValueError("draft_verified and submission_confirmed must be booleans")
    if status in {"pending", "needs_user", "draft_saved", "skipped"} and submission_confirmed:
        raise PermissionError("Submission confirmation cannot be stored before a submit action")

    if status == "pending":
        transitions = [] if current_state == "QUEUED" else [("QUEUED", False)]
    elif status == "in_progress" and submission_confirmed:
        if not draft_verified:
            raise ValueError("A submit attempt requires a verified draft")
        if current_state == "SUBMITTING" and submission_approved:
            transitions = []
        else:
            if not approval_granted:
                raise PermissionError("Explicit CLI approval is required for this submit attempt")
            transitions = [("SUBMITTING", True)]
    elif status == "in_progress":
        if current_state == "QUEUED":
            transitions = [("FILLING", False)]
        elif current_state == "NEEDS_USER":
            transitions = [("FILLING", False)]
        else:
            transitions = [] if current_state == "FILLING" else [("FILLING", False)]
    elif status == "needs_user":
        if current_state == "QUEUED":
            transitions = [("FILLING", False), ("NEEDS_USER", False)]
        else:
            transitions = [] if current_state == "NEEDS_USER" else [("NEEDS_USER", False)]
    elif status == "draft_saved":
        if not draft_verified:
            raise ValueError("draft_saved requires draft_verified=true")
        paths = {
            "QUEUED": [("FILLING", False), ("DRAFT_READY", False), ("AWAITING_APPROVAL", False)],
            "FILLING": [("DRAFT_READY", False), ("AWAITING_APPROVAL", False)],
            "NEEDS_USER": [("DRAFT_READY", False), ("AWAITING_APPROVAL", False)],
            "DRAFT_READY": [("AWAITING_APPROVAL", False)],
            "AWAITING_APPROVAL": [],
        }
        if current_state not in paths:
            raise ValueError("Cannot import draft_saved from {}".format(current_state))
        transitions = paths[current_state]
    elif status == "submitted":
        if not draft_verified or not submission_confirmed:
            raise PermissionError("submitted requires a verified draft and immediate confirmation")
        if current_state == "AWAITING_APPROVAL":
            if not approval_granted:
                raise PermissionError("Explicit CLI approval is required for this submission")
            transitions = [("SUBMITTING", True), ("SUBMITTED", False)]
        elif current_state == "SUBMITTING":
            if not submission_approved:
                raise PermissionError("Database has no approval for the active submit attempt")
            transitions = [("SUBMITTED", False)]
        elif current_state == "SUBMITTED":
            transitions = []
        else:
            raise ValueError("Cannot import submitted from {}".format(current_state))
    elif status in {"skipped", "failed"}:
        target = status.upper()
        transitions = [] if current_state == target else [(target, False)]
    else:
        raise ValueError("Unknown queue status {!r}".format(status))

    _validate_transition_path(current_state, transitions)
    return transitions


def sync_application_queue(connection, queue, approved_application_ids=None):
    if queue.get("schema_version") != 1 or queue.get("mode") != "verified_draft":
        raise ValueError("Unsupported application queue schema or mode")
    items = queue.get("applications")
    if not isinstance(items, list):
        raise ValueError("Queue applications must be a list")

    approved_application_ids = set(approved_application_ids or ())
    plans = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Each queue application must be an object")
        application_id = item.get("id")
        if not application_id or application_id in seen:
            raise ValueError("Queue application IDs must be present and unique")
        seen.add(application_id)
        row = connection.execute(
            """
            SELECT a.state, a.submission_approved, j.company, j.title, j.url
            FROM applications AS a
            JOIN jobs AS j ON j.id = a.job_id
            WHERE a.id = ?
            """,
            (application_id,),
        ).fetchone()
        if row is None:
            raise ValueError("Unknown application {!r}".format(application_id))
        expected = (row["company"], row["title"], row["url"])
        received = (item.get("company"), item.get("role"), item.get("url"))
        if received != expected:
            raise ValueError("Queue identity mismatch for {}".format(application_id))
        is_submit_report = item.get("status") == "submitted" or (
            item.get("status") == "in_progress" and item.get("submission_confirmed") is True
        )
        if application_id in approved_application_ids and not is_submit_report:
            raise ValueError("Submission approval does not match a submit report for {}".format(application_id))
        transitions = _queue_transition_plan(
            row["state"],
            bool(row["submission_approved"]),
            item,
            approval_granted=application_id in approved_application_ids,
        )
        note_values = item.get("notes", [])
        if not isinstance(note_values, list):
            raise ValueError("Queue notes must be a list")
        note = "Queue sync status={}; {}".format(
            item.get("status"), " | ".join(str(value) for value in note_values)
        )[:500]
        plans.append((application_id, transitions, note))

    unknown_approvals = approved_application_ids - seen
    if unknown_approvals:
        raise ValueError("Submission approval IDs are not present in the queue: {}".format(
            ", ".join(sorted(unknown_approvals))
        ))

    results = []
    for application_id, transitions, note in plans:
        for to_state, approval_granted in transitions:
            transition_application(
                connection,
                application_id,
                to_state,
                note=note,
                approval_granted=approval_granted,
            )
        results.append(
            {
                "application_id": application_id,
                "state": get_application(connection, application_id)["state"],
                "updated": bool(transitions),
            }
        )
    return {
        "updated": sum(1 for result in results if result["updated"]),
        "unchanged": sum(1 for result in results if not result["updated"]),
        "applications": results,
    }
