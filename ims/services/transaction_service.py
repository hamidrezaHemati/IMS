"""Inventory transaction processing, cart submission, and history queries."""

from decimal import Decimal
import math
import psycopg2
from ims.auth import effective_tx_user_restriction
from ims.db import AppError, get_db, translate_pg_error
from ims.jalali import format_jalali_datetime, parse_filter_date_to_tehran_range
from ims.services.item_service import (
    CAT_INFO_CTE,
    ITEM_SPECS_JOIN_SQL,
    ITEM_SPECS_SELECT_SQL,
    hydrate_spec_fields,
)
from ims.utils import (
    clean_text,
    normalize_persian_text,
    parse_optional_int,
    parse_optional_price,
    parse_positive_int,
)


ALLOWED_TRANSACTION_TYPES = (
    "OPENING",
    "PURCHASE_IN",
    "OUT",
    "ADJUSTMENT_IN",
    "ADJUSTMENT_OUT",
    "SCRAP_OUT",
    "ASSEMBLY_IN",
    "ASSEMBLY_OUT",
)

INCOMING_TYPES = ("OPENING", "PURCHASE_IN", "ADJUSTMENT_IN", "ASSEMBLY_IN")
OUTGOING_TYPES = ("OUT", "ADJUSTMENT_OUT", "SCRAP_OUT", "ASSEMBLY_OUT")

TRANSACTION_TYPE_LABELS_FA = {
    "OPENING": "موجودی اولیه",
    "PURCHASE_IN": "خرید (ورود)",
    "OUT": "خروج کالا",
    "SCRAP_OUT": "خروج ضایعات",
    "ADJUSTMENT_IN": "تعدیل افزایشی",
    "ADJUSTMENT_OUT": "تعدیل کاهشی",
    "ASSEMBLY_IN": "تولید اسمبلی",
    "ASSEMBLY_OUT": "مصرف در اسمبلی",
}


def get_transaction_type_label_fa(tx_type: str | None) -> str:
    """Return consistent Persian label for a transaction_type code."""
    key = (tx_type or "").strip().upper()
    return TRANSACTION_TYPE_LABELS_FA.get(key, tx_type or "")


def _validate_tx_inputs(tx_type: str, quantity_raw, price_raw) -> tuple[str, int, Decimal | None]:
    clean_type = (tx_type or "").strip().upper()
    if clean_type not in ALLOWED_TRANSACTION_TYPES:
        raise AppError(
            f"Unsupported transaction type '{tx_type}'. Allowed: {', '.join(ALLOWED_TRANSACTION_TYPES)}."
        )

    quantity = parse_positive_int(quantity_raw, "quantity")
    price = parse_optional_price(price_raw, "price")

    if clean_type == "PURCHASE_IN" and price is None:
        raise AppError("Unit price is required for PURCHASE_IN transactions.")

    if clean_type in OUTGOING_TYPES and price is not None:
        raise AppError(
            "Price must not be specified for OUT, ADJUSTMENT_OUT, SCRAP_OUT, or ASSEMBLY_OUT transactions; cost comes from weighted average cost."
        )

    return clean_type, quantity, price


def _normalize_optional_serial_list(serial_numbers) -> list[str]:
    if not serial_numbers:
        return []
    if isinstance(serial_numbers, str):
        raw_list = [s.strip() for s in serial_numbers.replace(",", "\n").splitlines() if s.strip()]
    elif isinstance(serial_numbers, list):
        raw_list = [str(s).strip() for s in serial_numbers if s is not None and str(s).strip()]
    else:
        raise AppError("serial_numbers must be a list of serial strings.")

    cleaned: list[str] = []
    seen: set[str] = set()
    for val in raw_list:
        s = clean_text(val, max_len=100)
        if not s:
            continue
        if s in seen:
            raise AppError(f"Duplicate serial_number '{s}' in transaction.")
        seen.add(s)
        cleaned.append(s)
    return cleaned


