"""
Audit déterministe et requalification constitutionnelle (v3.1) :
Corrige la confusion fréquente entre décret autonome (art. 37 Const.) et décret d'application
d'une loi (art. 21 Const.) en croisant chaque section réglementaire (R./D./A.) avec les
articles législatifs L. en vigueur dans le snapshot LEGI.
"""
from __future__ import annotations
from collections import Counter
import json
from pathlib import Path
import re

from . import db
from .config import DB_PATH
from .extractor import detect_statutory_dependency

# Motifs indiquant une coquille réglementaire purement transitoire expirée ou un pur renvoi vide
# pouvant être nettoyé par décret/arrêté sans créer d'incertitude sur une obligation légale active
_DEAD_REGULATORY_RE = re.compile(
    r"(période transitoire (close|expirée)|dispositions? transitoires? (expirée|visant des prestations antérieures)|"
    r"purs? renvois? déclaratifs? sans (aucun )?contenu normatif|institutions? disparues? depuis|"
    r"sans aucun contenu normatif propre|notes? de droit transitoire)",
    re.IGNORECASE,
)


def requalify_database(
    *,
    code_slug: str | None = None,
    extracted_root: Path | None = None,
    db_path: Path = DB_PATH,
) -> dict:
    db.init_db(db_path)
    where = "WHERE c.json_ok = 1" + (" AND s.code_slug = ?" if code_slug else "")
    params = [code_slug] if code_slug else []

    with db.connect(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT c.cls_id, c.section_id, c.categorie, c.action_recommandee,
                   c.vehicule_juridique, c.drapeaux_json, c.justification,
                   s.code_id, s.code_slug, s.title, s.path, s.nature_dominante, s.payload_text
            FROM classifications c
            JOIN sections s ON s.section_id = c.section_id
            {where}
            """,
            params,
        ).fetchall()

        transitions = Counter()
        after_vehicles = Counter()
        updated = 0

        for r in rows:
            dep = detect_statutory_dependency(
                code_legitext_id=r["code_id"],
                title=r["title"],
                path=r["path"],
                payload_text=r["payload_text"],
                nature_dominante=r["nature_dominante"],
                extracted_root=extracted_root,
            )
            linked = dep["linked_l_articles"] or dep["linked_l_chapters"]
            conn.execute(
                "UPDATE sections SET base_legislative_json = ? WHERE section_id = ?",
                (json.dumps(linked, ensure_ascii=False), r["section_id"]),
            )

            old_veh = r["vehicule_juridique"]
            new_veh = old_veh
            flags = set(json.loads(r["drapeaux_json"] or "[]"))

            # Nettoyage de l'ancien drapeau ambigu DECRET_POSSIBLE
            had_legacy_flag = "DECRET_POSSIBLE" in flags
            flags.discard("DECRET_POSSIBLE")

            is_dead_shell_text = bool(_DEAD_REGULATORY_RE.search(r["justification"] or ""))

            # Cohérence interne : une section à CONSERVER n'exige pas de véhicule législatif/réglementaire
            if r["action_recommandee"] == "CONSERVER" and old_veh not in ("AUCUN", "NEGOCIATION_UE", "REVISION_CONSTITUTIONNELLE"):
                new_veh = "AUCUN"
            elif old_veh in ("DECRET_CE", "DECRET_SIMPLE", "DECRET_AUTONOME", "DECRET_APPLICATION_ALLEGEMENT", "LOI_PUIS_DECRET"):
                if is_dead_shell_text and r["action_recommandee"] == "ABROGER":
                    new_veh = "DECRET_AUTONOME"
                    flags.discard("DECRET_APPLICATION")
                    flags.add("DECRET_AUTONOME_POSSIBLE")
                elif dep["is_implementing_decree"]:
                    flags.add("DECRET_APPLICATION")
                    flags.discard("DECRET_AUTONOME_POSSIBLE")
                    if r["action_recommandee"] == "SIMPLIFIER_REDACTION":
                        new_veh = "DECRET_APPLICATION_ALLEGEMENT"
                    else:
                        # ABROGER / FUSIONNER_DROIT_COMMUN / DECLASSER_REGLEMENTAIRE
                        # -> impossible d'abroger la norme par décret seul sans modifier la loi L.
                        new_veh = "LOI_PUIS_DECRET"
                else:
                    new_veh = "DECRET_AUTONOME"
                    flags.discard("DECRET_APPLICATION")
                    flags.add("DECRET_AUTONOME_POSSIBLE")
            elif dep["is_regulatory"]:
                if dep["is_implementing_decree"]:
                    flags.add("DECRET_APPLICATION")
                else:
                    flags.add("DECRET_AUTONOME_POSSIBLE")

            if new_veh != old_veh or had_legacy_flag or json.dumps(sorted(flags), ensure_ascii=False) != r["drapeaux_json"]:
                conn.execute(
                    "UPDATE classifications SET vehicule_juridique = ?, drapeaux_json = ? WHERE cls_id = ?",
                    (new_veh, json.dumps(sorted(flags), ensure_ascii=False), r["cls_id"]),
                )
                updated += 1
                if new_veh != old_veh:
                    transitions[f"{old_veh} -> {new_veh}"] += 1

            after_vehicles[new_veh] += 1

    return {
        "scanned": len(rows),
        "updated": updated,
        "transitions": dict(transitions.most_common()),
        "vehicles_after": dict(after_vehicles.most_common()),
    }
