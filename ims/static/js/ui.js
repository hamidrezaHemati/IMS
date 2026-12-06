import { apiFetch } from "./api.js";
import { formatJalaliDateTime } from "./jalali_datepicker.js";
import { formatSpecTextHtml, getSpecSchema, itemSubcategoryBadge, renderSpecDetailCards } from "./spec_ui.js";

export function escapeHtml(str) {
  if (str === null || str === undefined) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function translateServerError(msg) {
  if (!msg) return "خطای نامشخص رخ داد.";
  const text = String(msg);

  const insuffMatch = text.match(/Insufficient stock for item_id (\d+)\. Available: (\d+), requested: (\d+)/i);
  if (insuffMatch) {
    return `موجودی کافی نیست (موجود: ${insuffMatch[2]}، درخواستی: ${insuffMatch[3]}).`;
  }
  if (/Invalid username or password/i.test(text)) {
    return "نام کاربری یا رمز عبور اشتباه است.";
  }
  if (/Current password is incorrect/i.test(text)) {
    return "رمز عبور فعلی نادرست است.";
  }
  if (/username is already taken/i.test(text)) {
    return "این نام کاربری قبلاً ثبت شده است.";
  }
  if (/item with this item code already exists/i.test(text)) {
    return "قطعه دیگری با این کد قطعه قبلاً ثبت شده است.";
  }
  if (/Cannot delete this category because it still has subcategories/i.test(text)) {
    return "امکان حذف این دسته‌بندی وجود ندارد زیرا دارای زیردسته است.";
  }
  if (/Cannot delete or change this category because items are assigned/i.test(text)) {
    return "امکان حذف یا تغییر این دسته‌بندی وجود ندارد زیرا قطعاتی به آن اختصاص یافته‌اند.";
  }
  if (/would create a cycle/i.test(text) || /cannot be its own parent/i.test(text)) {
    return "سلسله‌مراتب دسته‌بندی نامعتبر است: این تغییر باعث ایجاد حلقه می‌شود.";
  }
  if (/already exists under the selected parent/i.test(text)) {
    return "دسته‌بندی با این نام در همین سطح از قبل وجود دارد.";
  }
  if (/Unit price is required for PURCHASE_IN/i.test(text)) {
    return "وارد کردن قیمت واحد برای تراکنش خرید (ورود) الزامی است.";
  }
  if (/Price must not be specified for OUT/i.test(text)) {
    return "برای تراکنش‌های خروج نباید قیمت وارد شود؛ هزینه از قیمت میانگین محاسبه می‌شود.";
  }
  if (/Only \.xlsx Excel workbooks are supported/i.test(text)) {
    return "فقط فایل‌های اکسل با پسوند .xlsx پشتیبانی می‌شوند.";
  }
  if (/Admin access is required to assign the admin role/i.test(text)) {
    return "فقط مدیر سیستم (ادمین) مجاز به اختصاص نقش ادمین به کاربر جدید است.";
  }
  if (/Admin access is required/i.test(text)) {
    return "این عملیات فقط برای مدیر سیستم (ادمین) مجاز است.";
  }
  if (/Excel export is not permitted for your role/i.test(text)) {
    return "دریافت خروجی اکسل برای نقش کاربری شما مجاز نیست.";
  }
  if (/do not have permission to perform this action/i.test(text)) {
    return "شما مجوز انجام این عملیات را ندارید.";
  }
  if (/cannot remove the admin role from your own account/i.test(text)) {
    return "امکان حذف نقش مدیر سیستم از حساب کاربری خودتان وجود ندارد.";
  }
  if (/Selected role does not exist/i.test(text)) {
    return "نقش کاربری انتخاب‌شده یافت نشد.";
  }
  if (/Washer outer diameter .* strictly greater than inner diameter/i.test(text) || /chk_washer_outer_gt_inner/i.test(text)) {
    return "قطر خارجی واشر باید اکیداً بزرگ‌تر از قطر داخلی آن باشد.";
  }
  if (/outer diameter .* strictly greater than inner diameter/i.test(text) || /chk_o_ring_outer_gt_inner/i.test(text)) {
    return "قطر خارجی اورینگ باید اکیداً بزرگ‌تر از قطر داخلی آن باشد.";
  }
  if (/valid numeric value in millimeters/i.test(text) || /\(mm\) must be greater than zero/i.test(text) || /\(mm\) is required/i.test(text)) {
    return "ابعاد مکانیکی باید به‌صورت عدد مثبت و بر حسب میلی‌متر (mm) وارد شوند.";
  }
  if (/incompatible specifications/i.test(text) || /not match item category type/i.test(text)) {
    return "مشخصات فنی واردشده با دسته‌بندی انتخابی هم‌خوانی ندارد.";
  }
  if (/Cannot change spec_type/i.test(text)) {
    return "تغییر نوع مشخصات فنی زیردسته‌ای که دارای قطعه است مجاز نیست.";
  }
  if (/already assigned to/i.test(text)) {
    return "این زیردسته به نوع قطعه دیگری اختصاص داده شده است.";
  }
  if (/valid leaf component category/i.test(text)) {
    return "قطعه باید در یکی از زیردسته‌های معتبر ثبت شود.";
  }
  if (/Serial number already exists/i.test(text) || /assembled unit with this serial number already exists/i.test(text)) {
    return "شماره سریال واردشده قبلاً در سیستم ثبت شده است.";
  }
  if (/Duplicate serial_number/i.test(text)) {
    return "در فهرست شماره‌های سریال، مقدار تکراری وجود دارد.";
  }
  if (/component relationship would create a cycle/i.test(text) || /cannot include itself as a component/i.test(text)) {
    return "ساختار زیرقطعات نامعتبر است: امکان ایجاد حلقه (وابستگی چرخشی) یا ارجاع به خود وجود ندارد.";
  }
  if (/used as a component in an assembly/i.test(text)) {
    return "این قطعه به عنوان زیرقطعه در یک یا چند اسمبلی تعریف شده و قابل حذف نیست.";
  }
  if (/serialized units have already been built/i.test(text)) {
    return "به دلیل ثبت واحدهای سریال‌دار برای این اسمبلی، حذف یا تغییر نوع آن مجاز نیست.";
  }
  if (/At least one component item is required/i.test(text)) {
    return "برای قطعه اسمبل‌شده، تعریف حداقل یک زیرقطعه الزامی است.";
  }
  if (/Invalid file extension/i.test(text)) {
    return "فرمت فایل انتخاب‌شده مجاز نیست.";
  }
  if (/Uploaded file is empty/i.test(text)) {
    return "فایل انتخاب‌شده خالی است.";
  }
  if (/At least one unique serial_number is required/i.test(text)) {
    return "وارد کردن حداقل یک شماره سریال یکتا الزامی است.";
  }
  if (/Excel file must contain Item Code and Quantity columns/i.test(text) || /Column mapping must identify both Item Code and Quantity/i.test(text)) {
    return "فایل اکسل باید شامل ستون‌های کد قطعه (item_code) و تعداد (quantity) باشد.";
  }
  if (/Password must be at least 8 characters/i.test(text)) {
    return "رمز عبور باید حداقل ۸ کاراکتر باشد.";
  }
  if (/Password must not exceed 128 characters/i.test(text)) {
    return "رمز عبور نباید بیشتر از ۱۲۸ کاراکتر باشد.";
  }
  if (/Password must contain at least one letter and one digit/i.test(text)) {
    return "رمز عبور باید حداقل شامل یک حرف انگلیسی و یک عدد باشد.";
  }
  if (/Too many failed login attempts/i.test(text)) {
    return "تعداد تلاش‌های ناموفق ورود بیش از حد مجاز است. لطفاً دقایقی دیگر دوباره تلاش کنید.";
  }
  if (/account has been deactivated/i.test(text)) {
    return "این حساب کاربری غیرفعال (مسدود) شده است. با مدیر سیستم تماس بگیرید.";
  }
  if (/cannot deactivate your own account/i.test(text)) {
    return "امکان مسدودسازی حساب کاربری خودتان وجود ندارد.";
  }
  if (/Invalid or missing CSRF token/i.test(text) || /Cross-origin request blocked/i.test(text)) {
    return "نشست امنیتی نامعتبر است؛ لطفاً صفحه را تازه‌سازی کنید.";
  }
  if (/not a valid PDF document/i.test(text)) {
    return "فایل انتخاب‌شده یک سند PDF معتبر نیست.";
  }
  if (/not a valid STEP CAD file/i.test(text)) {
    return "فایل انتخاب‌شده یک فایل سه‌بعدی STEP معتبر نیست.";
  }
  if (/not a valid Excel \(\.xlsx\) workbook/i.test(text)) {
    return "فایل انتخاب‌شده یک فایل اکسل معتبر (.xlsx) نیست.";
  }
  if (/Cannot delete this custom item type because items already use it/i.test(text) || /Cannot delete specification template .* items reference it/i.test(text)) {
    return "امکان حذف این نوع قطعه سفارشی وجود ندارد زیرا قطعاتی با این نوع در انبار ثبت شده‌اند.";
  }
  if (/Cannot delete this custom item type because subcategories reference it/i.test(text) || /Cannot delete specification template .* categories reference it/i.test(text)) {
    return "امکان حذف این نوع قطعه وجود ندارد زیرا زیردسته‌هایی به آن متصل هستند.";
  }
  if (/Cannot remove existing parameter/i.test(text)) {
    return "به دلیل وجود قطعات ثبت‌شده برای این نوع، حذف پارامترهای قبلی مجاز نیست.";
  }
  if (/Cannot change data type of existing parameter/i.test(text)) {
    return "به دلیل وجود قطعات ثبت‌شده، تغییر نوع داده پارامترهای قبلی مجاز نیست.";
  }
  if (/must be optional when items already exist/i.test(text)) {
    return "پارامتر جدید روی نوع قطعه‌ای که از قبل کالا دارد باید اختیاری باشد.";
  }
  if (/Cannot mark parameter .* as required because existing items have no value/i.test(text)) {
    return "برخی قطعات ثبت‌شده برای این پارامتر مقدار ندارند و اجباری‌کردن آن مجاز نیست.";
  }
  if (/Cannot remove option\(s\).*because existing items use them/i.test(text)) {
    return "گزینه‌هایی که در قطعات ثبت‌شده استفاده شده‌اند قابل حذف نیستند.";
  }
  if (/conflicts with a reserved or built-in sheet name/i.test(text) || /Excel sheet name .* already exists/i.test(text)) {
    return "نام کاربرگ اکسل انتخابی تکراری یا رزروشده است.";
  }
  if (/must be strictly greater than/i.test(text)) {
    return `مقدار واردشده باید از مقدار متناظر اکیداً بزرگ‌تر باشد (${text}).`;
  }
  if (/must be greater than or equal to/i.test(text)) {
    return `مقدار واردشده باید بزرگ‌تر یا مساوی مقدار متناظر باشد (${text}).`;
  }
  return text;
}

export function isCurrentUserAdmin() {
  return document.body && document.body.dataset.isAdmin === "true";
}

export function canExportExcel() {
  if (!document.body || document.body.dataset.canExportExcel === undefined) {
    return isCurrentUserAdmin();
  }
  return document.body.dataset.canExportExcel === "true";
}

export function canManageCategories() {
  if (!document.body || document.body.dataset.canManageCategories === undefined) {
    return isCurrentUserAdmin();
  }
  return document.body.dataset.canManageCategories === "true";
}

export function isOwnTransactionsOnly() {
  return Boolean(document.body && document.body.dataset.ownTxOnly === "true");
}

export function roleLabel(roleName) {
  const key = String(roleName || "").toLowerCase();
  if (key === "admin") return "مدیر سیستم";
  if (key === "warehouse_manager") return "مدیر انبار";
  if (key === "accountant") return "حسابدار";
  if (key === "employee") return "کارمند";
  return roleName || "نامشخص";
}

export function roleBadgeClass(roleName) {
  const key = String(roleName || "").toLowerCase();
  if (key === "admin") return "badge-success";
  if (key === "warehouse_manager") return "badge-info";
  if (key === "accountant") return "badge-warning";
  return "badge-neutral";
}

export function fmtQty(val) {
  if (val === null || val === undefined) return "—";
  return Number(val).toLocaleString("en-US");
}

export function fmtNumber(val) {
  if (val === null || val === undefined || val === "") return "—";
  const num = Number(val);
  if (Number.isNaN(num)) return "—";
  return num.toLocaleString("en-US", {
    minimumFractionDigits: 0,
    maximumFractionDigits: 4,
  });
}

export function fmtCost(val, fallback = "نامشخص") {
  if (val === null || val === undefined || val === "") return fallback;
  const num = Number(val);
  if (Number.isNaN(num)) return fallback;
  return `${fmtNumber(num)} ریال`;
}

export function fmtToman(val, fallback = "نامشخص") {
  if (val === null || val === undefined || val === "") return fallback;
  const num = Number(val);
  if (Number.isNaN(num)) return fallback;
  return `${fmtNumber(num / 10)} تومان`;
}

export function fmtPriceInline(val, fallback = "نامشخص") {
  if (val === null || val === undefined || val === "") return fallback;
  const num = Number(val);
  if (Number.isNaN(num)) return fallback;
  return `${fmtNumber(num)} ریال (${fmtNumber(num / 10)} تومان)`;
}

export function fmtPriceHtml(val, fallback = "نامشخص") {
  if (val === null || val === undefined || val === "") {
    return `<span class="text-muted">${escapeHtml(fallback)}</span>`;
  }
  const num = Number(val);
  if (Number.isNaN(num)) {
    return `<span class="text-muted">${escapeHtml(fallback)}</span>`;
  }
  return `<span class="price-display num"><span class="price-rial">${fmtNumber(num)} ریال</span><span class="price-toman">${fmtNumber(num / 10)} تومان</span></span>`;
}

export function rialToTomanDisplay(rawVal) {
  if (rawVal === null || rawVal === undefined || String(rawVal).trim() === "") {
    return "";
  }
  const num = Number(rawVal);
  if (Number.isNaN(num) || num < 0) {
    return "مبلغ نامعتبر";
  }
  return `معادل: ${fmtNumber(num / 10)} تومان`;
}

export function fmtDate(isoOrJalali) {
  if (!isoOrJalali) return "—";
  const text = String(isoOrJalali).trim();
  const jalaliMatch = text.match(/^(\d{4}\/\d{2}\/\d{2})(?:[ T](\d{2}:\d{2})(?::\d{2})?)?$/);
  if (jalaliMatch) {
    return jalaliMatch[2] ? `${jalaliMatch[1]} ${jalaliMatch[2]}` : jalaliMatch[1];
  }
  return formatJalaliDateTime(text, false);
}

export const TX_TYPE_LABELS = {
  OPENING: "موجودی اولیه",
  PURCHASE_IN: "خرید (ورود)",
  OUT: "خروج کالا",
  SCRAP_OUT: "خروج ضایعات",
  ADJUSTMENT_IN: "تعدیل افزایشی",
  ADJUSTMENT_OUT: "تعدیل کاهشی",
  ASSEMBLY_IN: "تولید اسمبلی",
  ASSEMBLY_OUT: "مصرف در اسمبلی",
};

export const OUTGOING_TX_TYPES = new Set([
  "OUT",
  "SCRAP_OUT",
  "ADJUSTMENT_OUT",
  "ASSEMBLY_OUT",
]);

export function isOutgoingTxType(txType) {
  return OUTGOING_TX_TYPES.has(String(txType || "").trim().toUpperCase());
}

export function fmtSignedTxQty(val, txType) {
  if (val === null || val === undefined) return "—";
  const absVal = Math.abs(Number(val));
  if (Number.isNaN(absVal)) return "—";
  const sign = isOutgoingTxType(txType) ? "-" : "+";
  return `${sign}${absVal.toLocaleString("en-US")}`;
}

export function fmtSignedTxQtyHtml(val, txType) {
  if (val === null || val === undefined) return "—";
  const absVal = Math.abs(Number(val));
  if (Number.isNaN(absVal)) return "—";
  const outgoing = isOutgoingTxType(txType);
  const sign = outgoing ? "-" : "+";
  const cls = outgoing ? "text-danger" : "text-success";
  return `<bdi dir="ltr" class="bidi-ltr bidi-nowrap num ${cls}"><strong>${sign}${absVal.toLocaleString("en-US")}</strong></bdi>`;
}

export function txTypeLabel(txType) {
  return TX_TYPE_LABELS[txType] || txType;
}

export function txTypeBadge(txType) {
  const map = {
    OPENING: "badge-info",
    PURCHASE_IN: "badge-success",
    ADJUSTMENT_IN: "badge-success",
    ASSEMBLY_IN: "badge-success",
    OUT: "badge-warning",
    ASSEMBLY_OUT: "badge-warning",
    SCRAP_OUT: "badge-danger",
    ADJUSTMENT_OUT: "badge-danger",
  };
  const cls = map[txType] || "badge-neutral";
  return `<span class="badge ${cls}">${escapeHtml(txTypeLabel(txType))}</span>`;
}

export function stockBadge(qty) {
  const n = Number(qty || 0);
  if (n === 0) return `<span class="badge badge-danger num">0 (ناموجود)</span>`;
  return `<span class="badge badge-stock-accent num">${fmtQty(n)}</span>`;
}

export function toast(message, type = "info", duration = 4000) {
  let container = document.getElementById("toast-container");
  if (!container) {
    container = document.createElement("div");
    container.id = "toast-container";
    container.className = "toast-container";
    document.body.appendChild(container);
  }
  const el = document.createElement("div");
  el.className = `toast toast-${type}`;
  el.innerHTML = `<span>${escapeHtml(translateServerError(message))}</span>`;
  container.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, duration);
}

