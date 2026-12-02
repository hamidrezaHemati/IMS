"""Excel export API endpoints for filtered inventory and movement reports."""

from flask import Blueprint, make_response, request
from ims.auth import excel_export_required
from ims.jalali import (
    format_jalali_date,
    format_jalali_filename_stamp,
    parse_filter_date_to_tehran_range,
)
from ims.services import export_service
from ims.utils import clean_text

bp = Blueprint("api_export", __name__, url_prefix="/api/export")


@bp.get("/inventory")
@excel_export_required
def export_inventory():
    filters = request.args.to_dict()
    xlsx_bytes = export_service.export_inventory_xlsx(filters)
    as_of_raw = clean_text(filters.get("as_of_date"))
    if as_of_raw:
        as_of_range = parse_filter_date_to_tehran_range(as_of_raw, "as_of_date")
        as_of_stamp = format_jalali_date(as_of_range[0]).replace("/", "")
        filename = f"inventory_report_as_of_{as_of_stamp}.xlsx"
    else:
        stamp = format_jalali_filename_stamp()
        filename = f"inventory_report_{stamp}.xlsx"

    resp = make_response(xlsx_bytes)
    resp.headers["Content-Type"] = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    resp.headers["Content-Disposition"] = (
        f'attachment; filename="{filename}"'
    )
    return resp


@bp.get("/transactions")
@excel_export_required
def export_transactions():
    filters = request.args.to_dict()
    xlsx_bytes = export_service.export_transactions_xlsx(filters)
    stamp = format_jalali_filename_stamp()

    resp = make_response(xlsx_bytes)
    resp.headers["Content-Type"] = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    resp.headers["Content-Disposition"] = (
        f'attachment; filename="transactions_report_{stamp}.xlsx"'
    )
    return resp
