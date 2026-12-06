"""Admin API endpoints for dynamic user-defined item specification templates."""

from flask import Blueprint, jsonify, request
from ims.auth import admin_required, get_current_user, login_required
from ims.item_specs import SPEC_DEFINITIONS, SPEC_TYPES_ORDER
from ims.security import log_security_event
from ims.services import spec_template_service

bp = Blueprint("api_spec_templates", __name__, url_prefix="/api/spec-templates")


@bp.get("")
@login_required
def list_spec_templates():
    templates = spec_template_service.list_spec_templates(include_usage=True)
    builtin_types = [
        {
            "key": k,
            "label_fa": SPEC_DEFINITIONS[k]["label_fa"],
            "label_en": SPEC_DEFINITIONS[k]["label_en"],
            "root_category": SPEC_DEFINITIONS[k]["root_category"],
            "default_subcategory": SPEC_DEFINITIONS[k]["default_subcategory"],
            "sheet_name": SPEC_DEFINITIONS[k]["sheet_name"],
            "fields": [
                {
                    "name": f["name"],
                    "label_fa": f["label_fa"],
                    "label_en": f["label_en"],
                    "kind": f["kind"],
                    "unit": f.get("unit"),
                    "required": bool(f.get("required")),
                }
                for f in SPEC_DEFINITIONS[k]["fields"]
            ],
        }
        for k in SPEC_TYPES_ORDER
    ]
    return jsonify({"templates": templates, "builtin_types": builtin_types})


@bp.post("")
@admin_required
def create_spec_template():
    actor = get_current_user()
    data = request.get_json(silent=True) or {}
    result = spec_template_service.create_spec_template(data)
    tpl = result["template"]
    log_security_event(
        "SPEC_TEMPLATE_CREATED",
        user_id=actor["id"],
        user_name=actor["user_name"],
        success=True,
        details=f"Created template {tpl['type_key']} ({tpl['label_en']})",
    )
    return jsonify(result), 201


@bp.put("/<int:template_id>")
@admin_required
def update_spec_template(template_id: int):
    actor = get_current_user()
    data = request.get_json(silent=True) or {}
    tpl = spec_template_service.update_spec_template(template_id, data)
    log_security_event(
        "SPEC_TEMPLATE_UPDATED",
        user_id=actor["id"],
        user_name=actor["user_name"],
        success=True,
        details=f"Updated template {tpl['type_key']} (id={template_id})",
    )
    return jsonify({"template": tpl})


@bp.delete("/<int:template_id>")
@admin_required
def delete_spec_template(template_id: int):
    actor = get_current_user()
    spec_template_service.delete_spec_template(template_id)
    log_security_event(
        "SPEC_TEMPLATE_DELETED",
        user_id=actor["id"],
        user_name=actor["user_name"],
        success=True,
        details=f"Deleted template id={template_id}",
    )
    return jsonify({"ok": True})
