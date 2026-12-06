import { apiFetch, buildQuery } from "./api.js";
import { canExportExcel, escapeHtml, fmtPriceInline, fmtQty, stockBadge, toast } from "./ui.js";

let _schemaCache = null;
let _schemaPromise = null;

export async function getSpecSchema() {
  if (_schemaCache) return _schemaCache;
  if (!_schemaPromise) {
    _schemaPromise = apiFetch("/api/items/spec-schema").then((data) => {
      _schemaCache = data;
      return data;
    });
  }
  return _schemaPromise;
}

export function getCachedSpecSchema() {
  return _schemaCache;
}

function specBadgeClass(itemType) {
  if (itemType === "electronic_item") return "badge-info";
  if (itemType === "custom_part") return "badge-warning";
  if (itemType === "assembled_item") return "badge-success";
  return "badge-neutral";
}

export function itemTypeBadge(itemType, labelFa = null) {
  const cls = specBadgeClass(itemType);
  const def = _schemaCache && _schemaCache.types ? _schemaCache.types[itemType] : null;
  const label = labelFa || (def ? def.label_fa : itemType || "نامشخص");
  return `<span class="badge ${cls}">${escapeHtml(label)}</span>`;
}

export function itemSubcategoryBadge(subcategoryName, itemType = null) {
  if (!subcategoryName) {
    return `<span class="text-muted">—</span>`;
  }
  const cls = specBadgeClass(itemType);
  return `<span class="badge ${cls}">${escapeHtml(subcategoryName)}</span>`;
}

export function customFileBadgesHtml(item) {
  if (!item || item.item_type !== "custom_part" || !item.specs) return "";
  const badges = [];
  if (item.specs.has_pdf) {
    badges.push(`<span class="badge badge-info">PDF</span>`);
  }
  if (item.specs.has_step) {
    badges.push(`<span class="badge badge-warning">STEP</span>`);
  }
  return badges.join(" ");
}

const PERSIAN_CHAR_RE = /[\u0600-\u06FF]/;
const PERSIAN_PREFIX_RE = /^([\u0600-\u06FF][\u0600-\u06FF\s\u200c]*:\s*)(.+)$/;
const INLINE_LTR_RUN_RE =
  /\([^()\u0600-\u06FF]*[A-Za-z0-9ΩΩµμ][^()\u0600-\u06FF]*\)|[0-9]+(?:[.,/-][0-9]+)*(?:\s*[A-Za-zΩΩµμ%°±]+(?:\/[A-Za-z0-9]+)*)*(?:\s*\([^()\u0600-\u06FF]+\))?|[A-Za-z][A-Za-z0-9._/+-]*(?:\s+[A-Za-z0-9._/+-]+)*(?:\s*\([^()\u0600-\u06FF]+\))?/g;

function wrapLtrIsolate(text) {
  const cls = text.length <= 28 ? "bidi-ltr bidi-nowrap" : "bidi-ltr";
  return `<bdi dir="ltr" class="${cls}">${escapeHtml(text)}</bdi>`;
}

function formatBidiSegmentHtml(segment) {
  const seg = String(segment || "").trim();
  if (!seg) return "";

  const prefixMatch = seg.match(PERSIAN_PREFIX_RE);
  if (prefixMatch) {
    return `${escapeHtml(prefixMatch[1])}${formatBidiSegmentHtml(prefixMatch[2])}`;
  }

  if (!PERSIAN_CHAR_RE.test(seg)) {
    return wrapLtrIsolate(seg);
  }

  let out = "";
  let lastIndex = 0;
  INLINE_LTR_RUN_RE.lastIndex = 0;
  let m;
  while ((m = INLINE_LTR_RUN_RE.exec(seg)) !== null) {
    const token = m[0];
    if (m.index > lastIndex) {
      out += escapeHtml(seg.slice(lastIndex, m.index));
    }
    out += wrapLtrIsolate(token);
    lastIndex = m.index + token.length;
  }
  if (lastIndex < seg.length) {
    out += escapeHtml(seg.slice(lastIndex));
  }
  return out;
}

export function formatSpecTextHtml(rawText) {
  if (rawText === null || rawText === undefined) return "—";
  const text = String(rawText).trim();
  if (!text || text === "—") return "—";
  return text
    .split(" • ")
    .map((part) => formatBidiSegmentHtml(part))
    .join(" • ");
}

export function formatMm(val) {
  if (val === null || val === undefined || val === "") return "";
  const num = Number(val);
  if (Number.isNaN(num)) return String(val);
  return String(Number(num.toFixed(3)));
}

function normalizeDigitsJS(str) {
  if (str === null || str === undefined) return "";
  return String(str)
    .replace(/[۰-۹]/g, (ch) => String(ch.charCodeAt(0) - 0x06f0))
    .replace(/[٠-٩]/g, (ch) => String(ch.charCodeAt(0) - 0x0660));
}

export function resolveSpecContextFromCategory(categoryObj, allCategories = []) {
  if (!categoryObj) {
    return { isLeaf: false, specType: null, rootName: null };
  }
  const rootCat =
    allCategories.find((c) => c.id === categoryObj.root_id) ||
    (categoryObj.parent_id === null ? categoryObj : null);
  const rootName = rootCat ? rootCat.name : categoryObj.root_name || null;
  const isLeaf = categoryObj.parent_id !== null && (categoryObj.child_count || 0) === 0;
  return {
    isLeaf,
    specType: categoryObj.spec_type || null,
    rootName,
  };
}

