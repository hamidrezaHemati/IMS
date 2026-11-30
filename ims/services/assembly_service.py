"""Atomic serialized assembly build service (ASSEMBLY_OUT + ASSEMBLY_IN) and BOM Excel helpers."""

from decimal import Decimal
from io import BytesIO
from pathlib import Path
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
import psycopg2
from ims.db import AppError, get_db, translate_pg_error
from ims.services.bom_service import _read_bom_sheet, _suggest_bom_mapping
from ims.services.item_service import (
    CAT_INFO_CTE,
    ITEM_SPECS_JOIN_SQL,
    ITEM_SPECS_SELECT_SQL,
    get_item_detail,
    hydrate_spec_fields,
)
from ims.utils import clean_text, parse_positive_int, save_uploaded_xlsx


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


def generate_assembly_bom_template_xlsx() -> bytes:
    """Generate a simple .xlsx BOM template (item_code, quantity) for assembled items."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Assembly BOM"
    ws.append(["item_code", "quantity"])

    header_fill = PatternFill("solid", fgColor="1E293B")
    header_font = Font(color="FFFFFF", bold=True)
    for col_idx in (1, 2):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="left", vertical="center")

    ws.append(["CST-BRK-01", 2])
    ws.append(["SCR-4X12-HEX", 4])
    ws.freeze_panes = "A2"
    ws.column_dimensions["A"].width = 24
    ws.column_dimensions["B"].width = 16

    ws_guide = wb.create_sheet("Field Guide")
    ws_guide.append(["Column", "Required", "Description"])
    for col_idx in (1, 2, 3):
        cell = ws_guide.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
    ws_guide.append(["item_code", "Yes", "Existing IMS item_code (or کد قطعه)"])
    ws_guide.append(["quantity", "Yes", "Positive integer required per 1 assembled unit (or تعداد)"])
    ws_guide.column_dimensions["A"].width = 16
    ws_guide.column_dimensions["B"].width = 12
    ws_guide.column_dimensions["C"].width = 54

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def parse_assembly_bom_xlsx(
    file_storage,
    upload_dir: str | Path,
    exclude_item_id: int | None = None,
) -> dict:
    """Parse an uploaded .xlsx BOM (item_code + quantity) and match items against IMS."""
    _, path = save_uploaded_xlsx(file_storage, upload_dir, prefix="asm_bom")
    try:
        _, selected_sheet, headers, data_rows = _read_bom_sheet(path, sheet_name=None)
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass

    mapping = _suggest_bom_mapping(headers)
    if not mapping.get("item_code") or not mapping.get("quantity"):
        raise AppError(
            "Excel file must contain Item Code and Quantity columns (e.g. item_code & quantity, یا کد قطعه و تعداد)."
        )

    invalid_rows: list[dict] = []
    aggregated: dict[str, dict] = {}
    order_codes: list[str] = []
    merged_duplicate_rows = 0

    for entry in data_rows:
        row_num = entry["row_number"]
        raw = entry["raw"]
        code_raw = raw.get(mapping["item_code"])
        qty_raw = raw.get(mapping["quantity"])

        row_errors: list[str] = []
        try:
            item_code = clean_text(code_raw, max_len=80)
            if not item_code:
                row_errors.append("Missing Item Code.")
        except AppError as exc:
            item_code = None
            row_errors.append(exc.message)

        qty = None
        try:
            qty = parse_positive_int(qty_raw, "quantity")
        except AppError as exc:
            row_errors.append(exc.message)

        if row_errors:
            invalid_rows.append({
                "row_number": row_num,
                "item_code": clean_text(code_raw),
                "quantity": clean_text(qty_raw),
                "error": " ".join(row_errors),
            })
            continue

        if item_code not in aggregated:
            aggregated[item_code] = {
                "item_code": item_code,
                "quantity": 0,
                "row_numbers": [],
            }
            order_codes.append(item_code)
        else:
            merged_duplicate_rows += 1

        aggregated[item_code]["quantity"] += qty
        aggregated[item_code]["row_numbers"].append(row_num)

    db_items: dict[str, dict] = {}
    if order_codes:
        db = get_db()
        with db.cursor() as cur:
            cur.execute(
                f"""
                {CAT_INFO_CTE}
                SELECT
                    i.id,
                    i.item_code,
                    i.category_id,
                    ci.category_name,
                    ci.subcategory_name,
                    ci.category_path,
                    ci.category_spec_type,
                    i.location,
                    inv.quantity AS available_quantity,
                    inv.weighted_avg_cost,
                    {ITEM_SPECS_SELECT_SQL}
                  FROM item i
                  JOIN inventory inv ON inv.item_id = i.id
                  JOIN cat_info ci ON ci.id = i.category_id
                  {ITEM_SPECS_JOIN_SQL}
                 WHERE i.item_code = ANY(%s);
                """,
                (order_codes,),
            )
            db_items = {
                r["item_code"]: hydrate_spec_fields(dict(r))
                for r in cur.fetchall()
            }

    components: list[dict] = []
    unknown_codes: list[dict] = []
    self_reference_rows: list[dict] = []

    for code in order_codes:
        line = aggregated[code]
        db_row = db_items.get(code)
        if db_row is None:
            unknown_codes.append({
                "item_code": code,
                "quantity": line["quantity"],
                "row_numbers": line["row_numbers"],
            })
            continue

        if exclude_item_id is not None and int(db_row["id"]) == int(exclude_item_id):
            self_reference_rows.append({
                "item_code": code,
                "quantity": line["quantity"],
                "row_numbers": line["row_numbers"],
            })
            continue

        components.append({
            "component_item_id": db_row["id"],
            "item_code": db_row["item_code"],
            "display_name": db_row.get("display_name") or db_row.get("spec_summary") or db_row["item_code"],
            "spec_summary": db_row.get("spec_summary"),
            "category_name": db_row.get("category_name"),
            "subcategory_name": db_row.get("subcategory_name"),
            "item_type": db_row.get("item_type"),
            "available_quantity": db_row.get("available_quantity", 0),
            "weighted_avg_cost": db_row.get("weighted_avg_cost"),
            "quantity": line["quantity"],
        })

    return {
        "sheet_name": selected_sheet,
        "components": components,
        "unknown_codes": unknown_codes,
        "self_reference_rows": self_reference_rows,
        "invalid_rows": invalid_rows,
        "summary": {
            "total_rows": len(data_rows),
            "matched_count": len(components),
            "unknown_count": len(unknown_codes),
            "self_reference_count": len(self_reference_rows),
            "invalid_count": len(invalid_rows),
            "merged_duplicate_rows": merged_duplicate_rows,
        },
    }
