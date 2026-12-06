"""Items, category-specific specifications, filtering, and CRUD service."""

from decimal import Decimal
import math
from pathlib import Path
import uuid
import psycopg2
from psycopg2.extras import Json
from ims.auth import effective_tx_user_restriction
from ims.db import AppError, get_db, translate_pg_error
from ims.item_specs import (
    SPEC_DEFINITIONS,
    build_display_name,
    build_spec_summary,
    get_spec_definition,
    get_spec_definition_or_none,
    is_dynamic_spec_type,
    resolve_spec_type,
    validate_specs,
)
from ims.jalali import (
    format_jalali_date,
    format_jalali_datetime,
    parse_filter_date_to_tehran_range,
)
from ims.utils import (
    clean_text,
    normalize_mounting_type,
    normalize_persian_text,
    parse_bool_param,
    parse_nonnegative_int,
    parse_optional_int,
    parse_optional_mm,
    parse_optional_number,
    parse_optional_price,
    parse_positive_int,
)


CAT_INFO_CTE = """
WITH RECURSIVE cat_info AS (
    SELECT
        c.id,
        c.parent_id,
        c.name AS leaf_name,
        c.spec_type AS category_spec_type,
        c.id AS root_id,
        c.name AS root_name,
        c.name AS category_name,
        NULL::VARCHAR(100) AS subcategory_name,
        0 AS depth,
        c.name::TEXT AS category_path
    FROM category c
    WHERE c.parent_id IS NULL

    UNION ALL

    SELECT
        c.id,
        c.parent_id,
        c.name AS leaf_name,
        c.spec_type AS category_spec_type,
        ci.root_id,
        ci.root_name,
        ci.root_name AS category_name,
        c.name AS subcategory_name,
        ci.depth + 1 AS depth,
        (ci.category_path || ' > ' || c.name) AS category_path
    FROM category c
    JOIN cat_info ci ON c.parent_id = ci.id
)
"""

ITEM_SPECS_JOIN_SQL = """
LEFT JOIN electronic_item ei ON ei.item_id = i.id
LEFT JOIN spacer sp ON sp.item_id = i.id
LEFT JOIN screw sc ON sc.item_id = i.id
LEFT JOIN nut nu ON nu.item_id = i.id
LEFT JOIN washer wa ON wa.item_id = i.id
LEFT JOIN o_ring ori ON ori.item_id = i.id
LEFT JOIN angle_bar ab ON ab.item_id = i.id
LEFT JOIN custom_part cp ON cp.item_id = i.id
LEFT JOIN assembled_item asm ON asm.item_id = i.id
LEFT JOIN dynamic_item_spec dis ON dis.item_id = i.id
LEFT JOIN spec_template st ON st.id = dis.template_id
"""

ITEM_SPECS_SELECT_SQL = """
    ei.item_id AS ei_present,
    ei.model AS ei_model,
    ei.package_size AS ei_package_size,
    ei.mounting_type AS ei_mounting_type,
    ei.voltage AS ei_voltage,
    ei.material AS ei_material,
    sp.item_id AS sp_present,
    sp.diameter AS sp_diameter,
    sp.length AS sp_length,
    sp.material AS sp_material,
    sp.spacer_type AS sp_spacer_type,
    sc.item_id AS sc_present,
    sc.diameter AS sc_diameter,
    sc.length AS sc_length,
    sc.material AS sc_material,
    sc.head_type AS sc_head_type,
    sc.drive_type AS sc_drive_type,
    nu.item_id AS nu_present,
    nu.diameter AS nu_diameter,
    nu.material AS nu_material,
    wa.item_id AS wa_present,
    wa.inner_diameter AS wa_inner_diameter,
    wa.outer_diameter AS wa_outer_diameter,
    wa.washer_type AS wa_washer_type,
    wa.material AS wa_material,
    ori.item_id AS ori_present,
    ori.inner_diameter AS ori_inner_diameter,
    ori.outer_diameter AS ori_outer_diameter,
    ori.cross_section AS ori_cross_section,
    ori.material AS ori_material,
    ab.item_id AS ab_present,
    ab.length AS ab_length,
    ab.width AS ab_width,
    ab.material AS ab_material,
    cp.item_id AS cp_present,
    cp.name AS cp_name,
    cp.material AS cp_material,
    cp.pdf_file AS cp_pdf_file,
    cp.pdf_original_name AS cp_pdf_original_name,
    cp.step_file AS cp_step_file,
    cp.step_original_name AS cp_step_original_name,
    asm.item_id AS asm_present,
    asm.name AS asm_name,
    (SELECT COUNT(*)::INT FROM assembled_item_component aic WHERE aic.assembled_item_id = asm.item_id) AS asm_component_count,
    (SELECT COUNT(*)::INT FROM assembled_item_unit aiu WHERE aiu.assembled_item_id = asm.item_id AND aiu.status = 'IN_STOCK') AS asm_in_stock_units,
    dis.item_id AS dis_present,
    dis.template_id AS dis_template_id,
    st.type_key AS dis_type_key,
    dis.specs AS dis_specs
"""

ITEM_TYPE_CASE_SQL = """
CASE
    WHEN ei.item_id IS NOT NULL THEN 'electronic_item'
    WHEN sp.item_id IS NOT NULL THEN 'spacer'
    WHEN sc.item_id IS NOT NULL THEN 'screw'
    WHEN nu.item_id IS NOT NULL THEN 'nut'
    WHEN wa.item_id IS NOT NULL THEN 'washer'
    WHEN ori.item_id IS NOT NULL THEN 'o_ring'
    WHEN ab.item_id IS NOT NULL THEN 'angle_bar'
    WHEN cp.item_id IS NOT NULL THEN 'custom_part'
    WHEN asm.item_id IS NOT NULL THEN 'assembled_item'
    WHEN dis.item_id IS NOT NULL THEN st.type_key
    ELSE NULL
END
"""

_SPEC_PREFIX_AND_FIELDS = {
    "electronic_item": ("ei_", ("model", "package_size", "mounting_type", "voltage", "material")),
    "spacer": ("sp_", ("diameter", "length", "material", "spacer_type")),
    "screw": ("sc_", ("diameter", "length", "material", "head_type", "drive_type")),
    "nut": ("nu_", ("diameter", "material")),
    "washer": ("wa_", ("inner_diameter", "outer_diameter", "washer_type", "material")),
    "o_ring": ("ori_", ("inner_diameter", "outer_diameter", "cross_section", "material")),
    "angle_bar": ("ab_", ("length", "width", "material")),
    "custom_part": ("cp_", ("name", "material", "pdf_file", "pdf_original_name", "step_file", "step_original_name")),
    "assembled_item": ("asm_", ("name", "component_count", "in_stock_units")),
}

