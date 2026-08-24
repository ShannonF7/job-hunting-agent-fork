from .application_service import attach_resume_version, create_application, get_application, transition_application
from .job_service import get_job
from .matching_service import save_job_match, score_job
from .profile_service import get_profile
from .resume_service import persist_resume_selection, select_resume


PREPARATION_STATES = ("DISCOVERED", "PARSED", "SCORED", "SHORTLISTED", "RESUME_READY", "QUEUED")


def _advance_preparation(connection, application_id, target_state):
    current = get_application(connection, application_id)["state"]
    if current not in PREPARATION_STATES:
        raise ValueError("Application {} is already past preparation at {}".format(application_id, current))
    current_index = PREPARATION_STATES.index(current)
    target_index = PREPARATION_STATES.index(target_state)
    for state in PREPARATION_STATES[current_index + 1 : target_index + 1]:
        transition_application(connection, application_id, state, note="Automated preparation checkpoint")


def prepare_application(connection, job_id, profile_id="default", min_fit_score=70.0):
    profile = get_profile(connection, profile_id)
    job = get_job(connection, job_id)
    match = score_job(profile, job)
    save_job_match(connection, profile_id, match)

    application = create_application(connection, job_id)
    application_id = application["application_id"]
    _advance_preparation(connection, application_id, "SCORED")
    if match["fit_score"] < min_fit_score:
        return {
            "application_id": application_id,
            "state": "SCORED",
            "recommended": False,
            "fit_score": match["fit_score"],
            "minimum_fit_score": min_fit_score,
            "resume": None,
        }

    selection = select_resume(profile, job)
    version_id = persist_resume_selection(connection, profile_id, job_id, selection)
    attach_resume_version(connection, application_id, version_id)
    _advance_preparation(connection, application_id, "QUEUED")
    selection = dict(selection)
    selection["resume_version_id"] = version_id
    return {
        "application_id": application_id,
        "state": "QUEUED",
        "recommended": True,
        "fit_score": match["fit_score"],
        "minimum_fit_score": min_fit_score,
        "resume": selection,
    }