export function renderPagination(container, page, totalPages, total, onPageChange) {
  if (!container) return;
  container.innerHTML = `
    <span class="text-secondary">
      صفحه <strong class="num">${page}</strong> از <strong class="num">${totalPages}</strong>
      (مجموع <span class="num">${fmtQty(total)}</span> رکورد)
    </span>
    <div class="pagination-controls">
      <button class="btn btn-sm" data-page="1" ${page <= 1 ? "disabled" : ""}>اولین</button>
      <button class="btn btn-sm" data-page="${page - 1}" ${page <= 1 ? "disabled" : ""}>قبلی</button>
      <button class="btn btn-sm" data-page="${page + 1}" ${page >= totalPages ? "disabled" : ""}>بعدی</button>
      <button class="btn btn-sm" data-page="${totalPages}" ${page >= totalPages ? "disabled" : ""}>آخرین</button>
    </div>
  `;
  container.querySelectorAll("button[data-page]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = Number(btn.dataset.page);
      if (target >= 1 && target <= totalPages && target !== page) {
        onPageChange(target);
      }
    });
  });
}

export function populateCategorySelects(parentSelect, childSelect, categories, includeAll = true) {
  if (!parentSelect) return;
  const roots = categories.filter((c) => c.parent_id === null);
  const children = categories.filter((c) => c.parent_id !== null);

  parentSelect.innerHTML = includeAll
    ? `<option value="">همه دسته‌بندی‌ها</option>`
    : `<option value="">انتخاب دسته‌بندی...</option>`;

  roots.forEach((cat) => {
    const opt = document.createElement("option");
    opt.value = cat.id;
    opt.textContent = cat.name;
    parentSelect.appendChild(opt);
  });

  const refreshChildren = () => {
    if (!childSelect) return;
    const parentId = parentSelect.value ? Number(parentSelect.value) : null;
    const filtered = parentId
      ? categories.filter((c) => c.root_id === parentId && c.id !== parentId)
      : children;

    childSelect.innerHTML = includeAll
      ? `<option value="">همه زیردسته‌ها</option>`
      : `<option value="">بدون زیردسته (استفاده از دسته اصلی)</option>`;

    filtered.forEach((sub) => {
      const opt = document.createElement("option");
      opt.value = sub.id;
      opt.textContent = parentId ? sub.name : sub.full_path;
      childSelect.appendChild(opt);
    });
  };

  refreshChildren();
  parentSelect.addEventListener("change", refreshChildren);
  return refreshChildren;
}