function updateORingCrossSectionPreview(container) {
  const innerEl = container.querySelector('[data-spec-field="inner_diameter"]');
  const outerEl = container.querySelector('[data-spec-field="outer_diameter"]');
  const csEl = container.querySelector('[data-spec-computed="cross_section"]');
  if (!innerEl || !outerEl || !csEl) return;

  const innerStr = normalizeDigitsJS(innerEl.value).trim();
  const outerStr = normalizeDigitsJS(outerEl.value).trim();
  if (!innerStr || !outerStr) {
    csEl.value = "";
    csEl.classList.remove("is-invalid-field");
    return;
  }

  const inner = Number(innerStr);
  const outer = Number(outerStr);
  if (Number.isNaN(inner) || Number.isNaN(outer) || inner <= 0 || outer <= inner) {
    csEl.value = "نامعتبر (قطر خارجی باید بزرگ‌تر از داخلی باشد)";
    csEl.classList.add("is-invalid-field");
    return;
  }

  const cs = (outer - inner) / 2;
  csEl.value = formatMm(cs);
  csEl.classList.remove("is-invalid-field");
}

function renderCustomPartFilesEditor(specs = {}, itemId = null) {
  const pdfLink = specs.has_pdf && itemId
    ? `<a href="/api/items/${itemId}/files/pdf" target="_blank" class="btn btn-sm">مشاهده فعلی: ${escapeHtml(specs.pdf_original_name || "PDF")}</a>`
    : specs.has_pdf
      ? `<span class="badge badge-info">${escapeHtml(specs.pdf_original_name || "PDF موجود")}</span>`
      : `<span class="text-muted" style="font-size:0.8rem;">فایل PDF ثبت نشده است</span>`;

  const stepLink = specs.has_step && itemId
    ? `<a href="/api/items/${itemId}/files/step" class="btn btn-sm">دانلود فعلی: ${escapeHtml(specs.step_original_name || "STEP")}</a>`
    : specs.has_step
      ? `<span class="badge badge-warning">${escapeHtml(specs.step_original_name || "STEP موجود")}</span>`
      : `<span class="text-muted" style="font-size:0.8rem;">فایل STEP ثبت نشده است</span>`;

  return `
    <div class="field" style="grid-column:1 / -1;border:1px solid var(--border-color);border-radius:var(--radius-sm);padding:12px;background:var(--bg-subtle);gap:10px;">
      <div style="font-weight:700;font-size:0.88rem;">فایل‌های طراحی مهندسی (اختیاری — PDF و STEP)</div>
      <div class="form-grid">
        <div class="field">
          <label for="m-spec-file-pdf">نقشه دوبعدی PDF (.pdf)</label>
          <input id="m-spec-file-pdf" type="file" accept=".pdf,application/pdf" class="input" data-custom-file="pdf">
          <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-top:4px;">
            ${pdfLink}
            ${specs.has_pdf
      ? `<label class="checkbox-row" style="min-height:28px;font-size:0.8rem;"><input type="checkbox" data-remove-file="pdf"><span>حذف فایل PDF فعلی</span></label>`
      : ""
    }
          </div>
        </div>
        <div class="field">
          <label for="m-spec-file-step">فایل سه‌بعدی STEP (.step / .stp)</label>
          <input id="m-spec-file-step" type="file" accept=".step,.stp" class="input" data-custom-file="step">
          <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-top:4px;">
            ${stepLink}
            ${specs.has_step
      ? `<label class="checkbox-row" style="min-height:28px;font-size:0.8rem;"><input type="checkbox" data-remove-file="step"><span>حذف فایل STEP فعلی</span></label>`
      : ""
    }
          </div>
        </div>
      </div>
    </div>`;
}