_SPEC_WRITE_COLUMNS = {
    "electronic_item": ("model", "package_size", "mounting_type", "voltage", "material"),
    "spacer": ("diameter", "length", "material", "spacer_type"),
    "screw": ("diameter", "length", "material", "head_type", "drive_type"),
    "nut": ("diameter", "material"),
    "washer": ("inner_diameter", "outer_diameter", "washer_type", "material"),
    "o_ring": ("inner_diameter", "outer_diameter", "material"),
    "angle_bar": ("length", "width", "material"),
    "custom_part": ("name", "material"),
    "assembled_item": ("name",),
}

_RAW_SPEC_COLS = tuple(
    f"{prefix}{key}"
    for prefix, keys in (
        ("ei_", ("present", "model", "package_size", "mounting_type", "voltage", "material")),
        ("sp_", ("present", "diameter", "length", "material", "spacer_type")),
        ("sc_", ("present", "diameter", "length", "material", "head_type", "drive_type")),
        ("nu_", ("present", "diameter", "material")),
        ("wa_", ("present", "inner_diameter", "outer_diameter", "washer_type", "material")),
        ("ori_", ("present", "inner_diameter", "outer_diameter", "cross_section", "material")),
        ("ab_", ("present", "length", "width", "material")),
        ("cp_", ("present", "name", "material", "pdf_file", "pdf_original_name", "step_file", "step_original_name")),
        ("asm_", ("present", "name", "component_count", "in_stock_units")),
        ("dis_", ("present", "template_id", "type_key", "specs")),
    )
    for key in keys
)

_SORT_EXPRESSIONS = {
    "item_code": "LOWER(i.item_code)",
    "model": "LOWER(COALESCE(ei.model, cp.name, asm.name, ''))",
    "category": "LOWER(ci.category_path)",
    "location": "LOWER(i.location)",
    "quantity": "inv.quantity",
    "weighted_avg_cost": "inv.weighted_avg_cost",
    "last_purchase_cost": "inv.last_purchase_cost",
    "created_at": "i.created_at",
    "updated_at": "inv.updated_at",
}

_ALL_MATERIAL_ENUMS = {
    "STAINLESS_STEEL": "STAINLESS_STEEL",
    "STAINLESS STEEL": "STAINLESS_STEEL",
    "ALUMINUM": "ALUMINUM",
    "ALUMINIUM": "ALUMINUM",
    "PLASTIC": "PLASTIC",
    "BLACK": "BLACK",
    "WHITE": "WHITE",
    "IRON": "IRON",
    "PAPER": "PAPER",
    "NBR": "NBR",
    "VITON": "VITON",
    "SILICONE": "SILICONE",
}


def hydrate_spec_fields(row: dict) -> dict:
    """Attach unified item_type, specs, display_name, and spec_summary onto a SQL row."""
    item_type = None
    for candidate, (prefix, _) in _SPEC_PREFIX_AND_FIELDS.items():
        if row.get(f"{prefix}present") is not None:
            item_type = candidate
            break

    if item_type is None and row.get("dis_present") is not None:
        item_type = row.get("dis_type_key")

    if item_type is None:
        item_type = resolve_spec_type(
            row.get("category_name"),
            row.get("subcategory_name"),
            is_leaf=row.get("subcategory_name") is not None,
            explicit_spec_type=row.get("category_spec_type"),
        )
    row.pop("category_spec_type", None)

    specs: dict = {}
    if item_type and item_type in _SPEC_PREFIX_AND_FIELDS:
        prefix, keys = _SPEC_PREFIX_AND_FIELDS[item_type]
        for key in keys:
            specs[key] = row.get(f"{prefix}{key}")
        if item_type == "custom_part":
            specs["has_pdf"] = bool(specs.pop("pdf_file", None))
            specs["has_step"] = bool(specs.pop("step_file", None))
    elif item_type and is_dynamic_spec_type(item_type):
        raw_dyn = row.get("dis_specs")
        if isinstance(raw_dyn, dict):
            specs = dict(raw_dyn)

    for raw_col in _RAW_SPEC_COLS:
        row.pop(raw_col, None)

    defn = get_spec_definition_or_none(item_type) if item_type else None
    row["item_type"] = item_type
    row["item_type_label_fa"] = defn["label_fa"] if defn else "نامشخص"
    row["item_type_label_en"] = defn["label_en"] if defn else "Unknown"
    row["specs"] = specs
    row["spec_summary"] = build_spec_summary(item_type, specs)
    row["display_name"] = build_display_name(
        item_type,
        specs,
        row.get("subcategory_name"),
        row.get("item_code", ""),
    )
    return row


def _trim_num_sql(expr: str) -> str:
    return f"COALESCE(TRIM(TRAILING '.' FROM TRIM(TRAILING '0' FROM {expr}::TEXT)), '')"


def _add_mm_range_clauses(
    clauses: list[str],
    params: list,
    expr: str,
    filters: dict,
    field: str,
    label: str,
) -> None:
    exact_val = parse_optional_mm(filters.get(field), label)
    if exact_val is not None:
        clauses.append(f"{expr} = %s")
        params.append(exact_val)

    min_val = parse_optional_mm(filters.get(f"min_{field}"), f"min_{label}", require_positive=False)
    if min_val is not None:
        clauses.append(f"{expr} >= %s")
        params.append(min_val)

    max_val = parse_optional_mm(filters.get(f"max_{field}"), f"max_{label}", require_positive=False)
    if max_val is not None:
        clauses.append(f"{expr} <= %s")
        params.append(max_val)


