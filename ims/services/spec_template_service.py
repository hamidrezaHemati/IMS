"""Dynamic user-defined specification template management (spec_template + dynamic_item_spec)."""

import json
import re
from flask import g, has_request_context
import psycopg2
from ims.db import AppError, get_db, translate_pg_error
from ims.jalali import format_jalali_datetime
from ims.utils import (
    clean_text,
    normalize_persian_text,
    parse_bool_param,
    parse_optional_int,
)

RESERVED_FIELD_NAMES = frozenset({
    "id",
    "item_id",
    "item_code",
    "category",
    "category_id",
    "parent_category_id",
    "sub_category",
    "subcategory_name",
    "location",
    "quantity",
    "price",
    "description",
    "item_type",
    "search",
    "page",
    "page_size",
    "sort_by",
    "sort_dir",
    "as_of_date",
    "in_stock_only",
    "zero_stock",
    "below_threshold",
    "min_quantity",
    "max_quantity",
    "min_wac",
    "max_wac",
    "min_lpc",
    "max_lpc",
    "components",
    "serial_number",
    "specs",
    "created_at",
    "updated_at",
})

BUILTIN_TYPE_KEYS = frozenset({
    "electronic_item",
    "screw",
    "nut",
    "spacer",
    "washer",
    "o_ring",
    "angle_bar",
    "custom_part",
    "assembled_item",
})

BUILTIN_SHEET_NAMES_LOWER = frozenset({
    "electronic items",
    "screws",
    "nuts",
    "spacers",
    "washers",
    "o-rings",
    "angle bars",
    "custom parts",
    "assembled items",
    "field guide",
    "other items",
    "inventory report",
})

ALLOWED_FIELD_KINDS = ("text", "number", "enum")
ALLOWED_RULE_TYPES = ("gt", "gte")
_TYPE_KEY_RE = re.compile(r"^dyn_[a-z][a-z0-9_]{1,55}$")
_FIELD_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,49}$")
_SHEET_ILLEGAL_RE = re.compile(r"[\[\]:*?/\\]")


def _slugify_identifier(raw: str | None, *, max_len: int = 50) -> str:
    text = (raw or "").strip().lower()
    text = re.sub(r"[^a-z0-9]+", "_", text)
    text = re.sub(r"_+", "_", text).strip("_")
    if not text or not text[0].isalpha():
        text = f"t_{text}" if text else "custom_type"
    return text[:max_len].rstrip("_")


def _normalize_type_key(raw_key: str | None, fallback_en: str) -> str:
    candidate = (clean_text(raw_key) or "").strip().lower()
    if not candidate:
        slug = _slugify_identifier(fallback_en, max_len=52)
        candidate = slug if slug.startswith("dyn_") else f"dyn_{slug}"
    else:
        slug = _slugify_identifier(candidate, max_len=56)
        candidate = slug if slug.startswith("dyn_") else f"dyn_{slug}"
    candidate = candidate[:60].rstrip("_")
    if not _TYPE_KEY_RE.match(candidate):
        raise AppError(
            "Internal type key must start with 'dyn_' and contain only lowercase ASCII letters, digits, and underscores."
        )
    if candidate in BUILTIN_TYPE_KEYS:
        raise AppError(f"Type key '{candidate}' conflicts with a built-in item type.")
    return candidate


def _sanitize_sheet_name(raw: str | None, fallback_en: str) -> str:
    candidate = clean_text(raw) or clean_text(fallback_en) or "Custom Items"
    candidate = _SHEET_ILLEGAL_RE.sub(" ", candidate)
    candidate = re.sub(r"\s+", " ", candidate).strip().strip("'")
    candidate = candidate[:31].strip()
    if not candidate:
        raise AppError("Excel sheet name must be between 1 and 31 valid characters.")
    if candidate.lower() in BUILTIN_SHEET_NAMES_LOWER:
        raise AppError(
            f"Excel sheet name '{candidate}' conflicts with a reserved or built-in sheet name."
        )
    return candidate


