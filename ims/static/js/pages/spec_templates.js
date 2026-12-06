import { apiFetch } from "../api.js";
import { escapeHtml, fmtQty, toast } from "../ui.js";

let editingTemplateId = null;
let editingInUse = false;
let existingFieldNames = new Set();
let draftFields = [];
let draftRules = [];
let templatesCache = [];

function newBlankField() {
  return {
    name: "",
    label_fa: "",
    label_en: "",
    kind: "text",
    unit: "",
    required: false,
    optionsText: "",
    _lockedExisting: false,
  };
}

function getNumericDraftFields() {
  return draftFields.filter((f) => f.kind === "number" && (f.name || f.label_en));
}

function approxSlug(labelEn) {
  let s = String(labelEn || "")
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
  if (!s || !/^[a-z]/.test(s)) s = s ? `t_${s}` : "";
  return s;
}

function effectiveFieldKey(f) {
  return (f.name || approxSlug(f.label_en)).trim();
}

function syncDraftFromDom() {
  const rows = document.querySelectorAll("#tpl-fields-tbody tr[data-field-idx]");
  rows.forEach((tr) => {
    const idx = Number(tr.dataset.fieldIdx);
    const f = draftFields[idx];
    if (!f) return;
    f.label_fa = tr.querySelector('[data-f="label_fa"]').value;
    f.label_en = tr.querySelector('[data-f="label_en"]').value;
    const kindSel = tr.querySelector('[data-f="kind"]');
    if (!kindSel.disabled) {
      f.kind = kindSel.value;
    }
    f.unit = tr.querySelector('[data-f="unit"]').value;
    f.required = tr.querySelector('[data-f="required"]').checked;
    f.optionsText = tr.querySelector('[data-f="options"]').value;
  });

  const ruleRows = document.querySelectorAll("#tpl-rules-list [data-rule-idx]");
  ruleRows.forEach((row) => {
    const idx = Number(row.dataset.ruleIdx);
    const r = draftRules[idx];
    if (!r) return;
    r.left = row.querySelector('[data-r="left"]').value;
    r.type = row.querySelector('[data-r="type"]').value;
    r.right = row.querySelector('[data-r="right"]').value;
  });
}

function renderRulesEditor() {
  const wrap = document.getElementById("tpl-rules-list");
  if (!draftRules.length) {
    wrap.innerHTML = `<div class="text-muted" style="font-size:0.82rem;">هیچ قانون مقایسه‌ای تعریف نشده است.</div>`;
    return;
  }

  const numFields = getNumericDraftFields();
  const buildOpts = (selectedVal) => [
    `<option value="">انتخاب فیلد عددی...</option>`,
    ...numFields.map((nf) => {
      const k = effectiveFieldKey(nf);
      const label = nf.label_fa || nf.label_en || k;
      return `<option value="${escapeHtml(k)}" ${selectedVal === k ? "selected" : ""}>${escapeHtml(label)} (${escapeHtml(k)})</option>`;
    }),
  ].join("");

  wrap.innerHTML = draftRules
    .map(
      (r, idx) => `
      <div data-rule-idx="${idx}" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;background:var(--brand-white);padding:8px 10px;border:1px solid var(--border-color);border-radius:var(--radius-sm);">
        <select class="select" style="width:auto;min-width:170px;" data-r="left">${buildOpts(r.left)}</select>
        <select class="select" style="width:auto;" data-r="type">
          <option value="gt" ${r.type === "gt" ? "selected" : ""}>اکیداً بزرگ‌تر از (&gt;)</option>
          <option value="gte" ${r.type === "gte" ? "selected" : ""}>بزرگ‌تر یا مساوی (&gt;=)</option>
        </select>
        <select class="select" style="width:auto;min-width:170px;" data-r="right">${buildOpts(r.right)}</select>
        <button type="button" class="btn btn-sm" data-del-rule="${idx}">حذف</button>
      </div>`
    )
    .join("");

  wrap.querySelectorAll("[data-del-rule]").forEach((btn) => {
    btn.addEventListener("click", () => {
      syncDraftFromDom();
      draftRules.splice(Number(btn.dataset.delRule), 1);
      renderRulesEditor();
    });
  });
}

