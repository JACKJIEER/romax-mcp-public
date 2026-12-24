"""Read scalar fields from installed catalogues. Never copy or write a vendor DB."""

import sqlite3
from contextlib import closing

from .core import install


def query(path, sql, params):
    if not path.is_file():
        raise FileNotFoundError(path.name)
    with closing(
        sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as conn:
        conn.execute("pragma query_only=on")
        conn.row_factory = sqlite3.Row
        return [dict(x) for x in conn.execute(sql, params)]


def bearings(designation, manufacturer=None):
    if not designation.strip() or len(designation) > 80:
        raise ValueError("Exact designation required")
    rows = []
    failures = []
    folder = install() / "catalogs"
    if not folder.is_dir():
        raise FileNotFoundError("Missing Romax catalogs")
    for f in sorted(folder.glob("*.db")):
        if f.stem in {
            "EngineDefinitions",
            "RomaxGearMaterials",
            "RomaxShaftMaterials",
            "StiffnessConnections",
        }:
            continue
        try:
            data = query(
                f,
                """select catalog manufacturer, designation,
                round(bore*1000,6) bore_mm, round(od*1000,6) od_mm,
                round(width*1000,6) width_mm, realClass bearing_class
                from Bearings where designation=? collate nocase
                and (? is null or catalog=? collate nocase) limit 40""",
                (designation, manufacturer, manufacturer),
            )
            for row in data:
                if row not in rows:
                    rows.append(row)
        except sqlite3.Error:
            failures.append(f.name)
    return {
        "matches": rows,
        "unreadable": failures,
        "scope": "Catalogue candidates only. Verify SSDBearing after import.",
    }


def materials(kind, search):
    table = {"gear": "GearMaterial", "shaft": "ShaftMaterial"}[kind]
    extra = ",surfaceTreatment" if kind == "gear" else ""
    rows = query(
        install() / "catalogs" / ("Romax" + table + "s.db"),
        f"""select catalog,name,materialType,youngsMod,density{extra} from {table}
        where instr(lower(name),lower(?))>0 order by name limit 30""",
        (search,),
    )
    return {
        "kind": kind,
        "matches": rows,
        "assigned": False,
        "scope": "Read-only candidates, raw catalogue values. DT 2022.1 ignores material references on REXS import.",
    }