def _normalize_enum_options(raw_options, field_label: str) -> list[dict]:
    if isinstance(raw_options, str):
        parts = [p.strip() for p in re.split(r"[\n,،;]+", raw_options) if p.strip()]
    elif isinstance(raw_options, list):
        parts = raw_options
    else:
        parts = []

    options: list[dict] = []
    seen: set[str] = set()
    for entry in parts:
        if isinstance(entry, dict):
            raw_val = entry.get("value") if entry.get("value") is not None else entry.get("label_fa") or entry.get("label_en")
            val = normalize_persian_text(clean_text(raw_val, max_len=100))
            label_fa = normalize_persian_text(clean_text(entry.get("label_fa") or val, max_len=100))
            label_en = clean_text(entry.get("label_en") or val, max_len=100)
        else:
            val = normalize_persian_text(clean_text(entry, max_len=100))
            label_fa = val
            label_en = val
        if not val:
            continue
        key = val.lower()
        if key in seen:
            raise AppError(f"Duplicate option '{val}' in dropdown field '{field_label}'.")
        seen.add(key)
        options.append({
            "value": val,
            "label_fa": label_fa or val,
            "label_en": label_en or val,
        })

    if not options:
        raise AppError(f"Dropdown (enum) field '{field_label}' requires at least one option.")
    return options


def _normalize_fields_schema(raw_fields) -> list[dict]:
    if not isinstance(raw_fields, list) or not raw_fields:
        raise AppError("At least one parameter field is required for a custom item type.")
    if len(raw_fields) > 30:
        raise AppError("A custom item type cannot define more than 30 fields.")

    fields: list[dict] = []
    seen_names: set[str] = set()

    for idx, entry in enumerate(raw_fields, start=1):
        if not isinstance(entry, dict):
            raise AppError(f"Field #{idx} has invalid format.")

        label_fa = normalize_persian_text(clean_text(entry.get("label_fa"), max_len=80))
        if not label_fa:
            raise AppError(f"Field #{idx}: Persian label (label_fa) is required.")

        label_en = clean_text(entry.get("label_en"), max_len=80)
        if not label_en:
            raise AppError(f"Field #{idx}: English label (label_en) is required.")

        raw_name = clean_text(entry.get("name"), max_len=50)
        fname = raw_name.lower() if raw_name else _slugify_identifier(label_en, max_len=50)
        if not _FIELD_NAME_RE.match(fname):
            raise AppError(
                f"Field '{label_en}': technical name '{fname}' must start with a lowercase letter and use only a-z, 0-9, and _."
            )
        if fname in RESERVED_FIELD_NAMES:
            raise AppError(
                f"Field name '{fname}' is reserved by the system. Please choose a more specific name."
            )
        if fname in seen_names:
            raise AppError(f"Duplicate field name '{fname}' in custom item type.")
        seen_names.add(fname)

        kind = (clean_text(entry.get("kind")) or "text").strip().lower()
        if kind not in ALLOWED_FIELD_KINDS:
            raise AppError(
                f"Field '{label_en}': unsupported kind '{kind}'. Allowed: {', '.join(ALLOWED_FIELD_KINDS)}."
            )

        required = bool(entry.get("required", False))
        placeholder = normalize_persian_text(clean_text(entry.get("placeholder"), max_len=120))

        unit = None
        max_len = None
        options: list[dict] = []
        if kind == "number":
            unit = clean_text(entry.get("unit"), max_len=20)
            excel_header = f"{label_en} ({unit})" if unit else label_en
        elif kind == "enum":
            options = _normalize_enum_options(entry.get("options"), label_en)
            excel_header = label_en
        else:
            raw_max = parse_optional_int(entry.get("max_len"), "max_len")
            if raw_max is not None:
                if raw_max < 1 or raw_max > 500:
                    raise AppError(f"Field '{label_en}': max_len must be between 1 and 500.")
                max_len = raw_max
            else:
                max_len = 150
            excel_header = label_en

        aliases_set: list[str] = []
        for alias_cand in (
            fname,
            fname.replace("_", " "),
            label_en,
            excel_header,
            label_fa,
            f"{label_fa} ({unit})" if unit else None,
        ):
            if alias_cand:
                norm_a = (normalize_persian_text(alias_cand) or alias_cand).strip().lower()
                if norm_a and norm_a not in aliases_set:
                    aliases_set.append(norm_a)

        fields.append({
            "name": fname,
            "label_fa": label_fa,
            "label_en": label_en,
            "kind": kind,
            "unit": unit,
            "required": required,
            "max_len": max_len,
            "placeholder": placeholder,
            "options": options,
            "excel_header": excel_header,
            "excel_aliases": aliases_set,
        })

    return fields