function mountAssemblyComponentsEditor(container, initialComponents = [], excludeItemId = null) {
  const editorWrap = document.createElement("div");
  editorWrap.style.gridColumn = "1 / -1";
  editorWrap.style.border = "1px solid var(--border-color)";
  editorWrap.style.borderRadius = "var(--radius-sm)";
  editorWrap.style.padding = "12px";
  editorWrap.style.background = "var(--bg-subtle)";
  editorWrap.style.display = "flex";
  editorWrap.style.flexDirection = "column";
  editorWrap.style.gap = "10px";

  const selected = (initialComponents || []).map((c) => ({
    component_item_id: Number(c.component_item_id || c.item_id || c.id),
    item_code: c.item_code,
    display_name: c.display_name || c.spec_summary || c.item_code,
    available_quantity: c.available_quantity ?? c.quantity ?? 0,
    weighted_avg_cost: c.weighted_avg_cost ?? null,
    quantity: Number(c.required_quantity || c.quantity || 1),
  }));
  container._assemblyComponents = selected;

  editorWrap.innerHTML = `
    <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
      <strong style="font-size:0.9rem;">فهرست زیرقطعات تشکیل‌دهنده اسمبلی (BOM) *</strong>
      <span class="text-muted" style="font-size:0.78rem;">قیمت تمام‌شده اسمبلی از جمع قیمت میانگین زیرقطعات محاسبه می‌شود</span>
    </div>
    <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;padding:8px 10px;background:var(--brand-white);border:1px dashed var(--border-strong);border-radius:var(--radius-sm);">
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
        <input id="m-asm-bom-file" type="file" accept=".xlsx" class="hidden">
        <button type="button" id="m-asm-bom-upload-btn" class="btn btn-sm btn-accent">بارگذاری از اکسل BOM (.xlsx)</button>
        ${canExportExcel() ? `<a href="/api/items/assembly-bom-template" class="btn btn-sm">فایل نمونه (.xlsx)</a>` : ""}
      </div>
      <label class="checkbox-row" style="min-height:28px;font-size:0.8rem;">
        <input id="m-asm-bom-replace" type="checkbox">
        <span>جایگزینی لیست فعلی</span>
      </label>
    </div>
    <div id="m-asm-bom-feedback" class="hidden" style="font-size:0.82rem;"></div>
    <div style="display:flex;gap:8px;flex-wrap:wrap;">
      <input id="m-asm-comp-search" type="search" class="input" style="flex:1;min-width:220px;" placeholder="جستجوی کد قطعه، نام یا مشخصات برای افزودن به اسمبلی...">
      <button type="button" id="m-asm-comp-search-btn" class="btn btn-sm">جستجو</button>
    </div>
    <div id="m-asm-search-results" class="hidden" style="max-height:180px;overflow-y:auto;border:1px solid var(--border-color);border-radius:var(--radius-sm);background:var(--brand-white);"></div>
    <div id="m-asm-comp-table-wrap"></div>
    <div id="m-asm-cost-summary" style="font-size:0.84rem;"></div>
  `;
  container.appendChild(editorWrap);

  const bomFileInput = editorWrap.querySelector("#m-asm-bom-file");
  const bomUploadBtn = editorWrap.querySelector("#m-asm-bom-upload-btn");
  const bomReplaceChk = editorWrap.querySelector("#m-asm-bom-replace");
  const bomFeedback = editorWrap.querySelector("#m-asm-bom-feedback");
  const searchInput = editorWrap.querySelector("#m-asm-comp-search");
  const searchBtn = editorWrap.querySelector("#m-asm-comp-search-btn");
  const resultsBox = editorWrap.querySelector("#m-asm-search-results");
  const tableWrap = editorWrap.querySelector("#m-asm-comp-table-wrap");
  const costSummary = editorWrap.querySelector("#m-asm-cost-summary");

  function renderSelected() {
    if (!selected.length) {
      tableWrap.innerHTML = `<div class="alert alert-warning" style="font-size:0.83rem;">هنوز هیچ زیرقطعه‌ای اضافه نشده است. قطعات مورد نیاز را از کادر بالا جستجو و اضافه کنید.</div>`;
      costSummary.innerHTML = "";
      return;
    }

    tableWrap.innerHTML = `
      <div class="table-wrap" style="background:var(--brand-white);border:1px solid var(--border-color);border-radius:var(--radius-sm);">
        <table class="table">
          <thead>
            <tr>
              <th>کد قطعه</th>
              <th>شرح / مشخصات</th>
              <th class="text-right">موجودی</th>
              <th class="text-right">قیمت میانگین</th>
              <th class="text-right">تعداد در هر اسمبلی *</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            ${selected
        .map(
          (c, idx) => `
              <tr>
                <td class="mono"><strong>${escapeHtml(c.item_code)}</strong></td>
                <td>${formatSpecTextHtml(c.display_name)}</td>
                <td class="text-right">${stockBadge(c.available_quantity)}</td>
                <td class="text-right num">${escapeHtml(fmtPriceInline(c.weighted_avg_cost, "نامشخص"))}</td>
                <td class="text-right" style="width:120px;">
                  <input type="number" min="1" step="1" class="input ltr" style="min-height:34px;padding:4px 8px;" value="${c.quantity}" data-asm-qty-idx="${idx}">
                </td>
                <td class="text-right">
                  <button type="button" class="btn btn-sm" data-asm-remove-idx="${idx}">حذف</button>
                </td>
              </tr>`
        )
        .join("")}
          </tbody>
        </table>
      </div>`;

    tableWrap.querySelectorAll("[data-asm-qty-idx]").forEach((inp) => {
      inp.addEventListener("input", () => {
        const idx = Number(inp.dataset.asmQtyIdx);
        const val = parseInt(normalizeDigitsJS(inp.value), 10);
        selected[idx].quantity = Number.isInteger(val) && val > 0 ? val : 1;
        updateCostBanner();
      });
    });

    tableWrap.querySelectorAll("[data-asm-remove-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.asmRemoveIdx);
        selected.splice(idx, 1);
        renderSelected();
      });
    });

    updateCostBanner();
  }

  function updateCostBanner() {
    if (!selected.length) {
      costSummary.innerHTML = "";
      return;
    }
    let totalWac = 0;
    let missingCount = 0;
    selected.forEach((c) => {
      if (c.weighted_avg_cost === null || c.weighted_avg_cost === undefined || c.weighted_avg_cost === "") {
        missingCount += 1;
      } else {
        totalWac += Number(c.weighted_avg_cost) * (c.quantity || 1);
      }
    });
    if (missingCount > 0) {
      costSummary.innerHTML = `<span class="text-warning">برآورد قیمت میانگین فعلی: <strong>${escapeHtml(
        fmtPriceInline(totalWac)
      )}</strong> (${fmtQty(missingCount)} زیرقطعه فاقد قیمت میانگین است)</span>`;
    } else {
      costSummary.innerHTML = `<span class="text-success">برآورد هزینه کل زیرقطعات برای هر واحد اسمبلی: <strong>${escapeHtml(
        fmtPriceInline(totalWac)
      )}</strong></span>`;
    }
  }

  async function runCompSearch() {
    const q = searchInput.value.trim();
    try {
      const data = await apiFetch(`/api/items${buildQuery({ search: q, page_size: 15 })}`);
      const rows = (data.items || []).filter(
        (it) => !excludeItemId || it.id !== Number(excludeItemId)
      );
      if (!rows.length) {
        resultsBox.innerHTML = `<div class="empty-state" style="padding:12px;">موردی یافت نشد.</div>`;
        resultsBox.classList.remove("hidden");
        return;
      }
      resultsBox.innerHTML = rows
        .map((it) => {
          const already = selected.some((s) => s.component_item_id === it.id);
          return `
            <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:8px 10px;border-bottom:1px solid var(--border-color);">
              <div style="min-width:0;">
                <strong class="mono">${escapeHtml(it.item_code)}</strong>
                <span class="text-secondary" style="font-size:0.83rem;"> — ${formatSpecTextHtml(it.display_name || it.spec_summary)}</span>
                <div class="text-muted" style="font-size:0.76rem;">موجودی: ${fmtQty(it.quantity)} • قیمت میانگین: ${escapeHtml(fmtPriceInline(it.weighted_avg_cost, "نامشخص"))}</div>
              </div>
              <button type="button" class="btn btn-sm ${already ? "" : "btn-primary"}" data-pick-comp="${it.id}">
                ${already ? "+1" : "+ افزودن"}
              </button>
            </div>`;
        })
        .join("");
      resultsBox.classList.remove("hidden");

      resultsBox.querySelectorAll("[data-pick-comp]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const it = rows.find((r) => r.id === Number(btn.dataset.pickComp));
          if (!it) return;
          const existing = selected.find((s) => s.component_item_id === it.id);
          if (existing) {
            existing.quantity += 1;
            toast(`تعداد ${it.item_code} به ${existing.quantity} افزایش یافت.`, "info");
          } else {
            selected.push({
              component_item_id: it.id,
              item_code: it.item_code,
              display_name: it.display_name || it.spec_summary || it.item_code,
              available_quantity: it.quantity ?? 0,
              weighted_avg_cost: it.weighted_avg_cost ?? null,
              quantity: 1,
            });
          }
          renderSelected();
          renderPickButtons();
        });
      });
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function renderPickButtons() {
    resultsBox.querySelectorAll("[data-pick-comp]").forEach((btn) => {
      const cid = Number(btn.dataset.pickComp);
      const already = selected.some((s) => s.component_item_id === cid);
      btn.className = `btn btn-sm ${already ? "" : "btn-primary"}`;
      btn.textContent = already ? "+1" : "+ افزودن";
    });
  }

  let debounceTimer = null;
  searchInput.addEventListener("input", () => {
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(runCompSearch, 240);
  });
  searchInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      runCompSearch();
    }
  });
  searchBtn.addEventListener("click", runCompSearch);

  bomUploadBtn.addEventListener("click", () => bomFileInput.click());
  bomFileInput.addEventListener("change", async () => {
    const file = bomFileInput.files?.[0];
    if (!file) return;
    bomUploadBtn.disabled = true;
    const origText = bomUploadBtn.textContent;
    bomUploadBtn.textContent = "در حال خواندن اکسل...";
    try {
      const fd = new FormData();
      fd.append("file", file);
      if (excludeItemId) {
        fd.append("exclude_item_id", String(excludeItemId));
      }
      const res = await apiFetch("/api/items/parse-assembly-bom", {
        method: "POST",
        body: fd,
      });

      const parsed = res.components || [];
      if (bomReplaceChk.checked) {
        selected.splice(0, selected.length);
      }
      parsed.forEach((comp) => {
        const existing = selected.find(
          (s) => s.component_item_id === Number(comp.component_item_id)
        );
        if (existing) {
          existing.quantity += Number(comp.quantity || 1);
          existing.available_quantity = comp.available_quantity ?? existing.available_quantity;
          existing.weighted_avg_cost = comp.weighted_avg_cost ?? existing.weighted_avg_cost;
        } else {
          selected.push({
            component_item_id: Number(comp.component_item_id),
            item_code: comp.item_code,
            display_name: comp.display_name || comp.spec_summary || comp.item_code,
            available_quantity: comp.available_quantity ?? 0,
            weighted_avg_cost: comp.weighted_avg_cost ?? null,
            quantity: Number(comp.quantity || 1),
          });
        }
      });

      renderSelected();
      renderPickButtons();

      const summary = res.summary || {};
      const warnings = [];
      if (summary.merged_duplicate_rows > 0) {
        warnings.push(`${fmtQty(summary.merged_duplicate_rows)} ردیف تکراری تجمیع شد.`);
      }
      if ((res.unknown_codes || []).length) {
        const codesStr = res.unknown_codes
          .map((u) => `${u.item_code} (${fmtQty(u.quantity)} عدد)`)
          .join("، ");
        warnings.push(`کدهای یافت‌نشده در سیستم: ${codesStr}`);
      }
      if ((res.self_reference_rows || []).length) {
        warnings.push("خودِ این قطعه اسمبلی از لیست زیرقطعات کنار گذاشته شد.");
      }
      if ((res.invalid_rows || []).length) {
        warnings.push(`${fmtQty(res.invalid_rows.length)} ردیف نامعتبر نادیده گرفته شد.`);
      }

      const hasWarnings = warnings.length > 0;
      bomFeedback.className = `alert ${hasWarnings ? "alert-warning" : "alert-success"}`;
      bomFeedback.innerHTML = `
        <div><strong>${fmtQty(parsed.length)}</strong> زیرقطعه معتبر از فایل <strong>${escapeHtml(file.name)}</strong> ${bomReplaceChk.checked ? "جایگزین لیست شد" : "به لیست اضافه شد"
        }.</div>
        ${hasWarnings
          ? `<div style="margin-top:4px;">${warnings.map((w) => escapeHtml(w)).join("<br>")}</div>`
          : ""
        }
      `;
      bomFeedback.classList.remove("hidden");
      toast(`${fmtQty(parsed.length)} زیرقطعه از فایل اکسل بارگذاری شد.`, hasWarnings ? "warning" : "success");
    } catch (err) {
      bomFeedback.className = "alert alert-danger";
      bomFeedback.textContent = err.message;
      bomFeedback.classList.remove("hidden");
      toast(err.message, "error");
    } finally {
      bomFileInput.value = "";
      bomUploadBtn.disabled = false;
      bomUploadBtn.textContent = origText;
    }
  });

  renderSelected();
}

