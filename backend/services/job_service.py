import hashlib
import json
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .matching_service import parse_job_description


TRACKING_QUERY_PREFIXES = ("utm_", "from", "source", "ref")


def normalize_url(url):
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("Job URL must be an absolute http(s) URL")
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not key.lower().startswith(TRACKING_QUERY_PREFIXES)
    ]
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, urlencode(query), ""))


def add_job(connection, payload):
    required = ("company", "title", "url", "jd_raw")
    missing = [field for field in required if not str(payload.get(field, "")).strip()]
    if missing:
        raise ValueError("Missing job fields: {}".format(", ".join(missing)))

    url = normalize_url(payload["url"])
    jd_raw = payload["jd_raw"].strip()
    job_id = "job_" + hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
    jd_hash = hashlib.sha256(jd_raw.encode("utf-8")).hexdigest()
    parsed = parse_job_description(jd_raw)
    parsed_json = json.dumps(parsed, ensure_ascii=False)

    connection.execute(
        """
        INSERT INTO jobs (id, company, title, location, url, source, status, jd_raw, parsed_json, jd_hash)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(url) DO UPDATE SET
            company = excluded.company,
            title = excluded.title,
            location = excluded.location,
            source = excluded.source,
            status = excluded.status,
            jd_raw = excluded.jd_raw,
            parsed_json = excluded.parsed_json,
            jd_hash = excluded.jd_hash,
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            job_id,
            payload["company"].strip(),
            payload["title"].strip(),
            payload.get("location"),
            url,
            payload.get("source", "manual"),
            payload.get("status", "active"),
            jd_raw,
            parsed_json,
            jd_hash,
        ),
    )
    connection.execute(
        "INSERT OR IGNORE INTO job_snapshots (job_id, jd_hash, jd_raw) VALUES (?, ?, ?)",
        (job_id, jd_hash, jd_raw),
    )
    connection.commit()
    return {"job_id": job_id, "url": url, "jd_hash": jd_hash, "parsed": parsed}


def get_job(connection, job_id):
    row = connection.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        raise ValueError("Job {!r} does not exist".format(job_id))
    job = dict(row)
    job["parsed"] = json.loads(job.pop("parsed_json"))
    return job