export function openModal({ title, bodyHtml, footerHtml = "", large = false }) {
  closeModal();
  const backdrop = document.createElement("div");
  backdrop.id = "active-modal-backdrop";
  backdrop.className = "modal-backdrop";
  backdrop.innerHTML = `
    <div class="modal-card ${large ? "modal-lg" : ""}" role="dialog" aria-modal="true">
      <div class="modal-header">
        <h3 class="card-title">${escapeHtml(title)}</h3>
        <button type="button" class="btn btn-sm btn-ghost" data-modal-close aria-label="بستن">✕</button>
      </div>
      <div class="modal-body">${bodyHtml}</div>
      ${footerHtml ? `<div class="modal-footer">${footerHtml}</div>` : ""}
    </div>
  `;

  document.body.appendChild(backdrop);
  backdrop.addEventListener("click", (e) => {
    if (e.target === backdrop || e.target.closest("[data-modal-close]")) {
      closeModal();
    }
  });
  return backdrop;
}

export function closeModal() {
  const existing = document.getElementById("active-modal-backdrop");
  if (existing) existing.remove();
}

export async function openItemDetailModal(itemId) {
  const modal = openModal({
    title: "مشخصات و سوابق قطعه",
    bodyHtml: `<div class="empty-state">در حال بارگذاری اطلاعات قطعه...</div>`,
    large: true,
  });

  try {
    const [data] = await Promise.all([apiFetch(`/api/items/${itemId}`), getSpecSchema()]);
    const item = data.item;
    const headerTitle = modal.querySelector(".modal-header .card-title");
    if (headerTitle) {
      headerTitle.innerHTML = item.display_name && item.display_name !== item.item_code
        ? `<span class="mono">${escapeHtml(item.item_code)}</span> — ${formatSpecTextHtml(item.display_name)}`
        : `<span class="mono">${escapeHtml(item.item_code)}</span>`;
    }

    const txRows = (item.transactions || [])
      .map(
        (t) => `
      <tr>
        <td class="text-muted ltr">${escapeHtml(fmtDate(t.created_at_jalali || t.created_at))}</td>
        <td>${txTypeBadge(t.transaction_type)}</td>
        <td class="text-right num">${fmtSignedTxQtyHtml(t.quantity, t.transaction_type)}</td>
        <td class="text-right num ltr">${fmtQty(t.stock_before)} → <strong>${fmtQty(t.stock_after)}</strong></td>
        <td class="text-right num">${fmtPriceHtml(t.price, "—")}</td>
        <td class="text-right num">${fmtPriceHtml(t.unit_cost_snapshot, "نامشخص")}</td>
        <td class="text-right num">${fmtPriceHtml(t.transaction_cost_snapshot, "نامشخص")}</td>
        <td>${escapeHtml(t.user_name)}</td>
        <td class="text-secondary">${escapeHtml(t.description || "—")}</td>
      </tr>
    `
      )
      .join("");

    const specCardsHtml = renderSpecDetailCards(item);
    let customFilesSectionHtml = "";
    if (item.item_type === "custom_part") {
      const specs = item.specs || {};
      customFilesSectionHtml = `
        <div class="alert" style="margin-bottom:16px;display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
          <strong>فایل‌های طراحی مهندسی:</strong>
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
            ${
              specs.has_pdf
                ? `<a class="btn btn-sm btn-primary" target="_blank" href="/api/items/${item.id}/files/pdf">مشاهده PDF</a>
                   <a class="btn btn-sm" href="/api/items/${item.id}/files/pdf?download=1">دانلود PDF (${escapeHtml(specs.pdf_original_name || "drawing.pdf")})</a>`
                : `<span class="badge badge-neutral">بدون PDF</span>`
            }
            ${
              specs.has_step
                ? `<a class="btn btn-sm btn-accent" href="/api/items/${item.id}/files/step">دانلود فایل STEP (${escapeHtml(specs.step_original_name || "model.step")})</a>`
                : `<span class="badge badge-neutral">بدون STEP</span>`
            }
          </div>
        </div>`;
    }

    let assemblySectionHtml = "";
    if (item.item_type === "assembled_item") {
      const comps = item.components || [];
      const units = item.units || [];
      const est = item.assembly_cost_estimate || {};

      const compRowsHtml = comps.length
        ? comps
            .map(
              (c) => `
            <tr class="clickable" data-detail-item-id="${c.component_item_id}">
              <td class="mono"><strong>${escapeHtml(c.item_code)}</strong></td>
              <td>${formatSpecTextHtml(c.display_name || c.spec_summary)}</td>
              <td class="text-right num"><strong>${fmtQty(c.required_quantity)}</strong></td>
              <td class="text-right">${stockBadge(c.available_quantity)}</td>
              <td class="text-right num">${fmtPriceHtml(c.weighted_avg_cost, "نامشخص")}</td>
              <td class="text-right num">${fmtPriceHtml(c.line_wac_cost, "نامشخص")}</td>
            </tr>`
            )
            .join("")
        : `<tr><td colspan="6" class="empty-state">زیرقطعه‌ای برای این اسمبلی تعریف نشده است.</td></tr>`;

      const unitStatusBadge = (st) => {
        if (st === "IN_STOCK") return `<span class="badge badge-success">موجود در انبار</span>`;
        if (st === "SCRAPPED") return `<span class="badge badge-danger">ضایعات</span>`;
        return `<span class="badge badge-warning">خارج‌شده</span>`;
      };

      const unitRowsHtml = units.length
        ? units
            .map(
              (u) => `
            <tr>
              <td class="mono ltr"><strong>${escapeHtml(u.serial_number)}</strong></td>
              <td>${unitStatusBadge(u.status)}</td>
              <td class="text-right num">${fmtPriceHtml(u.unit_cost, "نامشخص")}</td>
              <td class="text-muted ltr">${escapeHtml(fmtDate(u.created_at_jalali || u.created_at))}</td>
              <td class="text-secondary">${escapeHtml(u.notes || "—")}</td>
              <td class="text-right" style="white-space:nowrap;">
                ${
                  u.status === "IN_STOCK"
                    ? `<button type="button" class="btn btn-sm" data-unit-tx="OUT" data-unit-serial="${escapeHtml(u.serial_number)}">خروج</button>
                       <button type="button" class="btn btn-sm" data-unit-tx="SCRAP_OUT" data-unit-serial="${escapeHtml(u.serial_number)}">ضایعات</button>`
                    : `<span class="text-muted">—</span>`
                }
              </td>
            </tr>`
            )
            .join("")
        : `<tr><td colspan="6" class="empty-state">هنوز هیچ واحد سریال‌داری برای این اسمبلی ساخته نشده است.</td></tr>`;

      assemblySectionHtml = `
        <div style="margin-bottom:18px;padding:12px;border:1px solid var(--border-color);border-radius:var(--radius-sm);background:var(--bg-subtle);">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-bottom:10px;">
            <div>
              <h4 style="font-size:0.95rem;margin:0;">ساختار زیرقطعات اسمبلی (BOM) و واحدهای سریال‌دار</h4>
              <div class="text-secondary" style="font-size:0.82rem;margin-top:2px;">
                بهای برآوردی هر واحد: <strong>${escapeHtml(fmtPriceInline(est.unit_cost, "نامشخص"))}</strong>
                • حداکثر قابل ساخت با موجودی فعلی: <strong class="num">${fmtQty(est.max_buildable_units || 0)}</strong>
              </div>
            </div>
            <button type="button" id="detail-build-asm-btn" class="btn btn-sm btn-primary" ${
              !comps.length ? "disabled" : ""
            }>+ ثبت ساخت اسمبلی (واحد سریال‌دار)</button>
          </div>
          <div class="table-wrap" style="background:var(--brand-white);border:1px solid var(--border-color);border-radius:var(--radius-sm);margin-bottom:12px;">
            <table class="table">
              <thead>
                <tr>
                  <th>کد زیرقطعه</th>
                  <th>نام / مشخصات</th>
                  <th class="text-right">تعداد در واحد</th>
                  <th class="text-right">موجودی فعلی</th>
                  <th class="text-right">قیمت میانگین</th>
                  <th class="text-right">جمع هزینه</th>
                </tr>
              </thead>
              <tbody>${compRowsHtml}</tbody>
            </table>
          </div>
          <div style="font-weight:700;font-size:0.86rem;margin-bottom:6px;">واحدهای سریال‌دار ثبت‌شده (${fmtQty(units.length)})</div>
          <div class="table-wrap" style="background:var(--brand-white);border:1px solid var(--border-color);border-radius:var(--radius-sm);max-height:220px;overflow-y:auto;">
            <table class="table">
              <thead>
                <tr>
                  <th>شماره سریال</th>
                  <th>وضعیت</th>
                  <th class="text-right">قیمت تمام‌شده</th>
                  <th>تاریخ ساخت</th>
                  <th>یادداشت</th>
                  <th class="text-right">عملیات</th>
                </tr>
              </thead>
              <tbody>${unitRowsHtml}</tbody>
            </table>
          </div>
        </div>`;
    }

    const body = modal.querySelector(".modal-body");
    body.innerHTML = `
      <div class="spec-grid" style="margin-bottom: 16px;">
        <div class="spec-item">
          <div class="spec-label">دسته‌بندی</div>
          <div class="spec-val">${escapeHtml(item.category_name || "—")}</div>
        </div>
        <div class="spec-item">
          <div class="spec-label">نوع</div>
          <div class="spec-val">${itemSubcategoryBadge(item.subcategory_name, item.item_type)}</div>
        </div>
        <div class="spec-item">
          <div class="spec-label">موجودی فعلی</div>
          <div class="spec-val num" style="font-size:1.05rem;">${stockBadge(item.quantity)}</div>
        </div>
        <div class="spec-item">
          <div class="spec-label">قیمت میانگین</div>
          <div class="spec-val num">${fmtPriceHtml(item.weighted_avg_cost, "نامشخص")}</div>
        </div>
        <div class="spec-item">
          <div class="spec-label">آخرین قیمت خرید</div>
          <div class="spec-val num">${fmtPriceHtml(item.last_purchase_cost, "نامشخص")}</div>
        </div>
        <div class="spec-item">
          <div class="spec-label">ارزش کل (بر مبنای قیمت میانگین)</div>
          <div class="spec-val num">${fmtPriceHtml(item.total_wac_value, "نامشخص")}</div>
        </div>
        <div class="spec-item">
          <div class="spec-label">محل نگهداری</div>
          <div class="spec-val">${escapeHtml(item.location)}</div>
        </div>
        ${specCardsHtml}
      </div>

      ${customFilesSectionHtml}
      ${assemblySectionHtml}

      ${
        item.description
          ? `<div class="alert" style="margin-bottom: 16px;"><strong>توضیحات:</strong> ${escapeHtml(
              item.description
            )}</div>`
          : ""
      }

      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px;gap:8px;flex-wrap:wrap;">
        <h4 style="font-size:0.95rem;">${isOwnTransactionsOnly() ? "تاریخچه گردش‌های ثبت‌شده شما برای این قطعه" : "تاریخچه گردش‌های اخیر قطعه"}</h4>
        <a class="btn btn-sm btn-primary" href="/transactions/new?item_code=${encodeURIComponent(item.item_code)}">
          ثبت تراکنش برای این قطعه
        </a>
      </div>
      ${
        txRows
          ? `<div class="table-wrap">
               <table class="table">
                 <thead>
                   <tr>
                     <th>تاریخ</th>
                     <th>نوع</th>
                     <th class="text-right">تعداد</th>
                     <th class="text-right">موجودی</th>
                     <th class="text-right">قیمت</th>
                     <th class="text-right">بهای واحد</th>
                     <th class="text-right">جمع ارزش</th>
                     <th>کاربر</th>
                     <th>توضیحات</th>
                   </tr>
                 </thead>
                 <tbody>${txRows}</tbody>
               </table>
             </div>`
          : `<div class="empty-state">${isOwnTransactionsOnly() ? "هنوز تراکنشی توسط شما برای این قطعه ثبت نشده است." : "هنوز هیچ تراکنشی برای این قطعه ثبت نشده است."}</div>`
      }
    `;

    const buildBtn = body.querySelector("#detail-build-asm-btn");
    if (buildBtn) {
      buildBtn.addEventListener("click", async () => {
        const { openBuildAssemblyModal } = await import("./modals.js");
        await openBuildAssemblyModal({
          item,
          onBuilt: () => openItemDetailModal(item.id),
        });
      });
    }

    body.querySelectorAll("[data-detail-item-id]").forEach((row) => {
      row.addEventListener("click", () => openItemDetailModal(Number(row.dataset.detailItemId)));
    });

    body.querySelectorAll("[data-unit-tx]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const txType = btn.dataset.unitTx;
        const serial = btn.dataset.unitSerial;
        const label = txType === "SCRAP_OUT" ? "ضایعات" : "خروج از انبار";
        if (!confirm(`آیا وضعیت واحد با شماره سریال "${serial}" به عنوان «${label}» ثبت و از موجودی کسر شود؟`)) {
          return;
        }
        try {
          await apiFetch("/api/transactions", {
            method: "POST",
            body: {
              item_id: item.id,
              transaction_type: txType,
              quantity: 1,
              serial_numbers: [serial],
            },
          });
          toast(`واحد ${serial} با تراکنش ${txTypeLabel(txType)} ثبت شد.`, "success");
          window.dispatchEvent(new CustomEvent("ims:inventory-changed"));
          await openItemDetailModal(item.id);
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
  } catch (err) {
    const body = modal.querySelector(".modal-body");
    if (body) {
      body.innerHTML = `<div class="alert alert-danger">${escapeHtml(translateServerError(err.message))}</div>`;
    }
  }
}