export function collectAssemblyComponents(container) {
  const list = Array.isArray(container?._assemblyComponents) ? container._assemblyComponents : [];
  if (!list.length) {
    throw new Error("برای قطعه اسمبل‌شده، حداقل یک زیرقطعه انتخاب کنید.");
  }
  return list.map((c) => {
    if (!Number.isInteger(c.quantity) || c.quantity <= 0) {
      throw new Error(`تعداد زیرقطعه ${c.item_code} باید یک عدد صحیح مثبت باشد.`);
    }
    return {
      component_item_id: c.component_item_id,
      quantity: c.quantity,
    };
  });
}

export function collectCustomPartFileActions(container) {
  const pdfInput = container?.querySelector('[data-custom-file="pdf"]');
  const stepInput = container?.querySelector('[data-custom-file="step"]');
  const removePdfEl = container?.querySelector('[data-remove-file="pdf"]');
  const removeStepEl = container?.querySelector('[data-remove-file="step"]');
  return {
    pdfFile: pdfInput?.files?.[0] || null,
    removePdf: Boolean(removePdfEl?.checked),
    stepFile: stepInput?.files?.[0] || null,
    removeStep: Boolean(removeStepEl?.checked),
  };
}

export function renderDynamicSpecForm(container, specType, existingSpecs = {}, options = {}) {
  if (!container) return;
  container._assemblyComponents = null;
  const schema = _schemaCache;
  if (!specType || !schema || !schema.types || !schema.types[specType]) {
    container.innerHTML = `
      <div class="alert alert-info" style="grid-column:1 / -1;">
        ابتدا دسته‌بندی اصلی و زیردسته قطعه را انتخاب کنید تا فیلدهای فنی اختصاصی آن نوع قطعه نمایش داده شوند.
      </div>`;
    return;
  }

  const def = schema.types[specType];
  const specs = existingSpecs || {};

  const fieldsHtml = def.fields
    .map((f) => {
      const id = `m-spec-${f.name}`;
      const rawVal = specs[f.name];
      const reqStar = f.required ? " *" : "";

      if (f.kind === "computed_mm") {
        const val = rawVal !== null && rawVal !== undefined ? formatMm(rawVal) : "";
        return `
          <div class="field">
            <label for="${id}">${escapeHtml(f.label_fa)} (mm)</label>
            <div class="input-unit-group">
              <input
                id="${id}"
                type="text"
                readonly
                tabindex="-1"
                class="input ltr spec-computed-box"
                placeholder="محاسبه خودکار..."
                value="${escapeHtml(val)}"
                data-spec-computed="${f.name}"
              >
              <span class="input-unit">mm</span>
            </div>
          </div>`;
      }

      if (f.kind === "mm" || f.kind === "number") {
        const val = rawVal !== null && rawVal !== undefined ? formatMm(rawVal) : "";
        const unitText = f.unit || (f.kind === "mm" ? "mm" : "");
        const labelUnit = unitText ? ` (${escapeHtml(unitText)})` : "";
        const inputHtml = `
          <input
            id="${id}"
            type="number"
            step="0.001"
            min="0.001"
            ${f.required ? "required" : ""}
            class="input ltr"
            placeholder="${escapeHtml(f.placeholder || "مثلاً 4 یا 3.5")}"
            value="${escapeHtml(val)}"
            data-spec-field="${f.name}"
          >`;
        return `
          <div class="field">
            <label for="${id}">${escapeHtml(f.label_fa)}${labelUnit}${reqStar}</label>
            ${
              unitText
                ? `<div class="input-unit-group">${inputHtml}<span class="input-unit">${escapeHtml(unitText)}</span></div>`
                : inputHtml
            }
          </div>`;
      }

      if (f.kind === "enum") {
        const opts = [
          `<option value="">نامشخص</option>`,
          ...(f.options || []).map(
            (opt) =>
              `<option value="${escapeHtml(opt.value)}" ${rawVal === opt.value ? "selected" : ""
              }>${escapeHtml(opt.label_fa)}</option>`
          ),
        ].join("");
        return `
          <div class="field">
            <label for="${id}">${escapeHtml(f.label_fa)}${reqStar}</label>
            <select id="${id}" class="select" ${f.required ? "required" : ""} data-spec-field="${f.name}">
              ${opts}
            </select>
          </div>`;
      }

      const strVal = rawVal !== null && rawVal !== undefined ? String(rawVal) : "";
      return `
        <div class="field">
          <label for="${id}">${escapeHtml(f.label_fa)}${reqStar}</label>
          <input
            id="${id}"
            type="text"
            dir="auto"
            class="input"
            ${f.max_len ? `maxlength="${f.max_len}"` : ""}
            ${f.required ? "required" : ""}
            ${f.placeholder ? `placeholder="${escapeHtml(f.placeholder)}"` : ""}
            value="${escapeHtml(strVal)}"
            data-spec-field="${f.name}"
          >
        </div>`;
    })
    .join("");

  const customFilesHtml =
    specType === "custom_part" ? renderCustomPartFilesEditor(specs, options.itemId || null) : "";

  container.innerHTML = `
    <div class="spec-form-banner" style="grid-column:1 / -1;">
      <span>مشخصات فنی اختصاصی: <strong>${escapeHtml(def.label_fa)}</strong></span>
      ${
        def.is_dynamic
          ? `<span class="badge badge-info">نوع قطعه سفارشی</span>`
          : def.root_category === "Mechanical"
          ? `<span class="badge badge-warning">تمام ابعاد به میلی‌متر (mm)</span>`
          : ""
      }
    </div>
    ${fieldsHtml}
    ${customFilesHtml}
  `;

  if (specType === "o_ring") {
    const innerEl = container.querySelector('[data-spec-field="inner_diameter"]');
    const outerEl = container.querySelector('[data-spec-field="outer_diameter"]');
    if (innerEl && outerEl) {
      innerEl.addEventListener("input", () => updateORingCrossSectionPreview(container));
      outerEl.addEventListener("input", () => updateORingCrossSectionPreview(container));
      updateORingCrossSectionPreview(container);
    }
  } else if (specType === "assembled_item") {
    mountAssemblyComponentsEditor(
      container,
      options.existingComponents || [],
      options.excludeItemId || null
    );
  }
}

