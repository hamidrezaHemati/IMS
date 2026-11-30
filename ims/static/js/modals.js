import { apiFetch } from "./api.js";
import {
  collectAssemblyComponents,
  collectCustomPartFileActions,
  collectDynamicSpecForm,
  formatSpecTextHtml,
  getSpecSchema,
  renderDynamicSpecForm,
} from "./spec_ui.js";
import { closeModal, escapeHtml, fmtPriceInline, fmtQty, openModal, toast } from "./ui.js";

/**
 * Open modal to create or edit a category / subcategory.
 */
export async function openCategoryModal({
  allCategories = [],
  existing = null,
  defaultParentId = null,
  onSaved = null,
}) {
  const schema = await getSpecSchema();
  const selectedParent = existing ? existing.parent_id : defaultParentId;
  const parentOptions = [
    `<option value="">بدون والد (دسته‌بندی اصلی)</option>`,
    ...allCategories
      .filter((c) => !existing || c.id !== existing.id)
      .map(
        (c) =>
          `<option value="${c.id}" ${selectedParent === c.id ? "selected" : ""}>${escapeHtml(
            c.full_path
          )}</option>`
      ),
  ].join("");

  const specOptions = [
    `<option value="">تشخیص خودکار از نام یا دسته والد (پیش‌فرض)</option>`,
    ...(schema?.order || []).map((key) => {
      const def = schema.types[key];
      const sel = existing && existing.spec_type === key ? "selected" : "";
      return `<option value="${escapeHtml(key)}" ${sel}>${escapeHtml(def.label_fa)} (${escapeHtml(
        def.label_en
      )})</option>`;
    }),
  ].join("");

  const hasAssignedItems = Boolean(existing && (existing.direct_item_count || 0) > 0);

  const modal = openModal({
    title: existing ? "ویرایش دسته‌بندی" : "دسته‌بندی جدید",
    bodyHtml: `
      <form id="cat-modal-form" style="display:flex;flex-direction:column;gap:12px;">
        <div class="field">
          <label for="m-cat-name">نام دسته‌بندی *</label>
          <input id="m-cat-name" class="input" required maxlength="100" value="${escapeHtml(existing ? existing.name : "")}">
        </div>
        <div class="field">
          <label for="m-cat-parent">دسته والد</label>
          <select id="m-cat-parent" class="select">${parentOptions}</select>
        </div>
        <div id="m-cat-spec-wrap" class="field ${selectedParent ? "" : "hidden"}">
          <label for="m-cat-spec-type">نوع مشخصات فنی قطعه (برای زیردسته‌ها)</label>
          <select id="m-cat-spec-type" class="select" ${hasAssignedItems ? "disabled" : ""}>${specOptions}</select>
          <span class="text-muted" style="font-size:0.78rem;">
            ${
              hasAssignedItems
                ? "به دلیل وجود قطعه در این زیردسته، تغییر نوع مشخصات فنی مجاز نیست (تغییر نام بلامانع است)."
                : "برای نام‌های دلخواه فارسی یا انگلیسی می‌توانید نوع جدول مشخصات (الکترونیک، پیچ، مهره و...) را مشخص کنید."
            }
          </span>
        </div>
        <div class="field">
          <label for="m-cat-desc">توضیحات</label>
          <textarea id="m-cat-desc" class="textarea">${escapeHtml(existing ? existing.description || "" : "")}</textarea>
        </div>
      </form>
    `,
    footerHtml: `
      <button type="button" class="btn" data-modal-close>انصراف</button>
      <button type="submit" form="cat-modal-form" class="btn btn-primary">ذخیره دسته‌بندی</button>
    `,
  });

  const parentSel = document.getElementById("m-cat-parent");
  const specWrap = document.getElementById("m-cat-spec-wrap");
  const specSel = document.getElementById("m-cat-spec-type");
  parentSel.addEventListener("change", () => {
    const hasParent = Boolean(parentSel.value);
    specWrap.classList.toggle("hidden", !hasParent);
  });

  modal.querySelector("#cat-modal-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      name: document.getElementById("m-cat-name").value,
      parent_id: parentSel.value || null,
      description: document.getElementById("m-cat-desc").value,
    };
    if (parentSel.value && !hasAssignedItems && specSel.value) {
      payload.spec_type = specSel.value;
    }
    try {
      let resp;
      if (existing) {
        resp = await apiFetch(`/api/categories/${existing.id}`, { method: "PUT", body: payload });
        toast("دسته‌بندی به‌روزرسانی شد.", "success");
      } else {
        resp = await apiFetch("/api/categories", { method: "POST", body: payload });
        toast("دسته‌بندی ایجاد شد.", "success");
      }
      closeModal();
      if (onSaved) await onSaved(resp.category);
    } catch (err) {
      toast(err.message, "error");
    }
  });
}