def build_inventory_filter_sql(filters: dict) -> tuple[str, list]:
    """Build parameterized WHERE conditions shared by item search and Excel export."""
    clauses: list[str] = []
    params: list = []

    search = clean_text(filters.get("search"))
    if search:
        norm_search = normalize_persian_text(search) or search
        like = f"%{norm_search}%"
        search_exprs = [
            "i.item_code ILIKE %s",
            "i.location ILIKE %s",
            "COALESCE(i.description, '') ILIKE %s",
            "ci.category_name ILIKE %s",
            "COALESCE(ci.subcategory_name, '') ILIKE %s",
            "COALESCE(ei.model, '') ILIKE %s",
            "COALESCE(ei.package_size, '') ILIKE %s",
            "COALESCE(ei.mounting_type, '') ILIKE %s",
            "COALESCE(ei.voltage, '') ILIKE %s",
            "COALESCE(ei.material, '') ILIKE %s",
            "COALESCE(sp.material, '') ILIKE %s",
            "COALESCE(sp.spacer_type, '') ILIKE %s",
            "COALESCE(sc.material, '') ILIKE %s",
            "COALESCE(sc.head_type, '') ILIKE %s",
            "COALESCE(sc.drive_type, '') ILIKE %s",
            "COALESCE(nu.material, '') ILIKE %s",
            "COALESCE(wa.washer_type, '') ILIKE %s",
            "COALESCE(wa.material, '') ILIKE %s",
            "COALESCE(ori.material, '') ILIKE %s",
            "COALESCE(ab.material, '') ILIKE %s",
            "COALESCE(cp.name, '') ILIKE %s",
            "COALESCE(cp.material, '') ILIKE %s",
            "COALESCE(asm.name, '') ILIKE %s",
            "COALESCE(dis.specs::TEXT, '') ILIKE %s",
            "COALESCE(st.label_fa, '') ILIKE %s",
            "COALESCE(st.label_en, '') ILIKE %s",
            "EXISTS (SELECT 1 FROM assembled_item_unit aiu WHERE aiu.assembled_item_id = i.id AND aiu.serial_number ILIKE %s)",
            f"{_trim_num_sql('sp.diameter')} ILIKE %s",
            f"{_trim_num_sql('sp.length')} ILIKE %s",
            f"{_trim_num_sql('sc.diameter')} ILIKE %s",
            f"{_trim_num_sql('sc.length')} ILIKE %s",
            f"{_trim_num_sql('nu.diameter')} ILIKE %s",
            f"{_trim_num_sql('wa.inner_diameter')} ILIKE %s",
            f"{_trim_num_sql('wa.outer_diameter')} ILIKE %s",
            f"{_trim_num_sql('ori.inner_diameter')} ILIKE %s",
            f"{_trim_num_sql('ori.outer_diameter')} ILIKE %s",
            f"{_trim_num_sql('ori.cross_section')} ILIKE %s",
            f"{_trim_num_sql('ab.length')} ILIKE %s",
            f"{_trim_num_sql('ab.width')} ILIKE %s",
        ]
        clauses.append("(" + " OR ".join(search_exprs) + ")")
        params.extend([like] * len(search_exprs))

    for key, expr in (
        ("item_code", "i.item_code"),
        ("location", "i.location"),
        ("description", "COALESCE(i.description, '')"),
        ("model", "COALESCE(ei.model, '')"),
        ("voltage", "COALESCE(ei.voltage, '')"),
        ("electronic_material", "COALESCE(ei.material, '')"),
    ):
        val = clean_text(filters.get(key))
        if val:
            clauses.append(f"{expr} ILIKE %s")
            params.append(f"%{val}%")

    name_val = clean_text(filters.get("name"))
    if name_val:
        clauses.append("(COALESCE(cp.name, '') ILIKE %s OR COALESCE(asm.name, '') ILIKE %s)")
        params.extend([f"%{name_val}%", f"%{name_val}%"])

    serial_val = clean_text(filters.get("serial_number"))
    if serial_val:
        clauses.append(
            "EXISTS (SELECT 1 FROM assembled_item_unit aiu WHERE aiu.assembled_item_id = i.id AND aiu.serial_number ILIKE %s)"
        )
        params.append(f"%{serial_val}%")

    pkg_val = clean_text(filters.get("package_size")) or clean_text(filters.get("size"))
    if pkg_val:
        clauses.append("COALESCE(ei.package_size, '') ILIKE %s")
        params.append(f"%{pkg_val}%")

    mounting_raw = clean_text(filters.get("mounting_type"))
    if mounting_raw:
        clauses.append("ei.mounting_type = %s")
        params.append(normalize_mounting_type(mounting_raw))

    item_type_raw = clean_text(filters.get("item_type"))
    item_type_def = None
    if item_type_raw:
        item_type_def = get_spec_definition(item_type_raw)
        clauses.append(f"({ITEM_TYPE_CASE_SQL}) = %s")
        params.append(item_type_raw)

    parent_cat_id = parse_optional_int(filters.get("parent_category_id"), "parent_category_id")
    if parent_cat_id is not None:
        clauses.append(
            """i.category_id IN (
                WITH RECURSIVE sub AS (
                    SELECT id FROM category WHERE id = %s
                    UNION ALL
                    SELECT c.id FROM category c JOIN sub s ON c.parent_id = s.id
                )
                SELECT id FROM sub
            )"""
        )
        params.append(parent_cat_id)

    cat_id = parse_optional_int(filters.get("category_id"), "category_id")
    if cat_id is not None:
        clauses.append(
            """i.category_id IN (
                WITH RECURSIVE sub AS (
                    SELECT id FROM category WHERE id = %s
                    UNION ALL
                    SELECT c.id FROM category c JOIN sub s ON c.parent_id = s.id
                )
                SELECT id FROM sub
            )"""
        )
        params.append(cat_id)

    # Mechanical dimension numeric exact & range filters (mm)
    _add_mm_range_clauses(
        clauses, params,
        "COALESCE(sp.diameter, sc.diameter, nu.diameter)",
        filters, "diameter", "diameter",
    )
    _add_mm_range_clauses(
        clauses, params,
        "COALESCE(sp.length, sc.length, ab.length)",
        filters, "length", "length",
    )
    _add_mm_range_clauses(
        clauses, params,
        "ab.width",
        filters, "width", "width",
    )
    _add_mm_range_clauses(
        clauses, params,
        "COALESCE(wa.inner_diameter, ori.inner_diameter)",
        filters, "inner_diameter", "inner_diameter",
    )
    _add_mm_range_clauses(
        clauses, params,
        "COALESCE(wa.outer_diameter, ori.outer_diameter)",
        filters, "outer_diameter", "outer_diameter",
    )
    _add_mm_range_clauses(
        clauses, params,
        "ori.cross_section",
        filters, "cross_section", "cross_section",
    )

    # Mechanical enum filters
    spacer_type_raw = clean_text(filters.get("spacer_type"))
    if spacer_type_raw:
        clauses.append("sp.spacer_type = %s")
        params.append(spacer_type_raw.upper())

    head_type_raw = normalize_persian_text(clean_text(filters.get("head_type")))
    if head_type_raw:
        clauses.append("sc.head_type = %s")
        params.append(head_type_raw)

    drive_type_raw = normalize_persian_text(clean_text(filters.get("drive_type")))
    if drive_type_raw:
        clauses.append("sc.drive_type = %s")
        params.append(drive_type_raw)

    washer_type_raw = clean_text(filters.get("washer_type"))
    if washer_type_raw:
        clauses.append("wa.washer_type = %s")
        params.append(washer_type_raw.upper())

    material_raw = clean_text(filters.get("material"))
    if material_raw:
        mat_enum = _ALL_MATERIAL_ENUMS.get(material_raw.upper())
        if item_type_raw == "electronic_item":
            clauses.append("COALESCE(ei.material, '') ILIKE %s")
            params.append(f"%{material_raw}%")
        elif item_type_raw == "custom_part":
            clauses.append("COALESCE(cp.material, '') ILIKE %s")
            params.append(f"%{material_raw}%")
        elif item_type_raw in ("spacer", "screw", "nut", "washer", "o_ring", "angle_bar"):
            tbl_alias = {
                "spacer": "sp",
                "screw": "sc",
                "nut": "nu",
                "washer": "wa",
                "o_ring": "ori",
                "angle_bar": "ab",
            }[item_type_raw]
            clauses.append(f"{tbl_alias}.material = %s")
            params.append(mat_enum or material_raw.upper())
        else:
            mech_val = mat_enum or material_raw.upper()
            clauses.append(
                "(COALESCE(ei.material, '') ILIKE %s OR COALESCE(cp.material, '') ILIKE %s OR sp.material = %s OR sc.material = %s OR nu.material = %s OR wa.material = %s OR ori.material = %s OR ab.material = %s)"
            )
            params.extend([f"%{material_raw}%", f"%{material_raw}%", mech_val, mech_val, mech_val, mech_val, mech_val, mech_val])

    # Dynamic spec_template field filters (for item_type = dyn_* or category_id filter)
    has_dyn_params = any(
        k.startswith(("dyn_f_", "dyn_min_", "dyn_max_")) and clean_text(v) is not None
        for k, v in filters.items()
    )
    if (item_type_def and item_type_def.get("is_dynamic")) or has_dyn_params:
        if item_type_def and item_type_def.get("is_dynamic"):
            dyn_fields = item_type_def.get("fields") or []
        else:
            from ims.services.spec_template_service import get_dynamic_spec_definitions

            merged_fields: dict[str, dict] = {}
            for ddef in get_dynamic_spec_definitions().values():
                for df in ddef.get("fields") or []:
                    merged_fields.setdefault(df["name"], df)
            dyn_fields = list(merged_fields.values())

        num_expr = "CASE WHEN (dis.specs->>%s) ~ '^-?[0-9]+(\\.[0-9]+)?$' THEN (dis.specs->>%s)::NUMERIC ELSE NULL END"
        for df in dyn_fields:
            fname = df["name"]
            fkind = df["kind"]
            funit = df.get("unit")
            if fkind in ("number", "mm"):
                exact_v = parse_optional_number(filters.get(f"dyn_f_{fname}"), fname, unit=funit)
                if exact_v is not None:
                    clauses.append(f"({num_expr}) = %s")
                    params.extend([fname, fname, exact_v])
                min_v = parse_optional_number(
                    filters.get(f"dyn_min_{fname}"), f"min_{fname}", unit=funit, require_positive=False
                )
                if min_v is not None:
                    clauses.append(f"({num_expr}) >= %s")
                    params.extend([fname, fname, min_v])
                max_v = parse_optional_number(
                    filters.get(f"dyn_max_{fname}"), f"max_{fname}", unit=funit, require_positive=False
                )
                if max_v is not None:
                    clauses.append(f"({num_expr}) <= %s")
                    params.extend([fname, fname, max_v])
            elif fkind == "enum":
                ev = clean_text(filters.get(f"dyn_f_{fname}"))
                if ev:
                    clauses.append("dis.specs->>%s = %s")
                    params.extend([fname, ev])
            else:
                tv = clean_text(filters.get(f"dyn_f_{fname}"))
                if tv:
                    clauses.append("COALESCE(dis.specs->>%s, '') ILIKE %s")
                    params.extend([fname, f"%{tv}%"])

    # Shared inventory stock & cost filters
    min_qty_raw = clean_text(filters.get("min_quantity"))
    if min_qty_raw is not None:
        clauses.append("inv.quantity >= %s")
        params.append(parse_nonnegative_int(min_qty_raw, "min_quantity"))

    max_qty_raw = clean_text(filters.get("max_quantity"))
    if max_qty_raw is not None:
        clauses.append("inv.quantity <= %s")
        params.append(parse_nonnegative_int(max_qty_raw, "max_quantity"))

    if parse_bool_param(filters.get("zero_stock")):
        clauses.append("inv.quantity = 0")

    if parse_bool_param(filters.get("in_stock_only")):
        clauses.append("inv.quantity > 0")

    below_raw = clean_text(filters.get("below_threshold"))
    if below_raw is not None:
        clauses.append("inv.quantity < %s")
        params.append(parse_nonnegative_int(below_raw, "below_threshold"))

    for key, expr in (
        ("min_wac", "inv.weighted_avg_cost >="),
        ("max_wac", "inv.weighted_avg_cost <="),
        ("min_lpc", "inv.last_purchase_cost >="),
        ("max_lpc", "inv.last_purchase_cost <="),
    ):
        val = parse_optional_price(filters.get(key), key)
        if val is not None:
            clauses.append(f"{expr} %s")
            params.append(val)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return where_sql, params