export function collectDynamicSpecForm(container, specType) {
  const schema = _schemaCache;
  if (!specType || !schema || !schema.types || !schema.types[specType]) {
    throw new Error("لطفاً یک دسته‌بندی معتبر (زیردسته نهایی) انتخاب کنید.");
  }
  const def = schema.types[specType];
  const specs = {};

  for (const f of def.fields) {
    if (f.kind === "computed_mm") continue;
    const el = container.querySelector(`[data-spec-field="${f.name}"]`);
    if (!el) continue;
    const raw = normalizeDigitsJS(el.value).trim();

    if (f.kind === "mm" || f.kind === "number") {
      const unitText = f.unit || (f.kind === "mm" ? "mm" : "");
      const unitNote = unitText ? ` (بر حسب ${unitText})` : "";
      if (!raw) {
        if (f.required) {
          throw new Error(`وارد کردن ${f.label_fa}${unitNote} الزامی است.`);
        }
        specs[f.name] = null;
      } else {
        const num = Number(raw);
        if (Number.isNaN(num) || num <= 0) {
          throw new Error(`${f.label_fa} باید یک عدد مثبت${unitNote} باشد.`);
        }
        specs[f.name] = raw;
      }
    } else {
      if (f.required && !raw) {
        throw new Error(`وارد کردن ${f.label_fa} الزامی است.`);
      }
      specs[f.name] = raw || null;
    }
  }

  if (specType === "o_ring" || specType === "washer") {
    const inner = Number(specs.inner_diameter);
    const outer = Number(specs.outer_diameter);
    if (!(outer > inner)) {
      const labelFa = specType === "o_ring" ? "اورینگ" : "واشر";
      throw new Error(`قطر خارجی ${labelFa} باید اکیداً بزرگ‌تر از قطر داخلی آن باشد.`);
    }
  }

  const fieldMap = new Map((def.fields || []).map((f) => [f.name, f]));
  for (const rule of def.validation_rules || []) {
    const leftValRaw = specs[rule.left];
    const rightValRaw = specs[rule.right];
    if (leftValRaw !== null && leftValRaw !== undefined && rightValRaw !== null && rightValRaw !== undefined) {
      const leftNum = Number(leftValRaw);
      const rightNum = Number(rightValRaw);
      const leftLabel = fieldMap.get(rule.left)?.label_fa || rule.left;
      const rightLabel = fieldMap.get(rule.right)?.label_fa || rule.right;
      if (rule.type === "gt" && !(leftNum > rightNum)) {
        throw new Error(`مقدار «${leftLabel}» باید اکیداً بزرگ‌تر از «${rightLabel}» باشد.`);
      }
      if (rule.type === "gte" && !(leftNum >= rightNum)) {
        throw new Error(`مقدار «${leftLabel}» باید بزرگ‌تر یا مساوی «${rightLabel}» باشد.`);
      }
    }
  }

  return specs;
}

