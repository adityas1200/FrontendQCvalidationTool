"""Filter matrix + FE↔BE key map for scenario editor."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.auth.audit import write_admin_audit
from rtb_backend.errors import ApiError
from rtb_backend.scenarios.schemas import (
    FILTERS_JSON_MAX,
    FilterApplyAllBody,
    FilterApplyBody,
    FilterComboIn,
    FilterMatrixPut,
    KeyMapIn,
)
from rtb_backend.scenarios.service import _as_uuid, get_scenario_or_404


def _canon_filters(filters: dict[str, Any]) -> str:
    keys = sorted(str(k).strip() for k in (filters or {}) if str(k).strip())
    return json.dumps(
        [[k, str((filters or {}).get(k) or "").strip()] for k in keys],
        separators=(",", ":"),
    )


def _filters_blob(filters: dict[str, Any]) -> str:
    blob = json.dumps(filters or {}, separators=(",", ":"))
    if len(blob.encode("utf-8")) > FILTERS_JSON_MAX:
        raise ApiError(400, "invalid_input")
    return blob


def list_filter_matrix(db: Session, scenario_id: UUID) -> dict[str, Any]:
    get_scenario_or_404(db, scenario_id)
    items = []
    for r in db.execute(
        text(
            """
            SELECT id, scenario_id, label, filters, created_at
            FROM public.scenario_filter_matrix
            WHERE scenario_id = CAST(:sid AS uuid)
            ORDER BY created_at ASC, id ASC
            """
        ),
        {"sid": _as_uuid(scenario_id)},
    ).mappings().all():
        filters = r["filters"]
        if isinstance(filters, str):
            filters = json.loads(filters)
        items.append(
            {
                "id": str(r["id"]),
                "scenario_id": str(r["scenario_id"]),
                "label": r["label"],
                "filters": filters or {},
                "created_at": r["created_at"],
            }
        )
    return {"items": items}


def add_filter_combo(
    db: Session, scenario_id: UUID, body: FilterComboIn
) -> dict[str, Any]:
    get_scenario_or_404(db, scenario_id)
    blob = _filters_blob(body.filters)
    row = db.execute(
        text(
            """
            INSERT INTO public.scenario_filter_matrix (id, scenario_id, label, filters)
            VALUES (gen_random_uuid(), CAST(:sid AS uuid), :label, CAST(:filters AS jsonb))
            RETURNING id, scenario_id, label, filters, created_at
            """
        ),
        {
            "sid": _as_uuid(scenario_id),
            "label": body.label,
            "filters": blob,
        },
    ).mappings().one()
    filters = row["filters"]
    if isinstance(filters, str):
        filters = json.loads(filters)
    return {
        "id": str(row["id"]),
        "scenario_id": str(row["scenario_id"]),
        "label": row["label"],
        "filters": filters or {},
        "created_at": row["created_at"],
    }


def _combo_or_404(
    db: Session, scenario_id: UUID, combo_id: UUID
) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            SELECT id, scenario_id, label, filters, created_at
            FROM public.scenario_filter_matrix
            WHERE id = CAST(:cid AS uuid) AND scenario_id = CAST(:sid AS uuid)
            """
        ),
        {"cid": _as_uuid(combo_id), "sid": _as_uuid(scenario_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    return dict(row)


def patch_filter_combo(
    db: Session, scenario_id: UUID, combo_id: UUID, body: FilterComboIn
) -> dict[str, Any]:
    get_scenario_or_404(db, scenario_id)
    _combo_or_404(db, scenario_id, combo_id)
    blob = _filters_blob(body.filters)
    row = db.execute(
        text(
            """
            UPDATE public.scenario_filter_matrix
            SET label = :label, filters = CAST(:filters AS jsonb)
            WHERE id = CAST(:cid AS uuid) AND scenario_id = CAST(:sid AS uuid)
            RETURNING id, scenario_id, label, filters, created_at
            """
        ),
        {
            "label": body.label,
            "filters": blob,
            "cid": _as_uuid(combo_id),
            "sid": _as_uuid(scenario_id),
        },
    ).mappings().one()
    filters = row["filters"]
    if isinstance(filters, str):
        filters = json.loads(filters)
    return {
        "id": str(row["id"]),
        "scenario_id": str(row["scenario_id"]),
        "label": row["label"],
        "filters": filters or {},
        "created_at": row["created_at"],
    }


def delete_filter_combo(db: Session, scenario_id: UUID, combo_id: UUID) -> dict[str, Any]:
    get_scenario_or_404(db, scenario_id)
    _combo_or_404(db, scenario_id, combo_id)
    db.execute(
        text(
            """
            DELETE FROM public.scenario_filter_matrix
            WHERE id = CAST(:cid AS uuid) AND scenario_id = CAST(:sid AS uuid)
            """
        ),
        {"cid": _as_uuid(combo_id), "sid": _as_uuid(scenario_id)},
    )
    return {"deleted": True, "id": str(combo_id)}


def put_filter_matrix(
    db: Session, scenario_id: UUID, body: FilterMatrixPut
) -> dict[str, Any]:
    """Replace-all in one transaction (scenario locked)."""
    locked = db.execute(
        text(
            "SELECT id FROM public.scenarios WHERE id = CAST(:sid AS uuid) FOR UPDATE"
        ),
        {"sid": _as_uuid(scenario_id)},
    ).first()
    if not locked:
        raise ApiError(404, "not_found")
    db.execute(
        text(
            "DELETE FROM public.scenario_filter_matrix WHERE scenario_id = CAST(:sid AS uuid)"
        ),
        {"sid": _as_uuid(scenario_id)},
    )
    for item in body.items:
        blob = _filters_blob(item.filters)
        db.execute(
            text(
                """
                INSERT INTO public.scenario_filter_matrix (id, scenario_id, label, filters)
                VALUES (gen_random_uuid(), CAST(:sid AS uuid), :label, CAST(:filters AS jsonb))
                """
            ),
            {
                "sid": _as_uuid(scenario_id),
                "label": item.label,
                "filters": blob,
            },
        )
    return {"scenario_id": str(scenario_id), "count": len(body.items)}


def _report_ids_in_workstream(db: Session, report_id: str) -> list[str]:
    rep = db.execute(
        text(
            """
            SELECT id, workstream_id, brand_id FROM public.reports
            WHERE id = CAST(:rid AS uuid)
            """
        ),
        {"rid": report_id},
    ).mappings().first()
    if not rep:
        raise ApiError(404, "not_found")
    if rep.get("workstream_id"):
        rows = db.execute(
            text(
                """
                SELECT id FROM public.reports
                WHERE workstream_id = CAST(:ws AS uuid)
                """
            ),
            {"ws": str(rep["workstream_id"])},
        ).scalars().all()
        return [str(x) for x in rows] or [report_id]
    if not rep.get("brand_id"):
        return [report_id]
    brand = db.execute(
        text("SELECT workstream_id FROM public.brands WHERE id = CAST(:bid AS uuid)"),
        {"bid": str(rep["brand_id"])},
    ).mappings().first()
    if not brand or not brand.get("workstream_id"):
        return [report_id]
    brand_ids = [
        str(x)
        for x in db.execute(
            text(
                "SELECT id FROM public.brands WHERE workstream_id = CAST(:ws AS uuid)"
            ),
            {"ws": str(brand["workstream_id"])},
        ).scalars().all()
    ]
    if not brand_ids:
        return [report_id]
    rows = db.execute(
        text(
            "SELECT id FROM public.reports WHERE brand_id = ANY(CAST(:bids AS uuid[]))"
        ),
        {"bids": brand_ids},
    ).scalars().all()
    return [str(x) for x in rows] or [report_id]


def _scenario_ids_in_scope(
    db: Session, report_id: str, scope: str
) -> list[str]:
    report_ids = (
        _report_ids_in_workstream(db, report_id) if scope == "workstream" else [report_id]
    )
    rows = db.execute(
        text(
            """
            SELECT id FROM public.scenarios
            WHERE report_id = ANY(CAST(:rids AS uuid[]))
            """
        ),
        {"rids": report_ids},
    ).scalars().all()
    return [str(x) for x in rows]


def apply_combo_to_scope(
    db: Session,
    scenario_id: UUID,
    body: FilterApplyBody,
    *,
    actor_user_id: UUID | str | None = None,
    ip: str | None = None,
    audit: bool = True,
) -> dict[str, Any]:
    """G5: same-report only, one transaction, audited with counts."""
    locked = db.execute(
        text(
            "SELECT id, report_id FROM public.scenarios WHERE id = CAST(:sid AS uuid) FOR UPDATE"
        ),
        {"sid": _as_uuid(scenario_id)},
    ).mappings().first()
    if not locked:
        raise ApiError(404, "not_found")
    report_id = str(locked["report_id"])
    # G5: only scenarios of the same report (ignore workstream widen).
    label = body.label
    filters = body.filters
    if body.combo_id:
        combo = _combo_or_404(db, scenario_id, body.combo_id)
        label = combo.get("label")
        filters = combo.get("filters") or {}
        if isinstance(filters, str):
            filters = json.loads(filters)

    targets = [
        sid
        for sid in _scenario_ids_in_scope(db, report_id, "report")
        if sid != str(scenario_id)
    ]
    if not targets:
        out = {"targets": 0, "inserted": 0, "skipped": 0, "report_id": report_id}
        if audit:
            write_admin_audit(
                db,
                actor_user_id=actor_user_id,
                action="filter_matrix.apply",
                target_type="scenario_filter_matrix",
                target_id=scenario_id,
                ip=ip,
                meta={
                    "scenario_id": str(scenario_id),
                    "report_id": report_id,
                    **{k: out[k] for k in ("targets", "inserted", "skipped")},
                },
            )
        return out

    existing = db.execute(
        text(
            """
            SELECT scenario_id, filters FROM public.scenario_filter_matrix
            WHERE scenario_id = ANY(CAST(:sids AS uuid[]))
            """
        ),
        {"sids": targets},
    ).mappings().all()
    have: dict[str, set[str]] = {}
    for r in existing:
        sid = str(r["scenario_id"])
        f = r["filters"]
        if isinstance(f, str):
            f = json.loads(f)
        have.setdefault(sid, set()).add(_canon_filters(f or {}))

    want = _canon_filters(filters or {})
    blob = _filters_blob(filters or {})
    inserted = 0
    skipped = 0
    for sid in targets:
        if want in have.get(sid, set()):
            skipped += 1
            continue
        db.execute(
            text(
                """
                INSERT INTO public.scenario_filter_matrix (id, scenario_id, label, filters)
                VALUES (gen_random_uuid(), CAST(:sid AS uuid), :label, CAST(:filters AS jsonb))
                """
            ),
            {"sid": sid, "label": label, "filters": blob},
        )
        inserted += 1
    out = {
        "targets": len(targets),
        "inserted": inserted,
        "skipped": skipped,
        "report_id": report_id,
    }
    if audit:
        write_admin_audit(
            db,
            actor_user_id=actor_user_id,
            action="filter_matrix.apply",
            target_type="scenario_filter_matrix",
            target_id=scenario_id,
            ip=ip,
            meta={
                "scenario_id": str(scenario_id),
                "report_id": report_id,
                "targets": out["targets"],
                "inserted": out["inserted"],
                "skipped": out["skipped"],
            },
        )
    return out


def apply_all_combos_to_scope(
    db: Session,
    scenario_id: UUID,
    body: FilterApplyAllBody,
    *,
    actor_user_id: UUID | str | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    locked = db.execute(
        text(
            "SELECT id, report_id FROM public.scenarios WHERE id = CAST(:sid AS uuid) FOR UPDATE"
        ),
        {"sid": _as_uuid(scenario_id)},
    ).mappings().first()
    if not locked:
        raise ApiError(404, "not_found")
    matrix = list_filter_matrix(db, scenario_id)["items"]
    totals = {"targets": 0, "inserted": 0, "skipped": 0, "report_id": str(locked["report_id"])}
    for item in matrix:
        res = apply_combo_to_scope(
            db,
            scenario_id,
            FilterApplyBody(
                scope="report",
                label=item.get("label"),
                filters=item.get("filters") or {},
                combo_id=UUID(item["id"]),
            ),
            audit=False,
        )
        totals["targets"] = max(totals["targets"], res["targets"])
        totals["inserted"] += res["inserted"]
        totals["skipped"] += res["skipped"]
    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="filter_matrix.apply_all",
        target_type="scenario_filter_matrix",
        target_id=scenario_id,
        ip=ip,
        meta={
            "scenario_id": str(scenario_id),
            "report_id": totals["report_id"],
            "targets": totals["targets"],
            "inserted": totals["inserted"],
            "skipped": totals["skipped"],
            "combos": len(matrix),
        },
    )
    return totals


# --- key map (report-scoped) ---


def list_key_map(db: Session, report_id: UUID) -> dict[str, Any]:
    ok = db.execute(
        text("SELECT 1 FROM public.reports WHERE id = CAST(:rid AS uuid)"),
        {"rid": _as_uuid(report_id)},
    ).first()
    if not ok:
        raise ApiError(404, "not_found")
    items = []
    for r in db.execute(
        text(
            """
            SELECT id, report_id, fe_label, be_column, created_at
            FROM public.scenario_filter_key_map
            WHERE report_id = CAST(:rid AS uuid)
            ORDER BY created_at ASC, id ASC
            """
        ),
        {"rid": _as_uuid(report_id)},
    ).mappings().all():
        items.append(
            {
                "id": str(r["id"]),
                "report_id": str(r["report_id"]),
                "fe_label": r["fe_label"],
                "be_column": r["be_column"],
                "created_at": r["created_at"],
            }
        )
    return {"items": items}


def add_key_map(db: Session, report_id: UUID, body: KeyMapIn) -> dict[str, Any]:
    ok = db.execute(
        text("SELECT 1 FROM public.reports WHERE id = CAST(:rid AS uuid)"),
        {"rid": _as_uuid(report_id)},
    ).first()
    if not ok:
        raise ApiError(404, "not_found")
    row = db.execute(
        text(
            """
            INSERT INTO public.scenario_filter_key_map (id, report_id, fe_label, be_column)
            VALUES (gen_random_uuid(), CAST(:rid AS uuid), :fe, :be)
            RETURNING id, report_id, fe_label, be_column, created_at
            """
        ),
        {
            "rid": _as_uuid(report_id),
            "fe": body.fe_label.strip(),
            "be": body.be_column.strip(),
        },
    ).mappings().one()
    return {
        "id": str(row["id"]),
        "report_id": str(row["report_id"]),
        "fe_label": row["fe_label"],
        "be_column": row["be_column"],
        "created_at": row["created_at"],
    }


def patch_key_map(
    db: Session, report_id: UUID, map_id: UUID, body: KeyMapIn
) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            UPDATE public.scenario_filter_key_map
            SET fe_label = :fe, be_column = :be
            WHERE id = CAST(:mid AS uuid) AND report_id = CAST(:rid AS uuid)
            RETURNING id, report_id, fe_label, be_column, created_at
            """
        ),
        {
            "fe": body.fe_label.strip(),
            "be": body.be_column.strip(),
            "mid": _as_uuid(map_id),
            "rid": _as_uuid(report_id),
        },
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    return {
        "id": str(row["id"]),
        "report_id": str(row["report_id"]),
        "fe_label": row["fe_label"],
        "be_column": row["be_column"],
        "created_at": row["created_at"],
    }


def delete_key_map(db: Session, report_id: UUID, map_id: UUID) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            DELETE FROM public.scenario_filter_key_map
            WHERE id = CAST(:mid AS uuid) AND report_id = CAST(:rid AS uuid)
            RETURNING id
            """
        ),
        {"mid": _as_uuid(map_id), "rid": _as_uuid(report_id)},
    ).first()
    if not row:
        raise ApiError(404, "not_found")
    return {"deleted": True, "id": str(map_id)}


