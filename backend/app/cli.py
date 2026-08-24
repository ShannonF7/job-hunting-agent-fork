import argparse
import json
from pathlib import Path

from backend.db.database import connect, initialize
from backend.services.application_service import (
    create_application,
    summarize_applications,
    transition_application,
)
from backend.services.job_service import add_job, get_job
from backend.services.matching_service import score_job
from backend.services.profile_service import get_profile, import_profile


def _print(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def build_parser():
    parser = argparse.ArgumentParser(prog="job-hunt", description="Job Hunting Agent MVP CLI")
    parser.add_argument("--db", default="workspace/job-hunt.db", help="SQLite database path")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("init", help="Initialize the SQLite database")

    profile = commands.add_parser("profile-import", help="Import a verified candidate profile JSON")
    profile.add_argument("profile")
    profile.add_argument("--profile-id", default="default")

    job = commands.add_parser("job-add", help="Add or refresh a job from JSON")
    job.add_argument("job")

    score = commands.add_parser("job-score", help="Score a stored job against a candidate profile")
    score.add_argument("job_id")
    score.add_argument("--profile-id", default="default")

    application = commands.add_parser("application-create", help="Create a tracked application")
    application.add_argument("job_id")

    transition = commands.add_parser("application-transition", help="Record an application state change")
    transition.add_argument("application_id")
    transition.add_argument("state")
    transition.add_argument("--note", default="")
    transition.add_argument("--approved", action="store_true")

    commands.add_parser("summary", help="Show application counts by state")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    with connect(Path(args.db)) as connection:
        initialize(connection)

        if args.command == "init":
            _print({"database": str(Path(args.db).resolve()), "schema_version": 1})
        elif args.command == "profile-import":
            _print(import_profile(connection, Path(args.profile), args.profile_id))
        elif args.command == "job-add":
            payload = json.loads(Path(args.job).read_text(encoding="utf-8"))
            _print(add_job(connection, payload))
        elif args.command == "job-score":
            result = score_job(get_profile(connection, args.profile_id), get_job(connection, args.job_id))
            connection.execute(
                "INSERT INTO job_matches (job_id, profile_id, fit_score, score_json) VALUES (?, ?, ?, ?)",
                (args.job_id, args.profile_id, result["fit_score"], json.dumps(result, ensure_ascii=False)),
            )
            connection.commit()
            _print(result)
        elif args.command == "application-create":
            _print(create_application(connection, args.job_id))
        elif args.command == "application-transition":
            _print(
                transition_application(
                    connection,
                    args.application_id,
                    args.state,
                    note=args.note,
                    approval_granted=args.approved,
                )
            )
        elif args.command == "summary":
            _print(summarize_applications(connection))
    return 0