function optionLabelFa(specType, fieldName, value) {
  if (value === null || value === undefined || value === "") return "";
  const schema = _schemaCache;
  const def = schema && schema.types ? schema.types[specType] : null;
  if (!def) return String(value);
  const field = def.fields.find((f) => f.name === fieldName);
  if (!field || !field.options) return String(value);
  const found = field.options.find((o) => o.value === value);
  return found ? found.label_fa : String(value);
}

export function renderSpecDetailCards(item) {
  const schema = _schemaCache;
  const def = schema && schema.types ? schema.types[item.item_type] : null;
  const specs = item.specs || {};
  if (!def) {
    return item.spec_summary && item.spec_summary !== "—"
      ? `<div class="spec-item"><div class="spec-label">مشخصات</div><div class="spec-val">${formatSpecTextHtml(item.spec_summary)}</div></div>`
      : "";
  }

  const cards = [];
  for (const f of def.fields) {
    const val = specs[f.name];
    if (val === null || val === undefined || val === "") continue;
    let display;
    const isNumeric = f.kind === "mm" || f.kind === "computed_mm" || f.kind === "number";
    if (isNumeric) {
      const unitText = f.unit || (f.kind === "mm" || f.kind === "computed_mm" ? "mm" : "");
      display = unitText ? `${formatMm(val)} ${unitText}` : formatMm(val);
    } else if (f.kind === "enum") {
      display = optionLabelFa(item.item_type, f.name, val);
    } else {
      display = String(val);
    }
    cards.push(`
      <div class="spec-item">
        <div class="spec-label">${escapeHtml(f.label_fa)}</div>
        <div class="spec-val ${isNumeric ? "num ltr" : ""}">${formatSpecTextHtml(display)}</div>
      </div>`);
  }
  return cards.join("");
}