def _normalize_validation_rules(raw_rules, fields: list[dict]) -> list[dict]:
    if raw_rules is None:
        return []
    if not isinstance(raw_rules, list):
        raise AppError("validation_rules must be a list.")

    field_by_name = {f["name"]: f for f in fields}
    rules: list[dict] = []
    seen: set[tuple[str, str, str]] = set()

    for idx, entry in enumerate(raw_rules, start=1):
        if not isinstance(entry, dict):
            raise AppError(f"Validation rule #{idx} has invalid format.")
        rtype = (clean_text(entry.get("type")) or "gt").strip().lower()
        left = (clean_text(entry.get("left")) or "").strip().lower()
        right = (clean_text(entry.get("right")) or "").strip().lower()
        if rtype not in ALLOWED_RULE_TYPES:
            raise AppError(f"Validation rule #{idx}: unsupported type '{rtype}'. Allowed: gt, gte.")
        if left not in field_by_name or right not in field_by_name:
            raise AppError(f"Validation rule #{idx}: both fields must exist in fields_schema.")
        if field_by_name[left]["kind"] != "number" or field_by_name[right]["kind"] != "number":
            raise AppError(f"Validation rule #{idx}: comparison rules require numeric fields.")
        if left == right:
            raise AppError(f"Validation rule #{idx}: cannot compare a field to itself.")
        key = (rtype, left, right)
        if key not in seen:
            seen.add(key)
            rules.append({"type": rtype, "left": left, "right": right})

    return rules


def _template_row_to_spec_def(row: dict) -> dict:
    fields = []
    for f in row.get("fields_schema") or []:
        f_copy = dict(f)
        f_copy["excel_aliases"] = tuple(f.get("excel_aliases") or (f["name"],))
        fields.append(f_copy)

    return {
        "key": row["type_key"],
        "table": "dynamic_item_spec",
        "template_id": int(row["id"]),
        "is_dynamic": True,
        "root_category": row["root_category"],
        "default_subcategory": row["default_subcategory"],
        "sheet_name": row["sheet_name"],
        "label_fa": row["label_fa"],
        "label_en": row["label_en"],
        "fields": fields,
        "validation_rules": list(row.get("validation_rules") or []),
        "description": row.get("description"),
    }


def invalidate_spec_template_cache() -> None:
    """Clear per-request cached dynamic specification definitions."""
    if has_request_context() and hasattr(g, "dynamic_spec_defs"):
        delattr(g, "dynamic_spec_defs")


def get_dynamic_spec_definitions() -> dict[str, dict]:
    """Load dynamic spec_template definitions keyed by type_key (request-cached)."""
    if has_request_context() and hasattr(g, "dynamic_spec_defs"):
        return g.dynamic_spec_defs

    try:
        db = get_db()
    except RuntimeError:
        return {}

    try:
        with db.cursor() as cur:
            cur.execute(
                """
                SELECT
                    id,
                    type_key,
                    label_fa,
                    label_en,
                    root_category,
                    default_subcategory,
                    sheet_name,
                    fields_schema,
                    validation_rules,
                    description
                  FROM spec_template
                 ORDER BY id ASC;
                """
            )
            rows = cur.fetchall()
    except psycopg2.Error:
        return {}

    defs = {row["type_key"]: _template_row_to_spec_def(dict(row)) for row in rows}
    if has_request_context():
        g.dynamic_spec_defs = defs
    return defs


def _format_template_row(raw: dict) -> dict:
    row = dict(raw)
    row["id"] = int(row["id"])
    row["item_count"] = int(row.get("item_count") or 0)
    row["category_count"] = int(row.get("category_count") or 0)
    row["created_at_jalali"] = format_jalali_datetime(row.get("created_at"))
    row["updated_at_jalali"] = format_jalali_datetime(row.get("updated_at"))
    return row