/**
 * Open category-aware dynamic modal to create or edit an electronic or mechanical item.
 */
export async function openItemModal({
  allCategories = [],
  existing = null,
  onSaved = null,
  onNeedCategory = null,
}) {
  const leafCategories = allCategories.filter((c) => c.is_leaf && c.spec_type);
  if (!leafCategories.length) {
    toast("پیش از افزودن قطعه، حداقل یک زیردسته معتبر ایجاد کنید.", "warning");
    if (onNeedCategory) {
      onNeedCategory();
    } else {
      openCategoryModal({ allCategories });
    }
    return;
  }

  await getSpecSchema();

  let detailExisting = existing;
  if (existing && existing.item_type === "assembled_item" && !existing.components) {
    try {
      const detailResp = await apiFetch(`/api/items/${existing.id}`);
      detailExisting = detailResp.item;
    } catch (_) {
      detailExisting = existing;
    }
  }

  const roots = allCategories.filter((c) => c.parent_id === null);
  const initialCategory = detailExisting
    ? allCategories.find((c) => c.id === detailExisting.category_id)
    : null;
  const initialRootId = initialCategory ? initialCategory.root_id : roots[0]?.id || "";

  const rootOptions = [
    `<option value="">انتخاب دسته‌بندی اصلی...</option>`,
    ...roots.map(
      (r) =>
        `<option value="${r.id}" ${Number(initialRootId) === r.id ? "selected" : ""}>${escapeHtml(
          r.name
        )}</option>`
    ),
  ].join("");

  const modal = openModal({
    title: detailExisting ? `ویرایش قطعه: ${detailExisting.item_code}` : "افزودن قطعه جدید",
    large: true,
    bodyHtml: `
      <div class="alert alert-info" style="margin-bottom:12px;">
        ${
          detailExisting
            ? "ویرایش فقط اطلاعات و مشخصات فنی قطعه را به‌روزرسانی می‌کند. تغییر موجودی و قیمت تنها از طریق تراکنش‌ها انجام می‌شود."
            : "با انتخاب نوع قطعه (الکترونیک، مکانیک، ساختگی یا اسمبلی)، فرم مشخصات فنی متناسب نمایش داده می‌شود و موجودی اولیه (تعداد ۰) به صورت خودکار توسط تریگر PostgreSQL ایجاد خواهد شد."
        }
      </div>
      <form id="item-modal-form" class="form-grid">
        <div class="field">
          <label for="m-item-root-cat">دسته‌بندی اصلی *</label>
          <select id="m-item-root-cat" class="select" required>${rootOptions}</select>
        </div>
        <div class="field">
          <label for="m-item-cat">زیردسته (نوع قطعه) *</label>
          <select id="m-item-cat" class="select" required></select>
        </div>
        <div class="field">
          <label for="m-item-code">کد قطعه *</label>
          <input id="m-item-code" class="input ltr" required maxlength="80" value="${escapeHtml(detailExisting ? detailExisting.item_code : "")}">
        </div>
        <div class="field">
          <label for="m-item-location">محل نگهداری / کشو *</label>
          <input id="m-item-location" class="input" required maxlength="150" value="${escapeHtml(detailExisting ? detailExisting.location : "")}">
        </div>

        <div id="m-dynamic-specs" class="form-grid" style="grid-column:1 / -1;"></div>

        <div class="field" style="grid-column: 1 / -1;">
          <label for="m-item-desc">توضیحات</label>
          <textarea id="m-item-desc" class="textarea">${escapeHtml(detailExisting ? detailExisting.description || "" : "")}</textarea>
        </div>
      </form>
    `,
    footerHtml: `
      <button type="button" class="btn" data-modal-close>انصراف</button>
      <button type="submit" form="item-modal-form" class="btn btn-primary">${detailExisting ? "ذخیره تغییرات" : "ثبت قطعه"}</button>
    `,
  });

  const rootSel = document.getElementById("m-item-root-cat");
  const subSel = document.getElementById("m-item-cat");
  const specContainer = document.getElementById("m-dynamic-specs");

  let activeSpecType = detailExisting ? detailExisting.item_type : null;
  let preservedSpecs = detailExisting ? { ...(detailExisting.specs || {}) } : {};

  function populateSubcategories(preselectId = null) {
    const rid = rootSel.value ? Number(rootSel.value) : null;
    const validSubs = rid
      ? leafCategories.filter((c) => c.root_id === rid)
      : [];

    subSel.innerHTML = [
      `<option value="">انتخاب زیردسته...</option>`,
      ...validSubs.map((c) => {
        const selected = preselectId && Number(preselectId) === c.id ? "selected" : "";
        return `<option value="${c.id}" ${selected}>${escapeHtml(c.name)}</option>`;
      }),
    ].join("");

    if (!subSel.value && validSubs.length === 1) {
      subSel.value = String(validSubs[0].id);
    }
    syncDynamicSpecForm();
  }

  function syncDynamicSpecForm() {
    const catId = subSel.value ? Number(subSel.value) : null;
    const catObj = catId ? allCategories.find((c) => c.id === catId) : null;
    const nextSpecType = catObj ? catObj.spec_type : null;
    const formOptions = {
      itemId: detailExisting?.id || null,
      excludeItemId: detailExisting?.id || null,
      existingComponents:
        detailExisting && nextSpecType === "assembled_item" ? detailExisting.components || [] : [],
    };

    if (nextSpecType !== activeSpecType) {
      activeSpecType = nextSpecType;
      const seedSpecs =
        detailExisting && detailExisting.item_type === nextSpecType
          ? detailExisting.specs || {}
          : {};
      renderDynamicSpecForm(specContainer, nextSpecType, seedSpecs, formOptions);
    } else if (nextSpecType) {
      renderDynamicSpecForm(specContainer, nextSpecType, preservedSpecs, formOptions);
    } else {
      renderDynamicSpecForm(specContainer, null, {}, formOptions);
    }
  }

  rootSel.addEventListener("change", () => {
    preservedSpecs = {};
    populateSubcategories(null);
  });

  subSel.addEventListener("change", () => {
    const catObj = subSel.value
      ? allCategories.find((c) => c.id === Number(subSel.value))
      : null;
    const nextSpecType = catObj ? catObj.spec_type : null;
    if (nextSpecType === activeSpecType && nextSpecType) {
      return;
    }
    preservedSpecs = {};
    syncDynamicSpecForm();
  });

  populateSubcategories(detailExisting ? detailExisting.category_id : null);

  modal.querySelector("#item-modal-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const catId = Number(subSel.value);
    const catObj = allCategories.find((c) => c.id === catId);
    const specType = catObj ? catObj.spec_type : null;
    if (!catId || !specType) {
      toast("لطفاً دسته‌بندی اصلی و زیردسته معتبر انتخاب کنید.", "warning");
      return;
    }

    let specs;
    let components = null;
    try {
      specs = collectDynamicSpecForm(specContainer, specType);
      if (specType === "assembled_item") {
        components = collectAssemblyComponents(specContainer);
      }
    } catch (validationErr) {
      toast(validationErr.message, "warning");
      return;
    }

    const payload = {
      item_code: document.getElementById("m-item-code").value,
      category_id: catId,
      location: document.getElementById("m-item-location").value,
      description: document.getElementById("m-item-desc").value,
      specs,
    };
    if (components !== null) {
      payload.components = components;
    }

    const fileActions = specType === "custom_part" ? collectCustomPartFileActions(specContainer) : null;

    try {
      let resp;
      if (detailExisting) {
        resp = await apiFetch(`/api/items/${detailExisting.id}`, { method: "PUT", body: payload });
      } else {
        resp = await apiFetch("/api/items", { method: "POST", body: payload });
      }

      let savedItem = resp.item;
      let filesChanged = false;
      if (fileActions) {
        for (const kind of ["pdf", "step"]) {
          const fileObj = kind === "pdf" ? fileActions.pdfFile : fileActions.stepFile;
          const removeFlag = kind === "pdf" ? fileActions.removePdf : fileActions.removeStep;
          if (!fileObj && removeFlag && detailExisting) {
            const delResp = await apiFetch(`/api/items/${savedItem.id}/files/${kind}`, {
              method: "DELETE",
            });
            savedItem = delResp.item;
            filesChanged = true;
          } else if (fileObj) {
            const fd = new FormData();
            fd.append("file", fileObj);
            const upResp = await apiFetch(`/api/items/${savedItem.id}/files/${kind}`, {
              method: "POST",
              body: fd,
            });
            savedItem = upResp.item;
            filesChanged = true;
          }
        }
      }

      toast(
        detailExisting
          ? filesChanged
            ? "مشخصات و فایل‌های قطعه به‌روزرسانی شد."
            : "مشخصات قطعه به‌روزرسانی شد."
          : "قطعه جدید با موجودی اولیه صفر ایجاد شد.",
        "success"
      );
      closeModal();
      window.dispatchEvent(new CustomEvent("ims:inventory-changed"));
      if (onSaved) await onSaved(savedItem);
    } catch (err) {
      toast(err.message, "error");
    }
  });
}