function buildNumericFilterPairHtml(prefix, name, labelFa, unit = "mm", isDynamic = false) {
  const unitSuffix = unit ? ` ${unit}` : "";
  const minKey = isDynamic ? `dyn_min_${name}` : `min_${name}`;
  const maxKey = isDynamic ? `dyn_max_${name}` : `max_${name}`;
  const exactKey = isDynamic ? `dyn_f_${name}` : name;
  return `
    <div class="field">
      <label for="${prefix}-min-${name}">${escapeHtml(labelFa)} (از / تا${escapeHtml(unitSuffix)})</label>
      <div class="mm-range-pair">
        <input id="${prefix}-min-${name}" class="input ltr" type="number" step="0.001" min="0" placeholder="حداقل" data-filter-key="${minKey}">
        <input id="${prefix}-max-${name}" class="input ltr" type="number" step="0.001" min="0" placeholder="حداکثر" data-filter-key="${maxKey}">
        <input id="${prefix}-${name}" class="input ltr" type="number" step="0.001" min="0.001" placeholder="دقیق" data-filter-key="${exactKey}">
      </div>
    </div>`;
}

function buildMmFilterPairHtml(prefix, name, labelFa) {
  return buildNumericFilterPairHtml(prefix, name, labelFa, "mm", false);
}