def list_spec_templates(include_usage: bool = True) -> list[dict]:
    """List all admin-defined spec templates with item and category usage counts."""
    db = get_db()
    with db.cursor() as cur:
        if include_usage:
            cur.execute(
                """
                WITH item_counts AS (
                    SELECT template_id, COUNT(*)::INT AS cnt
                      FROM dynamic_item_spec
                     GROUP BY template_id
                ),
                cat_counts AS (
                    SELECT spec_type, COUNT(*)::INT AS cnt
                      FROM category
                     WHERE spec_type IS NOT NULL
                     GROUP BY spec_type
                )
                SELECT
                    st.id,
                    st.type_key,
                    st.label_fa,
                    st.label_en,
                    st.root_category,
                    st.default_subcategory,
                    st.sheet_name,
                    st.fields_schema,
                    st.validation_rules,
                    st.description,
                    st.created_at,
                    st.updated_at,
                    COALESCE(ic.cnt, 0) AS item_count,
                    COALESCE(cc.cnt, 0) AS category_count
                  FROM spec_template st
                  LEFT JOIN item_counts ic ON ic.template_id = st.id
                  LEFT JOIN cat_counts cc ON cc.spec_type = st.type_key
                 ORDER BY st.id ASC;
                """
            )
        else:
            cur.execute(
                """
                SELECT
                    id, type_key, label_fa, label_en, root_category,
                    default_subcategory, sheet_name, fields_schema,
                    validation_rules, description, created_at, updated_at,
                    0 AS item_count, 0 AS category_count
                  FROM spec_template
                 ORDER BY id ASC;
                """
            )
        return [_format_template_row(r) for r in cur.fetchall()]


def get_spec_template_by_id(template_id: int) -> dict:
    """Return one spec_template row with usage counts, or raise 404."""
    for tpl in list_spec_templates(include_usage=True):
        if tpl["id"] == int(template_id):
            return tpl
    raise AppError("Specification template not found.", status_code=404)


def _check_template_uniqueness(
    cur,
    *,
    type_key: str,
    sheet_name: str,
    exclude_id: int | None = None,
) -> None:
    params_key: list = [type_key]
    sql_key = "SELECT id FROM spec_template WHERE LOWER(type_key) = LOWER(%s)"
    if exclude_id is not None:
        sql_key += " AND id <> %s"
        params_key.append(exclude_id)
    cur.execute(sql_key + ";", tuple(params_key))
    if cur.fetchone():
        raise AppError(
            f"A custom item type with key '{type_key}' already exists.",
            status_code=409,
        )

    params_sheet: list = [sheet_name]
    sql_sheet = "SELECT id FROM spec_template WHERE LOWER(sheet_name) = LOWER(%s)"
    if exclude_id is not None:
        sql_sheet += " AND id <> %s"
        params_sheet.append(exclude_id)
    cur.execute(sql_sheet + ";", tuple(params_sheet))
    if cur.fetchone():
        raise AppError(
            f"A custom item type with Excel sheet name '{sheet_name}' already exists.",
            status_code=409,
        )


def _validate_in_use_template_changes(
    cur,
    *,
    template_id: int,
    old_fields: list[dict],
    new_fields: list[dict],
) -> None:
    old_by_name = {f["name"]: f for f in old_fields}
    new_by_name = {f["name"]: f for f in new_fields}

    removed = [name for name in old_by_name if name not in new_by_name]
    if removed:
        raise AppError(
            f"Cannot remove existing parameter(s) ({', '.join(removed)}) while items exist for this type.",
            status_code=409,
        )

    for fname, old_f in old_by_name.items():
        new_f = new_by_name[fname]
        if new_f["kind"] != old_f["kind"]:
            raise AppError(
                f"Cannot change data type of existing parameter '{fname}' ({old_f['kind']} -> {new_f['kind']}) while items exist.",
                status_code=409,
            )

        if not old_f.get("required") and new_f.get("required"):
            cur.execute(
                """
                SELECT COUNT(*)::INT AS missing_cnt
                  FROM dynamic_item_spec
                 WHERE template_id = %s
                   AND (
                       NOT (specs ? %s)
                       OR specs->>%s IS NULL
                       OR BTRIM(specs->>%s) = ''
                   );
                """,
                (template_id, fname, fname, fname),
            )
            if cur.fetchone()["missing_cnt"] > 0:
                raise AppError(
                    f"Cannot mark parameter '{fname}' as required because existing items have no value for it.",
                    status_code=409,
                )

        if old_f["kind"] == "enum":
            old_opts = {o["value"] for o in old_f.get("options") or []}
            new_opts = {o["value"] for o in new_f.get("options") or []}
            dropped_opts = old_opts - new_opts
            if dropped_opts:
                cur.execute(
                    """
                    SELECT DISTINCT specs->>%s AS used_val
                      FROM dynamic_item_spec
                     WHERE template_id = %s
                       AND specs->>%s = ANY(%s);
                    """,
                    (fname, template_id, fname, list(dropped_opts)),
                )
                in_use = [r["used_val"] for r in cur.fetchall()]
                if in_use:
                    raise AppError(
                        f"Cannot remove option(s) ({', '.join(in_use)}) from '{fname}' because existing items use them.",
                        status_code=409,
                    )

    for fname, new_f in new_by_name.items():
        if fname not in old_by_name and new_f.get("required"):
            raise AppError(
                f"Newly added parameter '{fname}' must be optional when items already exist for this type.",
                status_code=409,
            )