function renderFieldsEditor() {
  const tbody = document.getElementById("tpl-fields-tbody");
  if (!draftFields.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty-state">حداقل یک پارامتر اضافه کنید.</td></tr>`;
    renderRulesEditor();
    return;
  }

  tbody.innerHTML = draftFields
    .map((f, idx) => {
      const lockKind = editingInUse && f._lockedExisting;
      const lockDelete = editingInUse && f._lockedExisting;
      const isNumber = f.kind === "number";
      const isEnum = f.kind === "enum";
      const lockNewReq = editingInUse && !f._lockedExisting;
      return `
      <tr data-field-idx="${idx}">
        <td>
          <input class="input" data-f="label_fa" required maxlength="80" placeholder="مثلاً قطر داخلی" value="${escapeHtml(f.label_fa)}">
        </td>
        <td>
          <input class="input ltr" data-f="label_en" required maxlength="80" placeholder="Inner Diameter" value="${escapeHtml(f.label_en)}">
          ${f.name ? `<div class="text-muted mono" style="font-size:0.72rem;margin-top:2px;">${escapeHtml(f.name)}</div>` : ""}
        </td>
        <td>
          <select class="select" data-f="kind" ${lockKind ? "disabled" : ""}>
            <option value="text" ${f.kind === "text" ? "selected" : ""}>متن (Text)</option>
            <option value="number" ${f.kind === "number" ? "selected" : ""}>عدد (Number)</option>
            <option value="enum" ${f.kind === "enum" ? "selected" : ""}>لیست انتخابی (Dropdown)</option>
          </select>
        </td>
        <td>
          <input class="input ltr" data-f="unit" maxlength="20" placeholder="mm, bar, RPM" value="${escapeHtml(f.unit || "")}" ${isNumber ? "" : "disabled"}>
        </td>
        <td class="text-center">
          <input type="checkbox" data-f="required" ${f.required ? "checked" : ""} ${lockNewReq ? "disabled title='فیلد جدید روی نوع دارای قطعه باید اختیاری باشد'" : ""}>
        </td>
        <td>
          <input class="input" data-f="options" placeholder="Open, ZZ, 2RS" value="${escapeHtml(f.optionsText || "")}" ${isEnum ? "" : "disabled"}>
        </td>
        <td class="text-right">
          ${
            lockDelete
              ? `<span class="badge badge-neutral" title="دارای قطعه ثبت‌شده">قفل‌شده</span>`
              : `<button type="button" class="btn btn-sm" data-del-field="${idx}">حذف</button>`
          }
        </td>
      </tr>`;
    })
    .join("");

  tbody.querySelectorAll('[data-f="kind"]').forEach((sel) => {
    sel.addEventListener("change", () => {
      syncDraftFromDom();
      renderFieldsEditor();
    });
  });
  tbody.querySelectorAll('[data-f="label_en"]').forEach((inp) => {
    inp.addEventListener("blur", () => {
      syncDraftFromDom();
      renderRulesEditor();
    });
  });
  tbody.querySelectorAll("[data-del-field]").forEach((btn) => {
    btn.addEventListener("click", () => {
      syncDraftFromDom();
      if (draftFields.length <= 1) {
        toast("حداقل یک پارامتر برای نوع قطعه الزامی است.", "warning");
        return;
      }
      draftFields.splice(Number(btn.dataset.delField), 1);
      renderFieldsEditor();
    });
  });

  renderRulesEditor();
}

function resetTemplateForm() {
  editingTemplateId = null;
  editingInUse = false;
  existingFieldNames = new Set();

  document.getElementById("tpl-form-title").textContent = "تعریف نوع قطعه جدید";
  document.getElementById("tpl-submit-btn").textContent = "ذخیره نوع قطعه";
  document.getElementById("tpl-cancel-edit-btn").classList.add("hidden");
  document.getElementById("tpl-inuse-banner").classList.add("hidden");
  document.getElementById("tpl-auto-cat-wrap").classList.remove("hidden");

  document.getElementById("tpl-label-fa").value = "";
  document.getElementById("tpl-label-en").value = "";
  document.getElementById("tpl-root-cat").value = "Mechanical";
  document.getElementById("tpl-default-sub").value = "";
  document.getElementById("tpl-sheet-name").value = "";
  document.getElementById("tpl-auto-cat").checked = true;
  document.getElementById("tpl-desc").value = "";

  draftFields = [newBlankField()];
  draftRules = [];
  renderFieldsEditor();
}