export function renderDynamicFilterFields(container, filterMode, prefix = "dyn") {
  if (!container) return;
  const schema = _schemaCache;

  if (!filterMode) {
    container.innerHTML = "";
    container.classList.add("hidden");
    return;
  }

  if (filterMode === "mechanical_any") {
    container.classList.remove("hidden");
    container.innerHTML = `
      <div class="spec-filter-title">فیلترهای عمومی قطعات مکانیکی (ابعاد به میلی‌متر)</div>
      <div class="form-grid">
        ${buildMmFilterPairHtml(prefix, "diameter", "قطر")}
        ${buildMmFilterPairHtml(prefix, "inner_diameter", "قطر داخلی")}
        ${buildMmFilterPairHtml(prefix, "outer_diameter", "قطر خارجی")}
        ${buildMmFilterPairHtml(prefix, "length", "طول")}
        ${buildMmFilterPairHtml(prefix, "width", "عرض")}
        <div class="field">
          <label for="${prefix}-material">جنس / متریال</label>
          <select id="${prefix}-material" class="select" data-filter-key="material">
            <option value="">همه</option>
            <option value="STAINLESS_STEEL">استیل ضدزنگ (Stainless Steel)</option>
            <option value="ALUMINUM">آلومینیوم (Aluminum)</option>
            <option value="IRON">آهن (Iron)</option>
            <option value="PLASTIC">پلاستیک (Plastic)</option>
            <option value="BLACK">مشکی (Black)</option>
            <option value="WHITE">سفید / گالوانیزه (White)</option>
            <option value="PAPER">کاغذی (Paper)</option>
            <option value="NBR">NBR</option>
            <option value="VITON">وایتون (VITON)</option>
            <option value="SILICONE">سیلیکون (SILICONE)</option>
          </select>
        </div>
      </div>`;
    return;
  }

  const def = schema && schema.types ? schema.types[filterMode] : null;
  if (!def) {
    container.innerHTML = "";
    container.classList.add("hidden");
    return;
  }

  container.classList.remove("hidden");
  const isDyn = Boolean(def.is_dynamic);
  const fieldsHtml = def.fields
    .map((f) => {
      const id = `${prefix}-${f.name}`;
      if (f.kind === "mm" || f.kind === "computed_mm" || f.kind === "number") {
        const unitText = f.unit || (f.kind === "mm" || f.kind === "computed_mm" ? "mm" : "");
        return buildNumericFilterPairHtml(
          prefix,
          f.name,
          f.label_fa.replace(" (محاسبه خودکار)", ""),
          unitText,
          isDyn
        );
      }
      if (f.kind === "enum") {
        const opts = [
          `<option value="">همه</option>`,
          ...(f.options || []).map((o) => `<option value="${escapeHtml(o.value)}">${escapeHtml(o.label_fa)}</option>`),
        ].join("");
        const filterKey = isDyn ? `dyn_f_${f.name}` : f.name;
        return `
          <div class="field">
            <label for="${id}">${escapeHtml(f.label_fa)}</label>
            <select id="${id}" class="select" data-filter-key="${filterKey}">${opts}</select>
          </div>`;
      }
      const filterKey = isDyn
        ? `dyn_f_${f.name}`
        : filterMode === "electronic_item" && f.name === "material"
        ? "electronic_material"
        : f.name;
      return `
        <div class="field">
          <label for="${id}">${escapeHtml(f.label_fa)}</label>
          <input id="${id}" class="input" type="text" data-filter-key="${filterKey}">
        </div>`;
    })
    .join("");

  const extraFilterHtml =
    filterMode === "assembled_item"
      ? `
        <div class="field">
          <label for="${prefix}-serial-number">شماره سریال واحد اسمبلی</label>
          <input id="${prefix}-serial-number" class="input ltr" type="text" data-filter-key="serial_number" placeholder="مثلاً ASM-001">
        </div>`
      : "";

  container.innerHTML = `
    <div class="spec-filter-title">فیلترهای تخصصی: ${escapeHtml(def.label_fa)}</div>
    <div class="form-grid">${fieldsHtml}${extraFilterHtml}</div>
  `;
}

export function collectDynamicFilterParams(container) {
  const out = {};
  if (!container) return out;
  container.querySelectorAll("[data-filter-key]").forEach((el) => {
    const val = normalizeDigitsJS(el.value).trim();
    if (val !== "") {
      out[el.dataset.filterKey] = val;
    }
  });
  return out;
}

export function resetDynamicFilterFields(container) {
  if (!container) return;
  container.querySelectorAll("[data-filter-key]").forEach((el) => {
    el.value = "";
  });
}

export function inferFilterModeFromSelects({
  itemTypeVal = "",
  parentCatId = "",
  subCatId = "",
  categories = [],
}) {
  if (itemTypeVal) return itemTypeVal;
  if (subCatId) {
    const sub = categories.find((c) => String(c.id) === String(subCatId));
    if (sub && sub.spec_type) return sub.spec_type;
  }
  if (parentCatId) {
    const leafSpecs = Array.from(
      new Set(
        categories
          .filter((c) => String(c.root_id) === String(parentCatId) && c.is_leaf && c.spec_type)
          .map((c) => c.spec_type)
      )
    );
    if (leafSpecs.length === 1) return leafSpecs[0];
    if (leafSpecs.length > 1) {
      return leafSpecs.includes("electronic_item") ? "" : "mechanical_any";
    }
    const parent = categories.find((c) => String(c.id) === String(parentCatId));
    if (parent) {
      const n = String(parent.name || "")
        .replace(/ي/g, "ی")
        .replace(/ك/g, "ک")
        .trim()
        .toLowerCase();
      if (
        [
          "electronic",
          "electronics",
          "الکترونیک",
          "الکترونیکی",
          "قطعات الکترونیک",
          "قطعات الکترونیکی",
        ].includes(n)
      ) {
        return "electronic_item";
      }
      if (
        [
          "mechanical",
          "mechanics",
          "مکانیک",
          "مکانیکی",
          "قطعات مکانیک",
          "قطعات مکانیکی",
        ].includes(n)
      ) {
        return "mechanical_any";
      }
      if (
        [
          "custom",
          "custom part",
          "custom parts",
          "custom_part",
          "fabricated",
          "ساختگی",
          "قطعه ساختگی",
          "قطعات ساختگی",
          "سفارشی",
          "قطعات سفارشی",
          "کاستوم",
          "قطعه کاستوم",
          "قطعات کاستوم",
          "تراشکاری",
          "قطعات تراشکاری",
        ].includes(n)
      ) {
        return "custom_part";
      }
      if (
        [
          "assembled",
          "assembly",
          "assembled item",
          "assembled items",
          "assembled_item",
          "اسمبل",
          "اسمبلی",
          "قطعه اسمبل",
          "قطعه اسمبلی",
          "قطعات اسمبل",
          "قطعات اسمبلی",
          "قطعه اسمبل شده",
          "قطعه اسمبل‌شده",
          "قطعات اسمبل شده",
          "قطعات اسمبل‌شده",
          "مونتاژ",
          "قطعات مونتاژ",
        ].includes(n)
      ) {
        return "assembled_item";
      }
    }
  }
  return "";
}