def _build_order_sql(filters: dict) -> str:
    sort_by = (filters.get("sort_by") or "item_code").strip()
    sort_expr = _SORT_EXPRESSIONS.get(sort_by, _SORT_EXPRESSIONS["item_code"])
    sort_dir = (filters.get("sort_dir") or "asc").strip().lower()
    direction = "DESC" if sort_dir == "desc" else "ASC"
    nulls_clause = (
        "NULLS LAST"
        if sort_by in ("model", "weighted_avg_cost", "last_purchase_cost")
        else ""
    )
    return f"ORDER BY {sort_expr} {direction} {nulls_clause}, i.id ASC"


def list_items(filters: dict, paginate: bool = True) -> dict:
    """Query items joined with all specification tables, live or as-of-date inventory, and category path."""
    as_of_raw = clean_text(filters.get("as_of_date"))
    as_of_range = (
        parse_filter_date_to_tehran_range(as_of_raw, "as_of_date")
        if as_of_raw
        else None
    )
    cutoff_ts = as_of_range[1] if as_of_range else None
    as_of_jalali = format_jalali_date(as_of_range[0]) if as_of_range else None

    where_sql, params = build_inventory_filter_sql(filters)
    order_sql = _build_order_sql(filters)

    page = max(1, parse_optional_int(filters.get("page"), "page") or 1)
    page_size = parse_optional_int(filters.get("page_size"), "page_size") or 25
    page_size = max(1, min(page_size, 200))
    offset = (page - 1) * page_size

    if cutoff_ts is not None:
        cte_sql = f"""
            {CAT_INFO_CTE},
            as_of_tx AS (
                SELECT DISTINCT ON (t.item_id)
                    t.item_id,
                    t.stock_after AS quantity,
                    t.wac_after AS weighted_avg_cost,
                    t.lpc_after AS last_purchase_cost,
                    t.created_at AS updated_at
                  FROM inventory_transaction t
                 WHERE t.created_at < %s
                 ORDER BY t.item_id, t.created_at DESC, t.id DESC
            ),
            inv_state AS (
                SELECT
                    i.id AS item_id,
                    COALESCE(atx.quantity, 0)::BIGINT AS quantity,
                    atx.weighted_avg_cost,
                    atx.last_purchase_cost,
                    COALESCE(atx.updated_at, i.created_at) AS updated_at
                  FROM item i
                  LEFT JOIN as_of_tx atx ON atx.item_id = i.id
                 WHERE i.created_at < %s OR atx.item_id IS NOT NULL
            )
        """
        inv_join_sql = "JOIN inv_state inv ON inv.item_id = i.id"
        cte_params: list = [cutoff_ts, cutoff_ts]
    else:
        cte_sql = CAT_INFO_CTE
        inv_join_sql = "JOIN inventory inv ON inv.item_id = i.id"
        cte_params = []

    db = get_db()
    with db.cursor() as cur:
        count_sql = f"""
            {cte_sql}
            SELECT
                COUNT(*)::INT AS total,
                COALESCE(SUM(inv.quantity), 0)::BIGINT AS total_quantity,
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
              {inv_join_sql}
              JOIN cat_info ci ON ci.id = i.category_id
              {ITEM_SPECS_JOIN_SQL}
            {where_sql};
        """
        cur.execute(count_sql, tuple(cte_params + params))
        agg = cur.fetchone()
        total = agg["total"]

        limit_sql = "LIMIT %s OFFSET %s" if paginate else ""
        query_params = cte_params + list(params) + ([page_size, offset] if paginate else [])

        data_sql = f"""
            {cte_sql}
            SELECT
                i.id,
                i.item_code,
                i.category_id,
                ci.root_id AS parent_category_id,
                ci.category_name,
                ci.subcategory_name,
                ci.category_path,
                ci.category_spec_type,
                i.location,
                i.description,
                i.created_at,
                inv.quantity,
                inv.weighted_avg_cost,
                inv.last_purchase_cost,
                inv.updated_at AS inventory_updated_at,
                CASE
                    WHEN inv.weighted_avg_cost IS NOT NULL
                    THEN ROUND(inv.quantity::NUMERIC * inv.weighted_avg_cost, 4)
                    ELSE NULL
                END AS total_wac_value,
                CASE
                    WHEN inv.last_purchase_cost IS NOT NULL
                    THEN ROUND(inv.quantity::NUMERIC * inv.last_purchase_cost, 4)
                    ELSE NULL
                END AS total_lpc_value,
                {ITEM_SPECS_SELECT_SQL}
            FROM item i
            {inv_join_sql}
            JOIN cat_info ci ON ci.id = i.category_id
            {ITEM_SPECS_JOIN_SQL}
            {where_sql}
            {order_sql}
            {limit_sql};
        """
        cur.execute(data_sql, tuple(query_params))
        rows = []
        for r in cur.fetchall():
            item_dict = hydrate_spec_fields(dict(r))
            item_dict["created_at_jalali"] = format_jalali_datetime(item_dict.get("created_at"))
            item_dict["inventory_updated_at_jalali"] = format_jalali_datetime(
                item_dict.get("inventory_updated_at")
            )
            rows.append(item_dict)

    total_pages = max(1, math.ceil(total / page_size)) if paginate else 1
    return {
        "items": rows,
        "total": total,
        "page": page if paginate else 1,
        "page_size": page_size if paginate else total,
        "total_pages": total_pages,
        "as_of_date": as_of_jalali,
        "summary": {
            "total_items": total,
            "total_quantity": agg["total_quantity"],
            "wac_known_value": agg["wac_known_value"],
            "wac_missing_cost_items": agg["wac_missing_cost_items"],
            "wac_complete": agg["wac_missing_cost_items"] == 0,
            "lpc_known_value": agg["lpc_known_value"],
            "lpc_missing_cost_items": agg["lpc_missing_cost_items"],
            "lpc_complete": agg["lpc_missing_cost_items"] == 0,
        },
    }