def create_spec_template(data: dict) -> dict:
    """Create a dynamic spec_template and optionally auto-create its leaf category."""
    if not isinstance(data, dict):
        raise AppError("Invalid payload.")

    label_fa = normalize_persian_text(clean_text(data.get("label_fa"), max_len=100))
    if not label_fa:
        raise AppError("Persian type name (label_fa) is required.")

    label_en = clean_text(data.get("label_en"), max_len=100)
    if not label_en:
        raise AppError("English type name (label_en) is required.")

    root_category = normalize_persian_text(
        clean_text(data.get("root_category"), max_len=100)
    ) or "Mechanical"
    default_subcategory = normalize_persian_text(
        clean_text(data.get("default_subcategory"), max_len=100)
    ) or label_fa

    type_key = _normalize_type_key(data.get("type_key"), label_en)
    sheet_name = _sanitize_sheet_name(data.get("sheet_name"), label_en)
    fields = _normalize_fields_schema(data.get("fields"))
    rules = _normalize_validation_rules(data.get("validation_rules"), fields)
    description = clean_text(data.get("description"))
    auto_create_category = (
        True
        if data.get("auto_create_category") is None
        else parse_bool_param(data.get("auto_create_category"))
    )

    db = get_db()
    created_category = None
    try:
        with db.transaction() as cur:
            _check_template_uniqueness(cur, type_key=type_key, sheet_name=sheet_name)
            cur.execute(
                """
                INSERT INTO spec_template (
                    type_key,
                    label_fa,
                    label_en,
                    root_category,
                    default_subcategory,
                    sheet_name,
                    fields_schema,
                    validation_rules,
                    description
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s)
                RETURNING id;
                """,
                (
                    type_key,
                    label_fa,
                    label_en,
                    root_category,
                    default_subcategory,
                    sheet_name,
                    json.dumps(fields, ensure_ascii=False),
                    json.dumps(rules, ensure_ascii=False),
                    description,
                ),
            )
            tpl_id = int(cur.fetchone()["id"])

            if auto_create_category:
                from ims.services.category_service import resolve_or_create_category_pair

                cat_id, _, _ = resolve_or_create_category_pair(
                    cur,
                    root_category,
                    default_subcategory,
                    spec_type=type_key,
                    skip_spec_validation=True,
                )
                created_category = {
                    "id": cat_id,
                    "root_category": root_category,
                    "sub_category": default_subcategory,
                    "spec_type": type_key,
                }
    except psycopg2.Error as exc:
        raise translate_pg_error(exc) from exc

    invalidate_spec_template_cache()
    return {
        "template": get_spec_template_by_id(tpl_id),
        "created_category": created_category,
    }


