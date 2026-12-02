"""Dashboard metrics and inventory analytics service."""

from ims.auth import effective_tx_user_restriction
from ims.db import get_db
from ims.jalali import format_jalali_datetime, parse_filter_date_to_tehran_range
from ims.services.item_service import (
    CAT_INFO_CTE,
    ITEM_SPECS_JOIN_SQL,
    ITEM_SPECS_SELECT_SQL,
    hydrate_spec_fields,
)
from ims.utils import clean_text


def get_dashboard_summary(restrict_tx_user_id: int | None = None) -> dict:
    """Compute core dashboard inventory metrics, valuations, and recent activity.

    Low-stock threshold is intentionally omitted per current requirements.
    """
    restricted_uid = effective_tx_user_restriction(restrict_tx_user_id)
    tx_where_simple = "WHERE user_id = %s" if restricted_uid is not None else ""
    tx_where_joined = "WHERE t.user_id = %s" if restricted_uid is not None else ""
    tx_params = (restricted_uid,) if restricted_uid is not None else ()

    db = get_db()
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT
                COUNT(*)::INT AS distinct_items,
                COALESCE(SUM(inv.quantity), 0)::BIGINT AS total_quantity,
                COUNT(*) FILTER (WHERE inv.quantity = 0)::INT AS zero_stock_count,
                COALESCE(
                    SUM(inv.quantity::NUMERIC * inv.weighted_avg_cost)
                    FILTER (WHERE inv.quantity > 0 AND inv.weighted_avg_cost IS NOT NULL),
                    0
                ) AS wac_known_value,
                COUNT(*) FILTER (
                    WHERE inv.quantity > 0 AND inv.weighted_avg_cost IS NULL
                )::INT AS wac_missing_cost_items,
                COALESCE(
                    SUM(inv.quantity::NUMERIC * inv.last_purchase_cost)
                    FILTER (WHERE inv.quantity > 0 AND inv.last_purchase_cost IS NOT NULL),
                    0
                ) AS lpc_known_value,
                COUNT(*) FILTER (
                    WHERE inv.quantity > 0 AND inv.last_purchase_cost IS NULL
                )::INT AS lpc_missing_cost_items
            FROM inventory inv;
            """
        )
        inv_metrics = dict(cur.fetchone())

        cur.execute(
            f"""
            SELECT
                COUNT(*) FILTER (
                    WHERE transaction_type IN ('OPENING', 'PURCHASE_IN', 'ADJUSTMENT_IN', 'ASSEMBLY_IN')
                )::INT AS incoming_tx_count,
                COUNT(*) FILTER (
                    WHERE transaction_type IN ('OUT', 'ADJUSTMENT_OUT', 'SCRAP_OUT', 'ASSEMBLY_OUT')
                )::INT AS outgoing_tx_count,
                COUNT(*)::INT AS total_tx_count
            FROM inventory_transaction
            {tx_where_simple};
            """,
            tx_params,
        )
        tx_metrics = dict(cur.fetchone())

        cur.execute(
            f"""
            {CAT_INFO_CTE}
            SELECT
                t.id,
                t.item_id,
                i.item_code,
                ci.category_name,
                ci.subcategory_name,
                ci.category_path,
                t.transaction_type,
                t.quantity,
                t.stock_before,
                t.stock_after,
                t.unit_cost_snapshot,
                t.transaction_cost_snapshot,
                t.created_at,
                t.created_at_jalali,
                u.user_name,
                {ITEM_SPECS_SELECT_SQL}
            FROM inventory_transaction t
            JOIN item i ON i.id = t.item_id
            JOIN cat_info ci ON ci.id = i.category_id
            JOIN app_user u ON u.id = t.user_id
            {ITEM_SPECS_JOIN_SQL}
            {tx_where_joined}
            ORDER BY t.created_at DESC, t.id DESC
            LIMIT 5;
            """,
            tx_params,
        )
        recent_movements = [hydrate_spec_fields(dict(r)) for r in cur.fetchall()]

        cur.execute(
            f"""
            {CAT_INFO_CTE}
            SELECT
                i.id,
                i.item_code,
                i.location,
                ci.category_name,
                ci.subcategory_name,
                ci.category_path,
                inv.quantity,
                inv.weighted_avg_cost,
                inv.last_purchase_cost,
                i.created_at,
                {ITEM_SPECS_SELECT_SQL}
            FROM item i
            JOIN inventory inv ON inv.item_id = i.id
            JOIN cat_info ci ON ci.id = i.category_id
            {ITEM_SPECS_JOIN_SQL}
            ORDER BY i.created_at DESC, i.id DESC
            LIMIT 5;
            """
        )
        recent_items = []
        for r in cur.fetchall():
            item = hydrate_spec_fields(dict(r))
            item["created_at_jalali"] = format_jalali_datetime(item.get("created_at"))
            recent_items.append(item)

    wac_complete = inv_metrics["wac_missing_cost_items"] == 0
    lpc_complete = inv_metrics["lpc_missing_cost_items"] == 0

    return {
        "metrics": {
            "distinct_items": inv_metrics["distinct_items"],
            "total_quantity": inv_metrics["total_quantity"],
            "zero_stock_count": inv_metrics["zero_stock_count"],
            "wac_known_value": inv_metrics["wac_known_value"],
            "wac_missing_cost_items": inv_metrics["wac_missing_cost_items"],
            "wac_complete": wac_complete,
            "lpc_known_value": inv_metrics["lpc_known_value"],
            "lpc_missing_cost_items": inv_metrics["lpc_missing_cost_items"],
            "lpc_complete": lpc_complete,
            "incoming_tx_count": tx_metrics["incoming_tx_count"],
            "outgoing_tx_count": tx_metrics["outgoing_tx_count"],
            "total_tx_count": tx_metrics["total_tx_count"],
        },
        "recent_movements": recent_movements,
        "recent_items": recent_items,
    }


def get_analytics(
    date_from: str | None = None,
    date_to: str | None = None,
    restrict_tx_user_id: int | None = None,
) -> dict:
    """Compute category valuation breakdown and transaction movement summaries."""
    tx_clauses = []
    tx_params: list = []
    restricted_uid = effective_tx_user_restriction(restrict_tx_user_id)
    if restricted_uid is not None:
        tx_clauses.append("t.user_id = %s")
        tx_params.append(restricted_uid)
    from_range = parse_filter_date_to_tehran_range(clean_text(date_from), "date_from")
    if from_range:
        tx_clauses.append("t.created_at >= %s")
        tx_params.append(from_range[0])
    to_range = parse_filter_date_to_tehran_range(clean_text(date_to), "date_to")
    if to_range:
        tx_clauses.append("t.created_at < %s")
        tx_params.append(to_range[1])
    tx_where = f"WHERE {' AND '.join(tx_clauses)}" if tx_clauses else ""

    db = get_db()
    with db.cursor() as cur:
        cur.execute(
            f"""
            {CAT_INFO_CTE}
            SELECT
                ci.category_name,
                ci.subcategory_name,
                ci.category_path,
                COUNT(i.id)::INT AS distinct_items,
                COALESCE(SUM(inv.quantity), 0)::BIGINT AS total_quantity,
                COUNT(*) FILTER (WHERE inv.quantity = 0)::INT AS zero_stock_count,
                COALESCE(
                    SUM(inv.quantity::NUMERIC * inv.weighted_avg_cost)
                    FILTER (WHERE inv.quantity > 0 AND inv.weighted_avg_cost IS NOT NULL),
                    0
                ) AS wac_known_value,
                COUNT(*) FILTER (
                    WHERE inv.quantity > 0 AND inv.weighted_avg_cost IS NULL
                )::INT AS wac_missing_cost_items,
                COALESCE(
                    SUM(inv.quantity::NUMERIC * inv.last_purchase_cost)
                    FILTER (WHERE inv.quantity > 0 AND inv.last_purchase_cost IS NOT NULL),
                    0
                ) AS lpc_known_value,
                COUNT(*) FILTER (
                    WHERE inv.quantity > 0 AND inv.last_purchase_cost IS NULL
                )::INT AS lpc_missing_cost_items
            FROM item i
            JOIN inventory inv ON inv.item_id = i.id
            JOIN cat_info ci ON ci.id = i.category_id
            GROUP BY ci.category_name, ci.subcategory_name, ci.category_path
            ORDER BY LOWER(ci.category_path);
            """
        )
        category_breakdown = []
        for r in cur.fetchall():
            row = dict(r)
            row["wac_complete"] = row["wac_missing_cost_items"] == 0
            row["lpc_complete"] = row["lpc_missing_cost_items"] == 0
            category_breakdown.append(row)

        cur.execute(
            f"""
            SELECT
                t.transaction_type,
                COUNT(*)::INT AS tx_count,
                COALESCE(SUM(t.quantity), 0)::BIGINT AS total_units,
                COALESCE(
                    SUM(t.transaction_cost_snapshot)
                    FILTER (WHERE t.transaction_cost_snapshot IS NOT NULL),
                    0
                ) AS known_cost_total,
                COUNT(*) FILTER (
                    WHERE t.transaction_cost_snapshot IS NULL
                )::INT AS unknown_cost_tx_count
            FROM inventory_transaction t
            {tx_where}
            GROUP BY t.transaction_type
            ORDER BY t.transaction_type;
            """,
            tuple(tx_params),
        )
        movement_summary = []
        for r in cur.fetchall():
            row = dict(r)
            row["cost_complete"] = row["unknown_cost_tx_count"] == 0
            movement_summary.append(row)

    return {
        "category_breakdown": category_breakdown,
        "movement_summary": movement_summary,
    }