def get_item_detail(
    item_id: int,
    tx_limit: int = 50,
    restrict_tx_user_id: int | None = None,
) -> dict:
    """Return full item info, category-specific specs, inventory state, and transactions."""
    restricted_uid = effective_tx_user_restriction(restrict_tx_user_id)
    db = get_db()
    with db.cursor() as cur:
        cur.execute(
            f"""
            {CAT_INFO_CTE}
            SELECT
                i.id,
                i.item_code,
                i.category_id,
                ci.root_id AS parent_category_id,
                ci.category_name,
                ci.subcategory_name,
                ci.category_path,
                ci.category_spec_type,
                i.location,
                i.description,
                i.created_at,
                inv.quantity,
                inv.weighted_avg_cost,
                inv.last_purchase_cost,
                inv.updated_at AS inventory_updated_at,
                CASE
                    WHEN inv.weighted_avg_cost IS NOT NULL
                    THEN ROUND(inv.quantity::NUMERIC * inv.weighted_avg_cost, 4)
                    ELSE NULL
                END AS total_wac_value,
                CASE
                    WHEN inv.last_purchase_cost IS NOT NULL
                    THEN ROUND(inv.quantity::NUMERIC * inv.last_purchase_cost, 4)
                    ELSE NULL
                END AS total_lpc_value,
                {ITEM_SPECS_SELECT_SQL}
            FROM item i
            JOIN inventory inv ON inv.item_id = i.id
            JOIN cat_info ci ON ci.id = i.category_id
            {ITEM_SPECS_JOIN_SQL}
            WHERE i.id = %s;
            """,
            (item_id,),
        )
        item_row = cur.fetchone()
        if not item_row:
            raise AppError("Item not found.", status_code=404)

        tx_where = "WHERE t.item_id = %s"
        tx_params: list = [item_id]
        if restricted_uid is not None:
            tx_where += " AND t.user_id = %s"
            tx_params.append(restricted_uid)
        tx_params.append(tx_limit)

        cur.execute(
            f"""
            SELECT
                t.id,
                t.user_id,
                u.user_name,
                u.first_name,
                u.last_name,
                t.item_id,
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
                t.description
            FROM inventory_transaction t
            JOIN app_user u ON u.id = t.user_id
            {tx_where}
            ORDER BY t.created_at DESC, t.id DESC
            LIMIT %s;
            """,
            tuple(tx_params),
        )
        transactions = [dict(r) for r in cur.fetchall()]

        result = hydrate_spec_fields(dict(item_row))
        result["created_at_jalali"] = format_jalali_datetime(result.get("created_at"))
        result["inventory_updated_at_jalali"] = format_jalali_datetime(
            result.get("inventory_updated_at")
        )
        result["transactions"] = transactions

        if result.get("item_type") == "assembled_item":
            cur.execute(
                f"""
                {CAT_INFO_CTE}
                SELECT
                    aic.id,
                    aic.component_item_id,
                    aic.quantity AS required_quantity,
                    i.item_code,
                    i.category_id,
                    ci.category_name,
                    ci.subcategory_name,
                    ci.category_path,
                    ci.category_spec_type,
                    i.location,
                    inv.quantity AS available_quantity,
                    inv.weighted_avg_cost,
                    inv.last_purchase_cost,
                    {ITEM_SPECS_SELECT_SQL}
                  FROM assembled_item_component aic
                  JOIN item i ON i.id = aic.component_item_id
                  JOIN inventory inv ON inv.item_id = i.id
                  JOIN cat_info ci ON ci.id = i.category_id
                  {ITEM_SPECS_JOIN_SQL}
                 WHERE aic.assembled_item_id = %s
                 ORDER BY LOWER(i.item_code), i.id;
                """,
                (item_id,),
            )
            components = []
            unit_cost_sum = Decimal("0.0000")
            missing_cost_count = 0
            max_buildable = None

            for raw_comp in cur.fetchall():
                comp = hydrate_spec_fields(dict(raw_comp))
                req_qty = int(comp["required_quantity"])
                avail_qty = int(comp["available_quantity"])
                wac = comp.get("weighted_avg_cost")
                if wac is not None:
                    line_wac = (Decimal(str(wac)) * Decimal(req_qty)).quantize(Decimal("0.0001"))
                    unit_cost_sum += line_wac
                else:
                    line_wac = None
                    missing_cost_count += 1
                comp["quantity"] = req_qty
                comp["line_wac_cost"] = line_wac
                buildable_here = avail_qty // req_qty if req_qty > 0 else 0
                max_buildable = buildable_here if max_buildable is None else min(max_buildable, buildable_here)
                components.append(comp)

            cur.execute(
                """
                SELECT
                    aiu.id,
                    aiu.assembled_item_id,
                    aiu.serial_number,
                    aiu.status,
                    aiu.unit_cost,
                    aiu.build_transaction_id,
                    aiu.out_transaction_id,
                    aiu.created_at,
                    aiu.created_at_jalali,
                    aiu.notes
                  FROM assembled_item_unit aiu
                 WHERE aiu.assembled_item_id = %s
                 ORDER BY aiu.created_at DESC, aiu.id DESC;
                """,
                (item_id,),
            )
            units = [dict(u) for u in cur.fetchall()]

            result["components"] = components
            result["units"] = units
            result["assembly_cost_estimate"] = {
                "unit_cost": unit_cost_sum.quantize(Decimal("0.0001"))
                if components and missing_cost_count == 0
                else None,
                "known_subtotal": unit_cost_sum.quantize(Decimal("0.0001")),
                "cost_complete": bool(components) and missing_cost_count == 0,
                "missing_cost_count": missing_cost_count,
                "max_buildable_units": max_buildable or 0,
            }

    return result