def process_single_transaction(
    user_id: int,
    item_id: int,
    tx_type: str,
    quantity_raw,
    price_raw=None,
    description: str | None = None,
    serial_numbers=None,
) -> dict:
    """Insert one inventory_transaction row inside its own PostgreSQL transaction.

    All stock checks, locking (SELECT ... FOR UPDATE), stock_before/stock_after,
    cost snapshots, and inventory updates are executed by PostgreSQL triggers.
    """
    clean_type, quantity, price = _validate_tx_inputs(tx_type, quantity_raw, price_raw)
    clean_desc = clean_text(description)
    serial_list = _normalize_optional_serial_list(serial_numbers)

    if serial_list:
        if clean_type not in ("OUT", "SCRAP_OUT", "ADJUSTMENT_OUT"):
            raise AppError("Serial numbers on standard transactions are only supported for outgoing assembly movements.")
        if len(serial_list) != quantity:
            raise AppError(
                f"Selected serial_numbers count ({len(serial_list)}) must match transaction quantity ({quantity})."
            )
        serial_note = f"سریال: {', '.join(serial_list)}"
        if clean_desc:
            if serial_note not in clean_desc:
                clean_desc = f"{clean_desc} | {serial_note}"
        else:
            clean_desc = serial_note

    db = get_db()
    try:
        with db.transaction() as cur:
            matched_unit_ids: list[int] = []
            if serial_list:
                cur.execute(
                    """
                    SELECT id, serial_number, status
                      FROM assembled_item_unit
                     WHERE assembled_item_id = %s
                       AND serial_number = ANY(%s)
                       FOR UPDATE;
                    """,
                    (item_id, serial_list),
                )
                unit_rows = {r["serial_number"]: dict(r) for r in cur.fetchall()}
                missing = [s for s in serial_list if s not in unit_rows]
                if missing:
                    raise AppError(
                        f"Serial number(s) not found for this assembled item: {', '.join(missing)}.",
                        status_code=404,
                    )
                unavailable = [s for s in serial_list if unit_rows[s]["status"] != "IN_STOCK"]
                if unavailable:
                    raise AppError(
                        f"Serial number(s) are not currently IN_STOCK: {', '.join(unavailable)}.",
                        status_code=409,
                    )
                matched_unit_ids = [unit_rows[s]["id"] for s in serial_list]

            cur.execute(
                """
                INSERT INTO inventory_transaction (
                    user_id, item_id, quantity, transaction_type, price, description
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING
                    id, user_id, item_id, quantity, transaction_type, price,
                    stock_before, stock_after, unit_cost_snapshot,
                    wac_after, lpc_after,
                    transaction_cost_snapshot, created_at, created_at_jalali, description;
                """,
                (user_id, item_id, quantity, clean_type, price, clean_desc),
            )
            tx_row = dict(cur.fetchone())

            if matched_unit_ids:
                next_status = "SCRAPPED" if clean_type == "SCRAP_OUT" else "OUT"
                cur.execute(
                    """
                    UPDATE assembled_item_unit
                       SET status = %s,
                           out_transaction_id = %s
                     WHERE id = ANY(%s);
                    """,
                    (next_status, tx_row["id"], matched_unit_ids),
                )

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
                    i.location,
                    inv.quantity AS current_quantity,
                    inv.weighted_avg_cost,
                    inv.last_purchase_cost,
                    inv.updated_at AS inventory_updated_at,
                    {ITEM_SPECS_SELECT_SQL}
                  FROM item i
                  JOIN inventory inv ON inv.item_id = i.id
                  JOIN cat_info ci ON ci.id = i.category_id
                  {ITEM_SPECS_JOIN_SQL}
                 WHERE i.id = %s;
                """,
                (item_id,),
            )
            inv_row = hydrate_spec_fields(dict(cur.fetchone()))
            inv_row["inventory_updated_at_jalali"] = format_jalali_datetime(
                inv_row.get("inventory_updated_at")
            )
    except psycopg2.Error as exc:
        raise translate_pg_error(exc) from exc

    return {
        "transaction": tx_row,
        "inventory": inv_row,
    }


def _fetch_item_context(item_id: int) -> dict | None:
    """Read current item/inventory metadata for reporting failed cart entries."""
    db = get_db()
    with db.cursor() as cur:
        cur.execute(
            f"""
            {CAT_INFO_CTE}
            SELECT
                i.id,
                i.item_code,
                ci.category_name,
                ci.subcategory_name,
                ci.category_path,
                inv.quantity AS available_quantity,
                {ITEM_SPECS_SELECT_SQL}
              FROM item i
              LEFT JOIN inventory inv ON inv.item_id = i.id
              JOIN cat_info ci ON ci.id = i.category_id
              {ITEM_SPECS_JOIN_SQL}
             WHERE i.id = %s;
            """,
            (item_id,),
        )
        row = cur.fetchone()
    return hydrate_spec_fields(dict(row)) if row else None


def submit_cart_transactions(
    user_id: int,
    tx_type: str,
    cart_items: list[dict],
    shared_description: str | None = None,
) -> dict:
    """Aggregate duplicate cart items and process each distinct item independently.

    One item failing stock validation does not abort valid items in the same cart.
    """
    clean_type = (tx_type or "").strip().upper()
    if clean_type not in ALLOWED_TRANSACTION_TYPES:
        raise AppError(
            f"Unsupported transaction type '{tx_type}'. Allowed: {', '.join(ALLOWED_TRANSACTION_TYPES)}."
        )

    if not isinstance(cart_items, list) or not cart_items:
        raise AppError("Transaction cart is empty.")

    shared_note = clean_text(shared_description)

    aggregated: dict[int, dict] = {}
    order_keys: list = []
    orphan_failures: list[dict] = []

    for idx, entry in enumerate(cart_items):
        if not isinstance(entry, dict):
            orphan_failures.append({
                "item_id": None,
                "item_code": None,
                "model": None,
                "requested_quantity": None,
                "status": "failed",
                "error": f"Cart row #{idx + 1} has invalid format.",
            })
            continue

        try:
            item_id = parse_optional_int(entry.get("item_id"), "item_id")
            if item_id is None or item_id <= 0:
                raise AppError("Valid item_id is required.")
        except AppError as exc:
            orphan_failures.append({
                "item_id": entry.get("item_id"),
                "item_code": None,
                "model": None,
                "requested_quantity": entry.get("quantity"),
                "status": "failed",
                "error": exc.message,
            })
            continue

        if item_id not in aggregated:
            aggregated[item_id] = {
                "item_id": item_id,
                "total_quantity": 0,
                "price_set": False,
                "price": None,
                "notes": [],
                "merged_rows": 0,
                "validation_error": None,
            }
            order_keys.append(item_id)

        bucket = aggregated[item_id]
        bucket["merged_rows"] += 1
        note = clean_text(entry.get("description"))
        if note and note not in bucket["notes"]:
            bucket["notes"].append(note)

        if bucket["validation_error"]:
            continue

        try:
            _, qty, price = _validate_tx_inputs(
                clean_type,
                entry.get("quantity"),
                entry.get("price"),
            )
            if not bucket["price_set"]:
                bucket["price"] = price
                bucket["price_set"] = True
            elif bucket["price"] != price:
                raise AppError(
                    "Duplicate cart rows for the same component specify conflicting prices."
                )
            bucket["total_quantity"] += qty
        except AppError as exc:
            bucket["validation_error"] = exc.message

    results: list[dict] = []
    succeeded = 0
    failed = 0

    for err_row in orphan_failures:
        failed += 1
        results.append(err_row)

    for item_id in order_keys:
        bucket = aggregated[item_id]
        combined_note = "; ".join(bucket["notes"]) if bucket["notes"] else shared_note

        if bucket["validation_error"]:
            ctx = _fetch_item_context(item_id) or {}
            failed += 1
            results.append({
                "item_id": item_id,
                "item_code": ctx.get("item_code"),
                "category_name": ctx.get("category_name"),
                "subcategory_name": ctx.get("subcategory_name"),
                "item_type": ctx.get("item_type"),
                "display_name": ctx.get("display_name"),
                "spec_summary": ctx.get("spec_summary"),
                "available_quantity": ctx.get("available_quantity"),
                "requested_quantity": bucket["total_quantity"] or None,
                "merged_rows": bucket["merged_rows"],
                "status": "failed",
                "error": bucket["validation_error"],
            })
            continue

        try:
            outcome = process_single_transaction(
                user_id=user_id,
                item_id=item_id,
                tx_type=clean_type,
                quantity_raw=bucket["total_quantity"],
                price_raw=bucket["price"],
                description=combined_note,
            )
            tx = outcome["transaction"]
            inv = outcome["inventory"]
            succeeded += 1
            results.append({
                "item_id": item_id,
                "item_code": inv["item_code"],
                "category_name": inv.get("category_name"),
                "subcategory_name": inv.get("subcategory_name"),
                "item_type": inv.get("item_type"),
                "display_name": inv.get("display_name"),
                "spec_summary": inv.get("spec_summary"),
                "requested_quantity": bucket["total_quantity"],
                "merged_rows": bucket["merged_rows"],
                "status": "succeeded",
                "transaction": tx,
                "inventory": inv,
            })
        except AppError as exc:
            ctx = _fetch_item_context(item_id) or {}
            failed += 1
            results.append({
                "item_id": item_id,
                "item_code": ctx.get("item_code"),
                "category_name": ctx.get("category_name"),
                "subcategory_name": ctx.get("subcategory_name"),
                "item_type": ctx.get("item_type"),
                "display_name": ctx.get("display_name"),
                "spec_summary": ctx.get("spec_summary"),
                "available_quantity": ctx.get("available_quantity"),
                "requested_quantity": bucket["total_quantity"],
                "merged_rows": bucket["merged_rows"],
                "status": "failed",
                "error": exc.message,
            })

    return {
        "transaction_type": clean_type,
        "summary": {
            "total": succeeded + failed,
            "succeeded": succeeded,
            "failed": failed,
        },
        "results": results,
    }


def build_transaction_filter_sql(filters: dict) -> tuple[str, list]:
    """Build parameterized WHERE conditions for transaction history and export."""
    clauses = []
    params: list = []

    item_id = parse_optional_int(filters.get("item_id"), "item_id")
    if item_id is not None:
        clauses.append("t.item_id = %s")
        params.append(item_id)

    user_id = parse_optional_int(filters.get("user_id"), "user_id")
    if user_id is not None:
        clauses.append("t.user_id = %s")
        params.append(user_id)

    item_code = clean_text(filters.get("item_code"))
    if item_code:
        clauses.append("i.item_code ILIKE %s")
        params.append(f"%{item_code}%")

    search = clean_text(filters.get("search"))
    if search:
        norm = normalize_persian_text(search) or search
        like = f"%{norm}%"
        search_exprs = [
            "i.item_code ILIKE %s",
            "COALESCE(t.description, '') ILIKE %s",
            "u.user_name ILIKE %s",
            "COALESCE(ei.model, '') ILIKE %s",
            "COALESCE(ei.package_size, '') ILIKE %s",
            "COALESCE(ei.material, '') ILIKE %s",
            "COALESCE(sp.material, '') ILIKE %s",
            "COALESCE(sc.material, '') ILIKE %s",
            "COALESCE(sc.head_type, '') ILIKE %s",
            "COALESCE(sc.drive_type, '') ILIKE %s",
            "COALESCE(nu.material, '') ILIKE %s",
            "COALESCE(wa.material, '') ILIKE %s",
            "COALESCE(ori.material, '') ILIKE %s",
            "COALESCE(ab.material, '') ILIKE %s",
            "COALESCE(cp.name, '') ILIKE %s",
            "COALESCE(cp.material, '') ILIKE %s",
            "COALESCE(asm.name, '') ILIKE %s",
            "COALESCE(dis.specs::TEXT, '') ILIKE %s",
        ]
        clauses.append("(" + " OR ".join(search_exprs) + ")")
        params.extend([like] * len(search_exprs))

    tx_type_raw = clean_text(filters.get("transaction_type"))
    if tx_type_raw:
        types = [part.strip().upper() for part in tx_type_raw.split(",") if part.strip()]
        invalid = [t for t in types if t not in ALLOWED_TRANSACTION_TYPES]
        if invalid:
            raise AppError(f"Invalid transaction type filter: {', '.join(invalid)}")
        if types:
            clauses.append("t.transaction_type = ANY(%s)")
            params.append(types)

    from_range = parse_filter_date_to_tehran_range(filters.get("date_from"), "date_from")
    if from_range:
        clauses.append("t.created_at >= %s")
        params.append(from_range[0])

    to_range = parse_filter_date_to_tehran_range(filters.get("date_to"), "date_to")
    if to_range:
        clauses.append("t.created_at < %s")
        params.append(to_range[1])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return where_sql, params


def list_transactions(filters: dict, paginate: bool = True) -> dict:
    """Query inventory_transaction history with server-side filters and pagination."""
    effective_filters = dict(filters or {})
    restricted_uid = effective_tx_user_restriction()
    if restricted_uid is not None:
        effective_filters["user_id"] = str(restricted_uid)
    where_sql, params = build_transaction_filter_sql(effective_filters)

    page = max(1, parse_optional_int(effective_filters.get("page"), "page") or 1)
    page_size = parse_optional_int(effective_filters.get("page_size"), "page_size") or 30
    page_size = max(1, min(page_size, 200))
    offset = (page - 1) * page_size

    db = get_db()
    with db.cursor() as cur:
        cur.execute(
            f"""
            SELECT COUNT(*)::INT AS total
              FROM inventory_transaction t
              JOIN item i ON i.id = t.item_id
              JOIN app_user u ON u.id = t.user_id
              {ITEM_SPECS_JOIN_SQL}
            {where_sql};
            """,
            tuple(params),
        )
        total = cur.fetchone()["total"]

        limit_sql = "LIMIT %s OFFSET %s" if paginate else ""
        query_params = list(params) + ([page_size, offset] if paginate else [])
        cur.execute(
            f"""
            {CAT_INFO_CTE}
            SELECT
                t.id,
                t.user_id,
                u.user_name,
                u.first_name,
                u.last_name,
                t.item_id,
                i.item_code,
                ci.category_name,
                ci.subcategory_name,
                ci.category_path,
                t.quantity,
                t.transaction_type,
                t.price,
                t.stock_before,
                t.stock_after,
                t.unit_cost_snapshot,
                t.wac_after,
                t.lpc_after,
                t.transaction_cost_snapshot,
                t.created_at,
                t.created_at_jalali,
                t.description,
                {ITEM_SPECS_SELECT_SQL}
              FROM inventory_transaction t
              JOIN item i ON i.id = t.item_id
              JOIN cat_info ci ON ci.id = i.category_id
              JOIN app_user u ON u.id = t.user_id
              {ITEM_SPECS_JOIN_SQL}
            {where_sql}
            ORDER BY t.created_at DESC, t.id DESC
            {limit_sql};
            """,
            tuple(query_params),
        )
        rows = [hydrate_spec_fields(dict(r)) for r in cur.fetchall()]

    total_pages = max(1, math.ceil(total / page_size)) if paginate else 1
    return {
        "transactions": rows,
        "total": total,
        "page": page if paginate else 1,
        "page_size": page_size if paginate else total,
        "total_pages": total_pages,
    }
