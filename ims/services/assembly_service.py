"""Atomic serialized assembly build service (ASSEMBLY_OUT + ASSEMBLY_IN)."""

from decimal import Decimal
import psycopg2
from ims.db import AppError, get_db, translate_pg_error
from ims.services.item_service import get_item_detail
from ims.utils import clean_text


def _normalize_serial_numbers(serial_numbers_raw) -> list[str]:
    if isinstance(serial_numbers_raw, str):
        parts = [line.strip() for line in serial_numbers_raw.replace(",", "\n").splitlines() if line.strip()]
    elif isinstance(serial_numbers_raw, list):
        parts = [str(x).strip() for x in serial_numbers_raw if x is not None and str(x).strip()]
    else:
        raise AppError("serial_numbers must be a list of unique serial numbers.")

    if not parts:
        raise AppError("At least one unique serial_number is required.")

    cleaned: list[str] = []
    seen: set[str] = set()
    for s in parts:
        val = clean_text(s, max_len=100)
        if not val:
            raise AppError("Serial number cannot be blank.")
        if val in seen:
            raise AppError(f"Duplicate serial_number '{val}' in build request.")
        seen.add(val)
        cleaned.append(val)
    return cleaned


def assemble_item_units(
    user_id: int,
    item_id: int,
    serial_numbers_raw,
    notes: str | None = None,
) -> dict:
    """Build one or more serialized assembled units atomically.

    For each serial number:
    1. Deducts every BOM component via ASSEMBLY_OUT with assembly item_code + serial_number.
    2. Computes unit cost automatically as SUM(component.quantity * component.wac).
       If any component lacks a known WAC, unit_cost is NULL (never treated as 0).
    3. Records incoming assembly stock via ASSEMBLY_IN (qty=1, price=computed_unit_cost).
    4. Creates the unique assembled_item_unit record linked to build_transaction_id.
    """
    serial_numbers = _normalize_serial_numbers(serial_numbers_raw)
    clean_notes = clean_text(notes)

    db = get_db()
    built_units: list[dict] = []
    component_transactions: list[dict] = []

    try:
        with db.transaction() as cur:
            cur.execute(
                """
                SELECT
                    i.id,
                    i.item_code,
                    asm.item_id AS asm_item_id,
                    asm.name AS asm_name
                  FROM item i
                  LEFT JOIN assembled_item asm ON asm.item_id = i.id
                 WHERE i.id = %s
                   FOR UPDATE OF i;
                """,
                (item_id,),
            )
            asm_row = cur.fetchone()
            if not asm_row:
                raise AppError("Item not found.", status_code=404)
            if asm_row["asm_item_id"] is None:
                raise AppError("Build operation is only supported for assembled_item items.")

            asm_item_code = asm_row["item_code"]

            cur.execute(
                """
                SELECT
                    aic.component_item_id,
                    aic.quantity,
                    ci.item_code AS component_item_code
                  FROM assembled_item_component aic
                  JOIN item ci ON ci.id = aic.component_item_id
                 WHERE aic.assembled_item_id = %s
                 ORDER BY aic.component_item_id ASC;
                """,
                (item_id,),
            )
            components = [dict(r) for r in cur.fetchall()]
            if not components:
                raise AppError(
                    "Assembled item has no components defined; add BOM components before building.",
                    status_code=400,
                )

            cur.execute(
                """
                SELECT serial_number
                  FROM assembled_item_unit
                 WHERE serial_number = ANY(%s);
                """,
                (serial_numbers,),
            )
            existing_serials = [r["serial_number"] for r in cur.fetchall()]
            if existing_serials:
                raise AppError(
                    f"Serial number already exists: {', '.join(existing_serials)}.",
                    status_code=409,
                    code="conflict",
                )

            for serial_number in serial_numbers:
                unit_cost_sum = Decimal("0.0000")
                all_costs_known = True

                out_desc = f"مصرف در ساخت اسمبلی {asm_item_code} | سریال: {serial_number}"
                if clean_notes:
                    out_desc = f"{out_desc} — {clean_notes}"

                in_desc = f"ساخت اسمبلی | سریال: {serial_number}"
                if clean_notes:
                    in_desc = f"{in_desc} — {clean_notes}"

                for comp in components:
                    cur.execute(
                        """
                        INSERT INTO inventory_transaction (
                            user_id, item_id, quantity, transaction_type, price, description
                        )
                        VALUES (%s, %s, %s, 'ASSEMBLY_OUT', NULL, %s)
                        RETURNING
                            id, user_id, item_id, quantity, transaction_type, price,
                            stock_before, stock_after, unit_cost_snapshot,
                            wac_after, lpc_after, transaction_cost_snapshot,
                            created_at, created_at_jalali, description;
                        """,
                        (
                            user_id,
                            comp["component_item_id"],
                            comp["quantity"],
                            out_desc,
                        ),
                    )
                    comp_tx = dict(cur.fetchone())
                    comp_tx["component_item_code"] = comp["component_item_code"]
                    comp_tx["serial_number"] = serial_number
                    component_transactions.append(comp_tx)

                    if comp_tx["unit_cost_snapshot"] is None or comp_tx["transaction_cost_snapshot"] is None:
                        all_costs_known = False
                    else:
                        unit_cost_sum += Decimal(str(comp_tx["transaction_cost_snapshot"]))

                computed_unit_cost = (
                    unit_cost_sum.quantize(Decimal("0.0001")) if all_costs_known else None
                )

                cur.execute(
                    """
                    INSERT INTO inventory_transaction (
                        user_id, item_id, quantity, transaction_type, price, description
                    )
                    VALUES (%s, %s, 1, 'ASSEMBLY_IN', %s, %s)
                    RETURNING
                        id, user_id, item_id, quantity, transaction_type, price,
                        stock_before, stock_after, unit_cost_snapshot,
                        wac_after, lpc_after, transaction_cost_snapshot,
                        created_at, created_at_jalali, description;
                    """,
                    (user_id, item_id, computed_unit_cost, in_desc),
                )
                build_tx = dict(cur.fetchone())

                cur.execute(
                    """
                    INSERT INTO assembled_item_unit (
                        assembled_item_id, serial_number, status, unit_cost, build_transaction_id, notes
                    )
                    VALUES (%s, %s, 'IN_STOCK', %s, %s, %s)
                    RETURNING
                        id, assembled_item_id, serial_number, status, unit_cost,
                        build_transaction_id, out_transaction_id,
                        created_at, created_at_jalali, notes;
                    """,
                    (item_id, serial_number, computed_unit_cost, build_tx["id"], clean_notes),
                )
                unit_row = dict(cur.fetchone())
                unit_row["build_transaction"] = build_tx
                built_units.append(unit_row)

    except psycopg2.Error as exc:
        raise translate_pg_error(exc) from exc

    return {
        "item": get_item_detail(item_id, tx_limit=30),
        "built_units": built_units,
        "component_transactions": component_transactions,
    }