def resolve_category_spec_for_write(cur, category_id: int) -> str:
    """Validate that category_id is an existing leaf category mapped to a spec table."""
    cur.execute(
        f"""
        {CAT_INFO_CTE}
        SELECT
            ci.id,
            ci.root_name,
            ci.leaf_name,
            ci.category_spec_type,
            ci.parent_id,
            EXISTS (SELECT 1 FROM category ch WHERE ch.parent_id = ci.id) AS has_children
          FROM cat_info ci
         WHERE ci.id = %s;
        """,
        (category_id,),
    )
    row = cur.fetchone()
    if not row:
        raise AppError("Selected category does not exist.", status_code=404)

    is_leaf = bool(row["parent_id"] is not None and not row["has_children"])
    spec_type = resolve_spec_type(
        row["root_name"],
        row["leaf_name"],
        is_leaf=is_leaf,
        explicit_spec_type=row["category_spec_type"],
    )
    if not spec_type:
        raise AppError(
            "Items must belong to a valid leaf component category (Electronic or Mechanical subcategory)."
        )
    return spec_type


def _to_json_spec_val(val):
    if isinstance(val, Decimal):
        return int(val) if val == val.to_integral_value() else float(val)
    return val


def upsert_spec_row(cur, spec_type: str, item_id: int, specs: dict) -> None:
    """Insert or update the single matching 1:1 specification row for item_id."""
    if is_dynamic_spec_type(spec_type):
        defn = get_spec_definition_or_none(spec_type)
        template_id = defn.get("template_id") if defn else None
        if template_id is None:
            cur.execute("SELECT id FROM spec_template WHERE type_key = %s;", (spec_type,))
            row = cur.fetchone()
            if not row:
                raise AppError(f"Unsupported dynamic item specification type: '{spec_type}'.")
            template_id = row["id"]
        json_specs = {k: _to_json_spec_val(v) for k, v in (specs or {}).items() if v is not None}
        cur.execute(
            """
            INSERT INTO dynamic_item_spec (item_id, template_id, specs)
            VALUES (%s, %s, %s)
            ON CONFLICT (item_id) DO UPDATE
               SET template_id = EXCLUDED.template_id,
                   specs = EXCLUDED.specs;
            """,
            (item_id, int(template_id), Json(json_specs)),
        )
        return

    cols = _SPEC_WRITE_COLUMNS[spec_type]
    all_cols = ("item_id",) + cols
    placeholders = ", ".join(["%s"] * len(all_cols))
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols)
    values = [item_id] + [specs.get(c) for c in cols]
    cur.execute(
        f"""
        INSERT INTO {spec_type} ({", ".join(all_cols)})
        VALUES ({placeholders})
        ON CONFLICT (item_id) DO UPDATE
           SET {updates};
        """,
        tuple(values),
    )


def delete_spec_row(cur, spec_type: str, item_id: int) -> None:
    """Remove the specification row for item_id from spec_type table."""
    if is_dynamic_spec_type(spec_type):
        cur.execute("DELETE FROM dynamic_item_spec WHERE item_id = %s;", (item_id,))
    elif spec_type in _SPEC_WRITE_COLUMNS:
        cur.execute(f"DELETE FROM {spec_type} WHERE item_id = %s;", (item_id,))


def _extract_raw_specs_from_payload(data: dict) -> dict:
    merged: dict = {}
    nested = data.get("specs")
    if isinstance(nested, dict):
        merged.update(nested)
    excluded_top_keys = {"item_code", "category_id", "location", "description", "specs", "components"}
    for key, val in data.items():
        if key not in excluded_top_keys and key not in merged:
            merged[key] = val
    return merged


def _extract_assembly_components_from_payload(data: dict) -> list | None:
    if "components" in data:
        return data.get("components")
    nested = data.get("specs")
    if isinstance(nested, dict) and "components" in nested:
        return nested.get("components")
    return None