def push_key_map_to_workstream(
    db: Session,
    report_id: UUID,
    *,
    actor_user_id: UUID | str | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    """H1: port of applyKeyMapToWorkstream — DB only, same-workstream reports, one txn."""
    locked = db.execute(
        text(
            """
            SELECT id, workstream_id FROM public.reports
            WHERE id = CAST(:rid AS uuid) FOR UPDATE
            """
        ),
        {"rid": _as_uuid(report_id)},
    ).mappings().first()
    if not locked:
        raise ApiError(404, "not_found")

    source = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT fe_label, be_column
                FROM public.scenario_filter_key_map
                WHERE report_id = CAST(:rid AS uuid)
                ORDER BY created_at ASC, id ASC
                """
            ),
            {"rid": _as_uuid(report_id)},
        ).mappings().all()
    ]
    if not source:
        out = {"targets": 0, "inserted": 0, "updated": 0, "skipped": 0}
        write_admin_audit(
            db,
            actor_user_id=actor_user_id,
            action="filter_key_map.push_workstream",
            target_type="scenario_filter_key_map",
            target_id=report_id,
            ip=ip,
            meta={"report_id": str(report_id), **out},
        )
        return out

    target_reports = [
        rid
        for rid in _report_ids_in_workstream(db, str(report_id))
        if rid != str(report_id)
    ]
    if not target_reports:
        out = {"targets": 0, "inserted": 0, "updated": 0, "skipped": 0}
        write_admin_audit(
            db,
            actor_user_id=actor_user_id,
            action="filter_key_map.push_workstream",
            target_type="scenario_filter_key_map",
            target_id=report_id,
            ip=ip,
            meta={"report_id": str(report_id), **out},
        )
        return out

    existing = db.execute(
        text(
            """
            SELECT id, report_id, fe_label, be_column
            FROM public.scenario_filter_key_map
            WHERE report_id = ANY(CAST(:rids AS uuid[]))
            """
        ),
        {"rids": target_reports},
    ).mappings().all()
    by_key: dict[str, Any] = {}
    for row in existing:
        key = f"{row['report_id']}::{str(row['fe_label']).strip().lower()}"
        by_key[key] = dict(row)

    inserted = 0
    updated = 0
    for rid in target_reports:
        for m in source:
            fe = str(m["fe_label"])
            be = str(m["be_column"])
            key = f"{rid}::{fe.strip().lower()}"
            hit = by_key.get(key)
            if not hit:
                db.execute(
                    text(
                        """
                        INSERT INTO public.scenario_filter_key_map
                          (id, report_id, fe_label, be_column)
                        VALUES (gen_random_uuid(), CAST(:rid AS uuid), :fe, :be)
                        """
                    ),
                    {"rid": rid, "fe": fe, "be": be},
                )
                inserted += 1
            elif str(hit.get("be_column") or "") != be:
                db.execute(
                    text(
                        """
                        UPDATE public.scenario_filter_key_map
                        SET be_column = :be
                        WHERE id = CAST(:id AS uuid)
                          AND report_id = CAST(:rid AS uuid)
                        """
                    ),
                    {"id": str(hit["id"]), "rid": rid, "be": be},
                )
                updated += 1

    slots = len(target_reports) * len(source)
    skipped = slots - inserted - updated
    out = {
        "targets": len(target_reports),
        "inserted": inserted,
        "updated": updated,
        "skipped": skipped,
        # FE ApplyResult.inserted historically counted insert+update writes
        "written": inserted + updated,
    }
    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="filter_key_map.push_workstream",
        target_type="scenario_filter_key_map",
        target_id=report_id,
        ip=ip,
        meta={
            "report_id": str(report_id),
            "targets": out["targets"],
            "inserted": inserted,
            "updated": updated,
            "skipped": skipped,
            "source_rows": len(source),
        },
    )
    return out