function startEditTemplate(tpl) {
  editingTemplateId = tpl.id;
  editingInUse = Number(tpl.item_count || 0) > 0;
  existingFieldNames = new Set((tpl.fields_schema || []).map((f) => f.name));

  document.getElementById("tpl-form-title").textContent = `ویرایش نوع قطعه: ${tpl.label_fa}`;
  document.getElementById("tpl-submit-btn").textContent = "ذخیره تغییرات";
  document.getElementById("tpl-cancel-edit-btn").classList.remove("hidden");
  document.getElementById("tpl-auto-cat-wrap").classList.add("hidden");

  const inuseBanner = document.getElementById("tpl-inuse-banner");
  if (editingInUse) {
    inuseBanner.classList.remove("hidden");
    inuseBanner.textContent = `این نوع قطعه دارای ${fmtQty(tpl.item_count)} قلم کالای ثبت‌شده است. می‌توانید عنوان‌ها را تغییر دهید، گزینه‌های جدید به لیست‌ها اضافه کنید یا پارامتر اختیاری جدید بیفزایید؛ اما حذف پارامترهای قبلی یا تغییر نوع داده آن‌ها مجاز نیست.`;
  } else {
    inuseBanner.classList.add("hidden");
  }

  document.getElementById("tpl-label-fa").value = tpl.label_fa || "";
  document.getElementById("tpl-label-en").value = tpl.label_en || "";
  document.getElementById("tpl-root-cat").value = tpl.root_category || "Mechanical";
  document.getElementById("tpl-default-sub").value = tpl.default_subcategory || "";
  document.getElementById("tpl-sheet-name").value = tpl.sheet_name || "";
  document.getElementById("tpl-desc").value = tpl.description || "";

  draftFields = (tpl.fields_schema || []).map((f) => ({
    name: f.name,
    label_fa: f.label_fa || "",
    label_en: f.label_en || "",
    kind: f.kind || "text",
    unit: f.unit || "",
    required: Boolean(f.required),
    optionsText: (f.options || []).map((o) => o.value).join(", "),
    _lockedExisting: existingFieldNames.has(f.name),
  }));
  draftRules = (tpl.validation_rules || []).map((r) => ({ ...r }));

  renderFieldsEditor();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function renderTemplatesList(templates) {
  templatesCache = templates || [];
  const tbody = document.getElementById("tpl-list-tbody");
  if (!templatesCache.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-state">هنوز هیچ نوع قطعه سفارشی تعریف نشده است. از فرم بالا می‌توانید اولین نوع (مثلاً بلبرینگ) را ایجاد کنید.</td></tr>`;
    return;
  }

  tbody.innerHTML = templatesCache
    .map((t) => {
      const fieldsBadges = (t.fields_schema || [])
        .map((f) => {
          const u = f.unit ? ` (${f.unit})` : "";
          const star = f.required ? " *" : "";
          return `<span class="badge ${f.required ? "badge-info" : "badge-neutral"}">${escapeHtml(f.label_fa + u + star)}</span>`;
        })
        .join(" ");
      const inUse = Number(t.item_count || 0) > 0 || Number(t.category_count || 0) > 0;
      return `
      <tr>
        <td>
          <strong>${escapeHtml(t.label_fa)}</strong>
          <div class="text-muted ltr" style="font-size:0.8rem;">${escapeHtml(t.label_en)}</div>
        </td>
        <td class="ltr">
          <div class="mono" style="font-size:0.8rem;">${escapeHtml(t.type_key)}</div>
          <div class="text-muted" style="font-size:0.78rem;">Sheet: ${escapeHtml(t.sheet_name)}</div>
        </td>
        <td>${escapeHtml(t.root_category)} &gt; ${escapeHtml(t.default_subcategory)}</td>
        <td><div style="display:flex;flex-wrap:wrap;gap:4px;">${fieldsBadges}</div></td>
        <td class="text-right num">
          <strong>${fmtQty(t.item_count)}</strong>
          <div class="text-muted" style="font-size:0.75rem;">${fmtQty(t.category_count)} زیردسته</div>
        </td>
        <td class="text-right" style="white-space:nowrap;">
          <a href="/api/import/template/${encodeURIComponent(t.type_key)}" class="btn btn-sm">قالب اکسل</a>
          <button type="button" class="btn btn-sm" data-tpl-edit="${t.id}">ویرایش</button>
          <button type="button" class="btn btn-sm" data-tpl-del="${t.id}" ${inUse ? "disabled title='به دلیل استفاده در قطعات یا دسته‌بندی‌ها قابل حذف نیست'" : ""}>حذف</button>
        </td>
      </tr>`;
    })
    .join("");

  tbody.querySelectorAll("[data-tpl-edit]").forEach((btn) => {
    const id = Number(btn.dataset.tplEdit);
    const tpl = templatesCache.find((x) => x.id === id);
    if (tpl) btn.addEventListener("click", () => startEditTemplate(tpl));
  });

  tbody.querySelectorAll("[data-tpl-del]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.dataset.tplDel);
      const tpl = templatesCache.find((x) => x.id === id);
      if (!confirm(`آیا از حذف نوع قطعه «${tpl ? tpl.label_fa : id}» مطمئن هستید؟`)) return;
      try {
        await apiFetch(`/api/spec-templates/${id}`, { method: "DELETE" });
        toast("نوع قطعه سفارشی حذف شد.", "success");
        if (editingTemplateId === id) resetTemplateForm();
        await loadSpecTemplates();
      } catch (err) {
        toast(err.message, "error");
      }
    });
  });
}