def sync_assembly_components(
    cur,
    assembled_item_id: int,
    raw_components: list | None,
    *,
    require_non_empty: bool = True,
) -> list[dict]:
    """Validate and replace BOM component definitions for assembled_item_id."""
    if raw_components is None:
        if require_non_empty:
            raise AppError("At least one component item is required for an assembled item.")
        return []

    if not isinstance(raw_components, list):
        raise AppError("Assembly components must be provided as a list.")

    if require_non_empty and not raw_components:
        raise AppError("At least one component item is required for an assembled item.")

    normalized_entries: list[dict] = []
    lookup_ids: list[int] = []
    lookup_codes: list[str] = []

    for idx, entry in enumerate(raw_components, start=1):
        if not isinstance(entry, dict):
            raise AppError(f"Component entry #{idx} has invalid format.")
        qty = parse_positive_int(entry.get("quantity", 1), "component quantity")
        comp_id = parse_optional_int(entry.get("component_item_id") or entry.get("item_id"), "component_item_id")
        comp_code = clean_text(entry.get("item_code"), max_len=80)
        if comp_id is None and not comp_code:
            raise AppError(f"Component entry #{idx} must specify component_item_id or item_code.")
        if comp_id is not None and comp_id <= 0:
            raise AppError(f"Component entry #{idx} has invalid component_item_id.")
        if comp_id is not None:
            lookup_ids.append(comp_id)
        elif comp_code:
            lookup_codes.append(comp_code)
        normalized_entries.append({
            "component_item_id": comp_id,
            "item_code": comp_code,
            "quantity": qty,
        })

    by_id: dict[int, dict] = {}
    by_code: dict[str, dict] = {}
    if lookup_ids:
        cur.execute("SELECT id, item_code FROM item WHERE id = ANY(%s);", (lookup_ids,))
        for r in cur.fetchall():
            row = dict(r)
            by_id[row["id"]] = row
            by_code[row["item_code"]] = row
    if lookup_codes:
        cur.execute("SELECT id, item_code FROM item WHERE item_code = ANY(%s);", (lookup_codes,))
        for r in cur.fetchall():
            row = dict(r)
            by_id[row["id"]] = row
            by_code[row["item_code"]] = row

    resolved_rows: list[dict] = []
    seen_ids: set[int] = set()
    for entry in normalized_entries:
        if entry["component_item_id"] is not None:
            item_row = by_id.get(entry["component_item_id"])
            if not item_row:
                raise AppError(
                    f"Component item ID {entry['component_item_id']} does not exist.",
                    status_code=404,
                )
        else:
            item_row = by_code.get(entry["item_code"])
            if not item_row:
                raise AppError(
                    f"Component item '{entry['item_code']}' does not exist.",
                    status_code=404,
                )

        cid = item_row["id"]
        if cid == assembled_item_id:
            raise AppError("An assembly cannot include itself as a component.")
        if cid in seen_ids:
            raise AppError(
                f"Duplicate component '{item_row['item_code']}' in assembly list."
            )
        seen_ids.add(cid)
        resolved_rows.append({
            "component_item_id": cid,
            "item_code": item_row["item_code"],
            "quantity": entry["quantity"],
        })

    cur.execute(
        "DELETE FROM assembled_item_component WHERE assembled_item_id = %s;",
        (assembled_item_id,),
    )
    for row in resolved_rows:
        cur.execute(
            """
            INSERT INTO assembled_item_component (
                assembled_item_id, component_item_id, quantity
            )
            VALUES (%s, %s, %s);
            """,
            (assembled_item_id, row["component_item_id"], row["quantity"]),
        )
    return resolved_rows


def _validate_general_item_fields(data: dict) -> dict:
    item_code = clean_text(data.get("item_code"), max_len=80)
    if not item_code:
        raise AppError("Item code is required.")

    category_id = parse_optional_int(data.get("category_id"), "category_id")
    if category_id is None:
        raise AppError("Category is required.")

    location = clean_text(data.get("location"), max_len=150)
    if not location:
        raise AppError("Storage location is required.")

    return {
        "item_code": item_code,
        "category_id": category_id,
        "location": location,
        "description": clean_text(data.get("description")),
    }


def create_item(data: dict) -> dict:
    """Create a new item record and its matching specification row inside one transaction."""
    general = _validate_general_item_fields(data)
    raw_specs = _extract_raw_specs_from_payload(data)

    db = get_db()
    try:
        with db.transaction() as cur:
            spec_type = resolve_category_spec_for_write(cur, general["category_id"])
            clean_specs = validate_specs(spec_type, raw_specs)

            cur.execute(
                """
                INSERT INTO item (item_code, category_id, location, description)
                VALUES (%s, %s, %s, %s)
                RETURNING id;
                """,
                (
                    general["item_code"],
                    general["category_id"],
                    general["location"],
                    general["description"],
                ),
            )
            item_id = cur.fetchone()["id"]
            upsert_spec_row(cur, spec_type, item_id, clean_specs)
            if spec_type == "assembled_item":
                raw_components = _extract_assembly_components_from_payload(data)
                sync_assembly_components(cur, item_id, raw_components, require_non_empty=True)
    except psycopg2.Error as exc:
        raise translate_pg_error(exc) from exc

    return get_item_detail(item_id, tx_limit=10)


def update_item(item_id: int, data: dict) -> dict:
    """Update item general info and specifications safely across category changes."""
    general = _validate_general_item_fields(data)
    raw_specs = _extract_raw_specs_from_payload(data)

    db = get_db()
    try:
        with db.transaction() as cur:
            cur.execute(
                """
                SELECT
                    i.id,
                    i.category_id,
                    fn_resolve_category_spec_type(i.category_id) AS old_spec_type
                  FROM item i
                 WHERE i.id = %s
                   FOR UPDATE;
                """,
                (item_id,),
            )
            existing = cur.fetchone()
            if not existing:
                raise AppError("Item not found.", status_code=404)

            old_spec_type = existing["old_spec_type"]
            new_spec_type = resolve_category_spec_for_write(cur, general["category_id"])
            clean_specs = validate_specs(new_spec_type, raw_specs)

            if old_spec_type and old_spec_type != new_spec_type:
                # Delete incompatible spec row BEFORE updating item.category_id
                # so database consistency triggers never observe cross-type state.
                delete_spec_row(cur, old_spec_type, item_id)

            cur.execute(
                """
                UPDATE item
                   SET item_code = %s,
                       category_id = %s,
                       location = %s,
                       description = %s
                 WHERE id = %s;
                """,
                (
                    general["item_code"],
                    general["category_id"],
                    general["location"],
                    general["description"],
                    item_id,
                ),
            )
            upsert_spec_row(cur, new_spec_type, item_id, clean_specs)
            if new_spec_type == "assembled_item":
                raw_components = _extract_assembly_components_from_payload(data)
                if raw_components is not None:
                    sync_assembly_components(cur, item_id, raw_components, require_non_empty=True)
                elif old_spec_type != "assembled_item":
                    raise AppError("At least one component item is required for an assembled item.")
    except psycopg2.Error as exc:
        raise translate_pg_error(exc) from exc

    return get_item_detail(item_id, tx_limit=20)


