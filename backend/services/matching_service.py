import json
import re


SKILL_ALIASES = {
    "Agent": ("agent", "智能体"),
    "Django": ("django",),
    "Docker": ("docker",),
    "FastAPI": ("fastapi",),
    "Git": ("git",),
    "Java": ("java",),
    "JavaScript": ("javascript", "js"),
    "Kubernetes": ("kubernetes", "k8s"),
    "LangChain": ("langchain",),
    "LangGraph": ("langgraph",),
    "Linux": ("linux",),
    "LLM": ("llm", "大模型"),
    "MySQL": ("mysql",),
    "PostgreSQL": ("postgresql", "postgres"),
    "Python": ("python",),
    "PyTorch": ("pytorch",),
    "RAG": ("rag", "检索增强"),
    "Redis": ("redis",),
    "SQL": ("sql",),
    "TypeScript": ("typescript", "ts"),
    "Vue": ("vue", "vue.js"),
    "知识图谱": ("知识图谱", "knowledge graph"),
    "向量检索": ("向量检索", "vector search", "vector database"),
}

SKILL_FAMILIES = (
    {"Agent", "LangChain", "LangGraph", "LLM"},
    {"RAG", "向量检索", "知识图谱"},
    {"Django", "FastAPI", "Python"},
    {"Docker", "Kubernetes", "Linux"},
    {"MySQL", "PostgreSQL", "SQL"},
    {"JavaScript", "TypeScript", "Vue"},
)

DEGREE_RANK = {"大专": 1, "本科": 2, "硕士": 3, "博士": 4}


def _contains(text, alias):
    lowered = text.lower()
    alias = alias.lower()
    if len(alias) <= 3 and alias.isascii() and alias.isalnum():
        return re.search(r"(?<![a-z0-9]){}(?![a-z0-9])".format(re.escape(alias)), lowered) is not None
    return alias in lowered


def extract_skills(text):
    return sorted(name for name, aliases in SKILL_ALIASES.items() if any(_contains(text, alias) for alias in aliases))


def parse_job_description(jd_raw):
    years = [int(value) for value in re.findall(r"(\d+)\s*(?:年|years?)", jd_raw, flags=re.IGNORECASE)]
    degree = next((degree for degree in ("博士", "硕士", "本科", "大专") if degree in jd_raw), None)
    lines = [line.strip(" -•\t") for line in jd_raw.splitlines() if line.strip()]
    return {
        "skills": extract_skills(jd_raw),
        "experience": {"years": min(years) if years else 0, "campus": any(word in jd_raw.lower() for word in ("校招", "应届", "campus", "graduate"))},
        "education": degree,
        "responsibilities": [line for line in lines if any(word in line.lower() for word in ("负责", "responsib"))],
        "preferred": [line for line in lines if any(word in line.lower() for word in ("优先", "加分", "preferred", "nice to have"))],
        "hard_requirements": [line for line in lines if any(word in line.lower() for word in ("必须", "要求", "required", "must"))],
    }


def _all_text(value):
    if isinstance(value, dict):
        return " ".join(_all_text(item) for item in value.values())
    if isinstance(value, list):
        return " ".join(_all_text(item) for item in value)
    return "" if value is None else str(value)


def _explicit_candidate_skills(profile):
    return set(extract_skills(_all_text(profile.get("skills", []))))


def _partial_skills(required, candidate):
    partial = set()
    for missing in required - candidate:
        if any(missing in family and candidate.intersection(family) for family in SKILL_FAMILIES):
            partial.add(missing)
    return partial


def _candidate_years(profile):
    values = []
    for item in profile.get("experience", []):
        if isinstance(item, dict):
            for key in ("years", "duration_years"):
                if isinstance(item.get(key), (int, float)):
                    values.append(float(item[key]))
    return sum(values)


def _highest_degree(profile):
    text = _all_text(profile.get("education", []))
    return max((rank for degree, rank in DEGREE_RANK.items() if degree in text), default=0)


def _ratio(numerator, denominator, empty=100.0):
    return empty if not denominator else 100.0 * numerator / denominator


def score_job(profile, job):
    parsed = job["parsed"]
    required = set(parsed.get("skills", []))
    candidate = _explicit_candidate_skills(profile)
    matched = required.intersection(candidate)
    partial = _partial_skills(required, candidate)
    missing = required - matched - partial

    project_skills = set(extract_skills(_all_text(profile.get("projects", []))))
    skill_score = _ratio(len(matched) + 0.5 * len(partial), len(required), empty=50.0)
    project_score = _ratio(len(required.intersection(project_skills)), len(required), empty=50.0)

    required_years = parsed.get("experience", {}).get("years", 0)
    if parsed.get("experience", {}).get("campus") or not required_years:
        experience_score = 100.0
    else:
        experience_score = min(100.0, _ratio(_candidate_years(profile), required_years, empty=0.0))

    required_degree = DEGREE_RANK.get(parsed.get("education"), 0)
    education_score = 100.0 if not required_degree else min(100.0, 100.0 * _highest_degree(profile) / required_degree)

    preferences = profile.get("application_preferences", {})
    target_roles = _all_text(preferences.get("target_roles", [])).lower()
    target_locations = _all_text(preferences.get("locations", [])).lower()
    domain_score = 100.0 if not target_roles or any(token in target_roles for token in job["title"].lower().split()) else skill_score
    location = (job.get("location") or "").lower()
    preference_score = 100.0 if not target_locations or not location or location in target_locations else 0.0

    verified_text = " ".join(
        _all_text(item.get("value"))
        for item in profile.get("source_ledger", [])
        if isinstance(item, dict) and item.get("verified")
    )
    evidenced = {skill for skill in matched if _contains(verified_text, skill)}
    evidence_score = _ratio(len(evidenced), len(matched), empty=0.0)

    components = {
        "skill_match": skill_score,
        "project_match": project_score,
        "experience_match": experience_score,
        "education_match": education_score,
        "domain_match": domain_score,
        "preference_match": preference_score,
        "resume_evidence": evidence_score,
    }
    weights = {
        "skill_match": 0.30,
        "project_match": 0.20,
        "experience_match": 0.15,
        "education_match": 0.10,
        "domain_match": 0.10,
        "preference_match": 0.10,
        "resume_evidence": 0.05,
    }
    fit_score = sum(components[name] * weight for name, weight in weights.items())
    return {
        "job_id": job["id"],
        "fit_score": round(fit_score, 2),
        "components": {name: round(value, 2) for name, value in components.items()},
        "matched": sorted(matched),
        "partial": sorted(partial),
        "missing": sorted(missing),
        "why_apply": "Strong evidence-backed overlap" if fit_score >= 75 else "Review component scores before shortlisting",
    }


def save_job_match(connection, profile_id, result):
    connection.execute(
        "INSERT INTO job_matches (job_id, profile_id, fit_score, score_json) VALUES (?, ?, ?, ?)",
        (result["job_id"], profile_id, result["fit_score"], json.dumps(result, ensure_ascii=False)),
    )
    connection.commit()