/**
 * Open modal to build one or more serialized assembled units, automatically deducting BOM components
 * via ASSEMBLY_OUT and recording ASSEMBLY_IN with unit cost = sum(component WAC).
 */
export async function openBuildAssemblyModal({ item, onBuilt = null }) {
  let detail = item;
  if (!detail.components || !detail.assembly_cost_estimate) {
    const resp = await apiFetch(`/api/items/${item.id}`);
    detail = resp.item;
  }

  const components = detail.components || [];
  const est = detail.assembly_cost_estimate || {};

  const modal = openModal({
    title: `ثبت ساخت اسمبلی: ${detail.item_code} — ${detail.specs?.name || detail.display_name}`,
    large: true,
    bodyHtml: `
      <div class="alert alert-info" style="margin-bottom:12px;">
        برای هر واحد اسمبلی، یک شماره سریال یکتا وارد کنید. سیستم به‌صورت اتمیک زیرقطعات را با تراکنش
        <strong>مصرف در اسمبلی</strong> از انبار کسر کرده و قیمت تمام‌شده هر واحد را از جمع <strong>قیمت میانگین</strong> زیرقطعات محاسبه می‌کند.
      </div>
      <form id="build-asm-form" style="display:flex;flex-direction:column;gap:14px;">
        <div class="field">
          <label for="m-build-serials">شماره سریال‌های یکتا (هر شماره سریال در یک خط) *</label>
          <textarea id="m-build-serials" class="textarea ltr" required rows="3" placeholder="مثلاً:&#10;ASM-1405-001&#10;ASM-1405-002"></textarea>
          <span id="m-build-count-info" class="text-secondary" style="font-size:0.82rem;">تعداد واحد برای ساخت: ۰</span>
        </div>

        <div id="m-build-cost-box" class="alert ${est.cost_complete ? "alert-success" : "alert-warning"}" style="font-size:0.86rem;">
          ${
            !components.length
              ? "این اسمبلی هیچ زیرقطعه‌ای ندارد؛ ابتدا از دکمه ویرایش زیرقطعات آن را تعریف کنید."
              : est.cost_complete
              ? `قیمت تمام‌شده هر واحد (خودکار از جمع قیمت میانگین زیرقطعات): <strong>${escapeHtml(
                  fmtPriceInline(est.unit_cost)
                )}</strong>`
              : `هشدار قیمت: ${fmtQty(est.missing_cost_count)} زیرقطعه فاقد قیمت میانگین است؛ بنابراین قیمت تمام‌شده اسمبلی «نامشخص» ثبت خواهد شد.`
          }
        </div>

        <div>
          <div style="font-weight:700;font-size:0.88rem;margin-bottom:6px;">بررسی موجودی زیرقطعات</div>
          <div class="table-wrap">
            <table class="table">
              <thead>
                <tr>
                  <th>کد قطعه</th>
                  <th>شرح</th>
                  <th class="text-right">مصرف هر واحد</th>
                  <th class="text-right">کل مصرف مورد نیاز</th>
                  <th class="text-right">موجودی فعلی</th>
                  <th>وضعیت</th>
                </tr>
              </thead>
              <tbody id="m-build-comp-tbody"></tbody>
            </table>
          </div>
        </div>

        <div class="field">
          <label for="m-build-notes">یادداشت / شماره سفارش تولید (اختیاری)</label>
          <input id="m-build-notes" class="input" type="text" placeholder="مثلاً سفارش تولید سری اول">
        </div>
      </form>
    `,
    footerHtml: `
      <button type="button" class="btn" data-modal-close>انصراف</button>
      <button type="submit" form="build-asm-form" id="m-build-submit-btn" class="btn btn-primary" ${
        !components.length ? "disabled" : ""
      }>تایید و ساخت اسمبلی</button>
    `,
  });

  const serialInput = document.getElementById("m-build-serials");
  const countInfo = document.getElementById("m-build-count-info");
  const compTbody = document.getElementById("m-build-comp-tbody");
  const submitBtn = document.getElementById("m-build-submit-btn");

  function parseSerialLines() {
    return serialInput.value
      .split(/[\n,]+/)
      .map((s) => s.trim())
      .filter(Boolean);
  }

  function refreshBomCheck() {
    const serials = parseSerialLines();
    const qtyToBuild = Math.max(serials.length, 0);
    const hasDup = new Set(serials).size !== serials.length;
    countInfo.innerHTML = hasDup
      ? `<span class="text-danger">هشدار: در شماره‌های سریال واردشده مقدار تکراری وجود دارد!</span>`
      : `تعداد واحد برای ساخت: <strong class="num">${fmtQty(qtyToBuild)}</strong> (حداکثر قابل ساخت با موجودی فعلی: <strong class="num">${fmtQty(
          est.max_buildable_units || 0
        )}</strong>)`;

    let allOk = components.length > 0 && qtyToBuild > 0 && !hasDup;
    compTbody.innerHTML = components.length
      ? components
          .map((c) => {
            const perUnit = Number(c.required_quantity || c.quantity || 1);
            const needed = qtyToBuild > 0 ? perUnit * qtyToBuild : perUnit;
            const avail = Number(c.available_quantity || 0);
            const enough = avail >= needed;
            if (qtyToBuild > 0 && !enough) allOk = false;
            return `
              <tr>
                <td class="mono"><strong>${escapeHtml(c.item_code)}</strong></td>
                <td>${formatSpecTextHtml(c.display_name || c.spec_summary)}</td>
                <td class="text-right num">${fmtQty(perUnit)}</td>
                <td class="text-right num"><strong>${fmtQty(needed)}</strong></td>
                <td class="text-right num">${fmtQty(avail)}</td>
                <td>${
                  enough
                    ? `<span class="badge badge-success">کافی</span>`
                    : `<span class="badge badge-danger">کمبود موجودی</span>`
                }</td>
              </tr>`;
          })
          .join("")
      : `<tr><td colspan="6" class="empty-state">زیرقطعه‌ای تعریف نشده است.</td></tr>`;

    submitBtn.disabled = !allOk;
  }

  serialInput.addEventListener("input", refreshBomCheck);
  refreshBomCheck();

  modal.querySelector("#build-asm-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const serials = parseSerialLines();
    if (!serials.length) {
      toast("حداقل یک شماره سریال وارد کنید.", "warning");
      return;
    }
    submitBtn.disabled = true;
    submitBtn.textContent = "در حال ثبت ساخت...";
    try {
      const res = await apiFetch(`/api/items/${detail.id}/assemble`, {
        method: "POST",
        body: {
          serial_numbers: serials,
          notes: document.getElementById("m-build-notes").value,
        },
      });
      toast(
        `${fmtQty(res.built_units.length)} واحد اسمبلی با موفقیت ساخته شد و زیرقطعات کسر گردیدند.`,
        "success"
      );
      closeModal();
      window.dispatchEvent(new CustomEvent("ims:inventory-changed"));
      if (onBuilt) await onBuilt(res);
    } catch (err) {
      toast(err.message, "error");
      refreshBomCheck();
      submitBtn.textContent = "تایید و ساخت اسمبلی";
    }
  });
}