def update_spec_template(template_id: int, data: dict) -> dict:
    """Update a dynamic spec_template while enforcing in-use data integrity guardrails."""
    if not isinstance(data, dict):
        raise AppError("Invalid payload.")

    db = get_db()
    try:
        with db.transaction() as cur:
            cur.execute(
                """
                SELECT
                    id,
                    type_key,
                    label_fa,
                    label_en,
                    root_category,
                    default_subcategory,
                    sheet_name,
                    fields_schema,
                    validation_rules,
                    description
                  FROM spec_template
                 WHERE id = %s
                   FOR UPDATE;
                """,
                (template_id,),
            )
            existing = cur.fetchone()
            if not existing:
                raise AppError("Specification template not found.", status_code=404)

            label_fa = normalize_persian_text(
                clean_text(data.get("label_fa") or existing["label_fa"], max_len=100)
            )
            if not label_fa:
                raise AppError("Persian type name (label_fa) is required.")

            label_en = clean_text(data.get("label_en") or existing["label_en"], max_len=100)
            if not label_en:
                raise AppError("English type name (label_en) is required.")

            root_category = normalize_persian_text(
                clean_text(data.get("root_category") or existing["root_category"], max_len=100)
            ) or existing["root_category"]
            default_subcategory = normalize_persian_text(
                clean_text(data.get("default_subcategory") or existing["default_subcategory"], max_len=100)
            ) or existing["default_subcategory"]

            raw_sheet = data["sheet_name"] if "sheet_name" in data else existing["sheet_name"]
            sheet_name = _sanitize_sheet_name(raw_sheet, label_en)
            _check_template_uniqueness(
                cur,
                type_key=existing["type_key"],
                sheet_name=sheet_name,
                exclude_id=template_id,
            )

            fields = (
                _normalize_fields_schema(data.get("fields"))
                if "fields" in data
                else list(existing["fields_schema"] or [])
            )
            rules = (
                _normalize_validation_rules(data.get("validation_rules"), fields)
                if "validation_rules" in data or "fields" in data
                else list(existing["validation_rules"] or [])
            )
            description = (
                clean_text(data.get("description"))
                if "description" in data
                else existing["description"]
            )

            cur.execute(
                "SELECT COUNT(*)::INT AS cnt FROM dynamic_item_spec WHERE template_id = %s;",
                (template_id,),
            )
            item_count = int(cur.fetchone()["cnt"])
            if item_count > 0:
                _validate_in_use_template_changes(
                    cur,
                    template_id=template_id,
                    old_fields=list(existing["fields_schema"] or []),
                    new_fields=fields,
                )

            cur.execute(
                """
                UPDATE spec_template
                   SET label_fa = %s,
                       label_en = %s,
                       root_category = %s,
                       default_subcategory = %s,
                       sheet_name = %s,
                       fields_schema = %s::jsonb,
                       validation_rules = %s::jsonb,
                       description = %s,
                       updated_at = CURRENT_TIMESTAMP
                 WHERE id = %s;
                """,
                (
                    label_fa,
                    label_en,
                    root_category,
                    default_subcategory,
                    sheet_name,
                    json.dumps(fields, ensure_ascii=False),
                    json.dumps(rules, ensure_ascii=False),
                    description,
                    template_id,
                ),
            )
    except psycopg2.Error as exc:
        raise translate_pg_error(exc) from exc

    invalidate_spec_template_cache()
    return get_spec_template_by_id(template_id)


def delete_spec_template(template_id: int) -> None:
    """Delete an unused dynamic spec_template (blocked if referenced by categories or items)."""
    db = get_db()
    try:
        with db.transaction() as cur:
            cur.execute(
                "SELECT id, type_key FROM spec_template WHERE id = %s FOR UPDATE;",
                (template_id,),
            )
            existing = cur.fetchone()
            if not existing:
                raise AppError("Specification template not found.", status_code=404)

            cur.execute(
                "SELECT COUNT(*)::INT AS cnt FROM dynamic_item_spec WHERE template_id = %s;",
                (template_id,),
            )
            if cur.fetchone()["cnt"] > 0:
                raise AppError(
                    "Cannot delete this custom item type because items already use it.",
                    status_code=409,
                )

            cur.execute(
                "SELECT COUNT(*)::INT AS cnt FROM category WHERE spec_type = %s;",
                (existing["type_key"],),
            )
            if cur.fetchone()["cnt"] > 0:
                raise AppError(
                    "Cannot delete this custom item type because subcategories reference it.",
                    status_code=409,
                )

            cur.execute("DELETE FROM spec_template WHERE id = %s;", (template_id,))
    except psycopg2.Error as exc:
        raise translate_pg_error(exc) from exc

    invalidate_spec_template_cache()