function renderBuiltinList(builtins) {
  const tbody = document.getElementById("tpl-builtin-tbody");
  tbody.innerHTML = (builtins || [])
    .map((b) => {
      const fieldsBadges = (b.fields || [])
        .map((f) => `<span class="badge badge-neutral">${escapeHtml(f.label_fa)}</span>`)
        .join(" ");
      return `
      <tr>
        <td><strong>${escapeHtml(b.label_fa)}</strong></td>
        <td class="ltr">${escapeHtml(b.label_en)} <span class="text-muted mono" style="font-size:0.76rem;">(${escapeHtml(b.key)})</span></td>
        <td>${escapeHtml(b.root_category)} &gt; ${escapeHtml(b.default_subcategory)}</td>
        <td><div style="display:flex;flex-wrap:wrap;gap:4px;">${fieldsBadges}</div></td>
      </tr>`;
    })
    .join("");
}

async function loadSpecTemplates() {
  try {
    const data = await apiFetch("/api/spec-templates");
    renderTemplatesList(data.templates || []);
    renderBuiltinList(data.builtin_types || []);
  } catch (err) {
    toast(err.message, "error");
  }
}

document.addEventListener("DOMContentLoaded", () => {
  document.getElementById("tpl-add-field-btn").addEventListener("click", () => {
    syncDraftFromDom();
    draftFields.push(newBlankField());
    renderFieldsEditor();
  });

  document.getElementById("tpl-add-rule-btn").addEventListener("click", () => {
    syncDraftFromDom();
    const nums = getNumericDraftFields();
    if (nums.length < 2) {
      toast("برای تعریف قانون مقایسه، حداقل دو پارامتر عددی لازم است.", "warning");
      return;
    }
    draftRules.push({ type: "gt", left: "", right: "" });
    renderRulesEditor();
  });

  document.getElementById("tpl-cancel-edit-btn").addEventListener("click", resetTemplateForm);

  document.getElementById("tpl-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    syncDraftFromDom();

    const payload = {
      label_fa: document.getElementById("tpl-label-fa").value.trim(),
      label_en: document.getElementById("tpl-label-en").value.trim(),
      root_category: document.getElementById("tpl-root-cat").value.trim(),
      default_subcategory: document.getElementById("tpl-default-sub").value.trim(),
      sheet_name: document.getElementById("tpl-sheet-name").value.trim() || null,
      description: document.getElementById("tpl-desc").value.trim() || null,
      fields: draftFields.map((f) => ({
        name: f.name || undefined,
        label_fa: f.label_fa.trim(),
        label_en: f.label_en.trim(),
        kind: f.kind,
        unit: f.kind === "number" ? f.unit.trim() || null : null,
        required: Boolean(f.required),
        options:
          f.kind === "enum"
            ? f.optionsText
                .split(/[\n,،;]+/)
                .map((s) => s.trim())
                .filter(Boolean)
            : [],
      })),
      validation_rules: draftRules.filter((r) => r.left && r.right),
    };

    if (!editingTemplateId) {
      payload.auto_create_category = document.getElementById("tpl-auto-cat").checked;
    }

    try {
      if (editingTemplateId) {
        await apiFetch(`/api/spec-templates/${editingTemplateId}`, {
          method: "PUT",
          body: payload,
        });
        toast("نوع قطعه سفارشی به‌روزرسانی شد.", "success");
      } else {
        await apiFetch("/api/spec-templates", {
          method: "POST",
          body: payload,
        });
        toast("نوع قطعه سفارشی با موفقیت ایجاد شد و در کل سامانه فعال است.", "success");
      }
      resetTemplateForm();
      await loadSpecTemplates();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  resetTemplateForm();
  loadSpecTemplates();
});
