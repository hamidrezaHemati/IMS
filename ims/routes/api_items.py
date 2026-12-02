"""Items and inventory query/CRUD API endpoints."""

from flask import Blueprint, current_app, jsonify, make_response, request, send_file
from ims.auth import excel_export_required, get_current_user, login_required
from ims.db import AppError
from ims.item_specs import get_public_schema
from ims.security import log_security_event
from ims.services import assembly_service, item_service
from ims.utils import parse_bool_param, parse_optional_int

bp = Blueprint("api_items", __name__, url_prefix="/api/items")


@bp.get("/spec-schema")
@login_required
def spec_schema():
    return jsonify(get_public_schema())


@bp.get("/assembly-bom-template")
@excel_export_required
def assembly_bom_template():
    xlsx_bytes = assembly_service.generate_assembly_bom_template_xlsx()
    resp = make_response(xlsx_bytes)
    resp.headers["Content-Type"] = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    resp.headers["Content-Disposition"] = 'attachment; filename="assembly_bom_template.xlsx"'
    return resp


@bp.post("/parse-assembly-bom")
@login_required
def parse_assembly_bom():
    uploaded = request.files.get("file")
    exclude_item_id = parse_optional_int(request.form.get("exclude_item_id"), "exclude_item_id")
    result = assembly_service.parse_assembly_bom_xlsx(
        uploaded,
        current_app.config["UPLOAD_DIR"],
        exclude_item_id=exclude_item_id,
    )
    return jsonify(result)


@bp.get("")
@login_required
def list_items():
    filters = request.args.to_dict()
    return jsonify(item_service.list_items(filters, paginate=True))


@bp.post("")
@login_required
def create_item():
    data = request.get_json(silent=True) or {}
    item = item_service.create_item(data)
    return jsonify({"item": item}), 201


@bp.get("/filter-options")
@login_required
def filter_options():
    return jsonify(item_service.get_filter_options())


@bp.get("/<int:item_id>")
@login_required
def get_item(item_id: int):
    item = item_service.get_item_detail(item_id)
    return jsonify({"item": item})


@bp.put("/<int:item_id>")
@login_required
def update_item(item_id: int):
    data = request.get_json(silent=True) or {}
    item = item_service.update_item(item_id, data)
    return jsonify({"item": item})


@bp.post("/<int:item_id>/files/<string:file_kind>")
@login_required
def upload_custom_file(item_id: int, file_kind: str):
    user = get_current_user()
    uploaded = request.files.get("file")
    item = item_service.save_custom_part_file(
        item_id=item_id,
        file_kind=file_kind,
        uploaded_file=uploaded,
        files_dir=current_app.config["ITEM_FILES_DIR"],
    )
    log_security_event(
        "FILE_UPLOADED",
        user_id=user["id"],
        user_name=user["user_name"],
        success=True,
        details=f"item_id={item_id} kind={file_kind}",
    )
    return jsonify({"item": item})


@bp.get("/<int:item_id>/files/<string:file_kind>")
@login_required
def download_custom_file(item_id: int, file_kind: str):
    user = get_current_user()
    abs_path, dl_name, mimetype = item_service.get_custom_part_file(
        item_id=item_id,
        file_kind=file_kind,
        files_dir=current_app.config["ITEM_FILES_DIR"],
    )
    force_download = parse_bool_param(request.args.get("download")) or file_kind.lower() == "step"
    log_security_event(
        "FILE_DOWNLOADED",
        user_id=user["id"],
        user_name=user["user_name"],
        success=True,
        details=f"item_id={item_id} kind={file_kind} filename={dl_name}",
    )
    return send_file(
        abs_path,
        mimetype=mimetype,
        as_attachment=force_download,
        download_name=dl_name,
    )


@bp.delete("/<int:item_id>/files/<string:file_kind>")
@login_required
def remove_custom_file(item_id: int, file_kind: str):
    user = get_current_user()
    item = item_service.delete_custom_part_file(
        item_id=item_id,
        file_kind=file_kind,
        files_dir=current_app.config["ITEM_FILES_DIR"],
    )
    log_security_event(
        "FILE_DELETED",
        user_id=user["id"],
        user_name=user["user_name"],
        success=True,
        details=f"item_id={item_id} kind={file_kind}",
    )
    return jsonify({"item": item})


@bp.post("/<int:item_id>/assemble")
@login_required
def assemble_units(item_id: int):
    user = get_current_user()
    data = request.get_json(silent=True) or {}
    serials_raw = data.get("serial_numbers")
    if serials_raw is None and data.get("serial_number") is not None:
        serials_raw = [data.get("serial_number")]
    if serials_raw is None:
        raise AppError("serial_numbers or serial_number is required.")

    result = assembly_service.assemble_item_units(
        user_id=user["id"],
        item_id=item_id,
        serial_numbers_raw=serials_raw,
        notes=data.get("notes"),
    )
    return jsonify(result), 201