def get_filter_options() -> dict:
    """Return distinct attribute values to populate filter suggestions in the UI."""
    db = get_db()
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT
                ARRAY(
                    SELECT DISTINCT mounting_type FROM electronic_item
                     WHERE mounting_type IS NOT NULL ORDER BY mounting_type
                ) AS mounting_types,
                ARRAY(
                    SELECT DISTINCT material FROM electronic_item
                     WHERE material IS NOT NULL ORDER BY material
                ) AS electronic_materials,
                ARRAY(
                    SELECT DISTINCT voltage FROM electronic_item
                     WHERE voltage IS NOT NULL ORDER BY voltage
                ) AS voltages,
                ARRAY(
                    SELECT DISTINCT location FROM item
                     WHERE location IS NOT NULL ORDER BY location
                ) AS locations,
                ARRAY(
                    SELECT DISTINCT package_size FROM electronic_item
                     WHERE package_size IS NOT NULL ORDER BY package_size
                ) AS package_sizes;
            """
        )
        row = cur.fetchone()
    return dict(row) if row else {
        "mounting_types": [],
        "electronic_materials": [],
        "voltages": [],
        "locations": [],
        "package_sizes": [],
    }


_CUSTOM_FILE_SPECS = {
    "pdf": {
        "extensions": (".pdf",),
        "mimetype": "application/pdf",
        "path_col": "pdf_file",
        "name_col": "pdf_original_name",
        "label": "PDF",
    },
    "step": {
        "extensions": (".step", ".stp"),
        "mimetype": "application/step",
        "path_col": "step_file",
        "name_col": "step_original_name",
        "label": "STEP (.step/.stp)",
    },
}


def _resolve_custom_file_kind(file_kind: str) -> dict:
    key = (file_kind or "").strip().lower()
    if key not in _CUSTOM_FILE_SPECS:
        raise AppError("Unsupported file type. Allowed file kinds: pdf, step.")
    return _CUSTOM_FILE_SPECS[key]


def _safe_item_file_path(files_dir: str | Path, rel_path: str) -> Path:
    root = Path(files_dir).resolve()
    candidate = (root / rel_path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise AppError("Invalid file path.", status_code=400) from exc
    return candidate


def _unlink_custom_file(files_dir: str | Path, rel_path: str | None) -> None:
    if not rel_path:
        return
    try:
        target = _safe_item_file_path(files_dir, rel_path)
        target.unlink(missing_ok=True)
    except Exception:
        pass


def save_custom_part_file(
    item_id: int,
    file_kind: str,
    uploaded_file,
    files_dir: str | Path,
) -> dict:
    """Validate and save a PDF or STEP design file for a custom_part item."""
    meta = _resolve_custom_file_kind(file_kind)
    if not uploaded_file or not uploaded_file.filename:
        raise AppError(f"Please select a {meta['label']} file to upload.")

    original_name = Path(uploaded_file.filename).name.strip()
    if not original_name:
        raise AppError("Uploaded filename is empty.")
    ext = Path(original_name).suffix.lower()
    if ext not in meta["extensions"]:
        raise AppError(
            f"Invalid file extension '{ext or '(none)'}'. Expected: {', '.join(meta['extensions'])}."
        )
    if len(original_name) > 255:
        stem = original_name[: 255 - len(ext)]
        original_name = f"{stem}{ext}"

    root = Path(files_dir).resolve()
    item_dir = root / str(item_id)
    item_dir.mkdir(parents=True, exist_ok=True)
    rel_path = f"{item_id}/{file_kind.lower()}_{uuid.uuid4().hex}{ext}"
    dest_path = item_dir / f"{file_kind.lower()}_{rel_path.split('_', 1)[1]}"

    uploaded_file.save(dest_path)
    if not dest_path.exists() or dest_path.stat().st_size == 0:
        dest_path.unlink(missing_ok=True)
        raise AppError("Uploaded file is empty.")

    kind_lower = (file_kind or "").strip().lower()
    with dest_path.open("rb") as fh:
        head = fh.read(2048)
    if kind_lower == "pdf" and b"%PDF-" not in head[:1024]:
        dest_path.unlink(missing_ok=True)
        raise AppError("Uploaded file is not a valid PDF document.")
    if kind_lower == "step" and (b"ISO-10303-21" not in head or b"\x00" in head):
        dest_path.unlink(missing_ok=True)
        raise AppError("Uploaded file is not a valid STEP CAD file.")

    db = get_db()
    old_rel_path = None
    try:
        with db.transaction() as cur:
            cur.execute(
                f"""
                SELECT {meta['path_col']} AS old_rel_path
                  FROM custom_part
                 WHERE item_id = %s
                   FOR UPDATE;
                """,
                (item_id,),
            )
            row = cur.fetchone()
            if not row:
                dest_path.unlink(missing_ok=True)
                cur.execute("SELECT 1 FROM item WHERE id = %s;", (item_id,))
                if not cur.fetchone():
                    raise AppError("Item not found.", status_code=404)
                raise AppError("Design files can only be attached to custom_part items.", status_code=400)

            old_rel_path = row["old_rel_path"]
            cur.execute(
                f"""
                UPDATE custom_part
                   SET {meta['path_col']} = %s,
                       {meta['name_col']} = %s
                 WHERE item_id = %s;
                """,
                (rel_path, original_name, item_id),
            )
    except AppError:
        dest_path.unlink(missing_ok=True)
        raise
    except psycopg2.Error as exc:
        dest_path.unlink(missing_ok=True)
        raise translate_pg_error(exc) from exc

    if old_rel_path and old_rel_path != rel_path:
        _unlink_custom_file(root, old_rel_path)

    return get_item_detail(item_id, tx_limit=10)


def get_custom_part_file(
    item_id: int,
    file_kind: str,
    files_dir: str | Path,
) -> tuple[Path, str, str]:
    """Resolve stored PDF or STEP file path and download filename for item_id."""
    meta = _resolve_custom_file_kind(file_kind)
    db = get_db()
    with db.cursor() as cur:
        cur.execute(
            f"""
            SELECT {meta['path_col']} AS rel_path,
                   {meta['name_col']} AS original_name
              FROM custom_part
             WHERE item_id = %s;
            """,
            (item_id,),
        )
        row = cur.fetchone()
        if not row or not row["rel_path"]:
            raise AppError(f"No {meta['label']} file is attached to this item.", status_code=404)

    abs_path = _safe_item_file_path(files_dir, row["rel_path"])
    if not abs_path.exists():
        raise AppError(f"Stored {meta['label']} file was not found on disk.", status_code=404)

    dl_name = row["original_name"] or abs_path.name
    return abs_path, dl_name, meta["mimetype"]


def delete_custom_part_file(
    item_id: int,
    file_kind: str,
    files_dir: str | Path,
) -> dict:
    """Detach and delete an existing PDF or STEP design file from custom_part."""
    meta = _resolve_custom_file_kind(file_kind)
    db = get_db()
    old_rel_path = None
    try:
        with db.transaction() as cur:
            cur.execute(
                f"""
                SELECT {meta['path_col']} AS old_rel_path
                  FROM custom_part
                 WHERE item_id = %s
                   FOR UPDATE;
                """,
                (item_id,),
            )
            row = cur.fetchone()
            if not row:
                cur.execute("SELECT 1 FROM item WHERE id = %s;", (item_id,))
                if not cur.fetchone():
                    raise AppError("Item not found.", status_code=404)
                raise AppError("Design files only apply to custom_part items.", status_code=400)

            old_rel_path = row["old_rel_path"]
            cur.execute(
                f"""
                UPDATE custom_part
                   SET {meta['path_col']} = NULL,
                       {meta['name_col']} = NULL
                 WHERE item_id = %s;
                """,
                (item_id,),
            )
    except psycopg2.Error as exc:
        raise translate_pg_error(exc) from exc

    if old_rel_path:
        _unlink_custom_file(files_dir, old_rel_path)

    return get_item_detail(item_id, tx_limit=10)
