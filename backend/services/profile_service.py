import json


def import_profile(connection, path, profile_id="default"):
    profile = json.loads(path.read_text(encoding="utf-8"))
    display_name = profile.get("identity", {}).get("name") or profile_id
    serialized = json.dumps(profile, ensure_ascii=False)
    connection.execute(
        """
        INSERT INTO candidate_profiles (id, display_name, profile_json)
        VALUES (?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            display_name = excluded.display_name,
            profile_json = excluded.profile_json,
            updated_at = CURRENT_TIMESTAMP
        """,
        (profile_id, display_name, serialized),
    )
    connection.execute("DELETE FROM evidence_items WHERE profile_id = ?", (profile_id,))
    for item in profile.get("source_ledger", []):
        connection.execute(
            """
            INSERT INTO evidence_items (profile_id, category, value_json, source, verified, confidence)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                profile_id,
                str(item.get("category", "fact")),
                json.dumps(item.get("value"), ensure_ascii=False),
                item.get("source"),
                int(bool(item.get("verified", False))),
                float(item.get("confidence", 0)),
            ),
        )
    connection.commit()
    return {"profile_id": profile_id, "display_name": display_name, "evidence_count": len(profile.get("source_ledger", []))}


def get_profile(connection, profile_id="default"):
    row = connection.execute("SELECT profile_json FROM candidate_profiles WHERE id = ?", (profile_id,)).fetchone()
    if row is None:
        raise ValueError("Candidate profile {!r} does not exist".format(profile_id))
    return json.loads(row["profile_json"])
