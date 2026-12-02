import { apiFetch } from "../api.js";
import { escapeHtml, fmtDate, fmtQty, roleBadgeClass, roleLabel, toast } from "../ui.js";

let cachedRoles = [];

async function loadRoles() {
  const roleSel = document.getElementById("u-role");
  try {
    const data = await apiFetch("/api/roles");
    cachedRoles = data.roles || [];
    roleSel.innerHTML = cachedRoles
      .map(
        (r) =>
          `<option value="${r.id}" ${
            String(r.name).toLowerCase() === "employee" ? "selected" : ""
          }>${escapeHtml(roleLabel(r.name))} (${escapeHtml(r.name)})</option>`
      )
      .join("");
  } catch (err) {
    toast(err.message, "error");
  }
}

async function loadUsers() {
  const tbody = document.getElementById("users-tbody");
  const currentUserName = document.body?.dataset?.userName || "";
  try {
    if (!cachedRoles.length) {
      await loadRoles();
    }
    const data = await apiFetch("/api/users");
    const users = data.users || [];
    tbody.innerHTML = users
      .map((u) => {
        const badgeCls = roleBadgeClass(u.role_name);
        const active = u.is_active !== false;
        const statusBadge = active
          ? `<span class="badge badge-success">فعال</span>`
          : `<span class="badge badge-danger">مسدودشده</span>`;
        const isSelf = currentUserName && u.user_name === currentUserName;
        const roleSelectHtml = isSelf
          ? `<span class="badge ${badgeCls}">${escapeHtml(roleLabel(u.role_name))}</span>`
          : `<div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
               <span class="badge ${badgeCls}">${escapeHtml(roleLabel(u.role_name))}</span>
               <select class="select" style="width:auto;min-height:30px;padding:2px 8px;font-size:0.8rem;" data-role-user-id="${u.id}" aria-label="تغییر نقش کاربر">
                 ${cachedRoles
                   .map(
                     (r) =>
                       `<option value="${r.id}" ${
                         Number(r.id) === Number(u.role_id) ? "selected" : ""
                       }>${escapeHtml(roleLabel(r.name))}</option>`
                   )
                   .join("")}
               </select>
             </div>`;
        const actionBtn = isSelf
          ? `<span class="text-muted">—</span>`
          : `<button type="button" class="btn btn-sm" data-toggle-user-id="${u.id}" data-next-active="${!active}">${
              active ? "مسدودسازی" : "فعال‌سازی"
            }</button>`;
        return `
      <tr>
        <td class="num">${u.id}</td>
        <td><strong>${escapeHtml(u.first_name)} ${escapeHtml(u.last_name)}</strong></td>
        <td class="mono">@${escapeHtml(u.user_name)}</td>
        <td>${roleSelectHtml}</td>
        <td>${statusBadge}</td>
        <td class="text-right num">${fmtQty(u.transaction_count)}</td>
        <td class="text-muted ltr">${escapeHtml(fmtDate(u.created_at_jalali || u.created_at))}</td>
        <td class="text-right">${actionBtn}</td>
      </tr>`;
      })
      .join("");

    tbody.querySelectorAll("[data-role-user-id]").forEach((sel) => {
      sel.addEventListener("change", async () => {
        const uid = Number(sel.dataset.roleUserId);
        const nextRoleId = Number(sel.value);
        try {
          await apiFetch(`/api/users/${uid}/role`, {
            method: "PATCH",
            body: { role_id: nextRoleId },
          });
          toast("نقش کاربر به‌روزرسانی شد.", "success");
          await loadUsers();
        } catch (err) {
          toast(err.message, "error");
          await loadUsers();
        }
      });
    });

    tbody.querySelectorAll("[data-toggle-user-id]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const uid = Number(btn.dataset.toggleUserId);
        const nextActive = btn.dataset.nextActive === "true";
        const verb = nextActive ? "فعال‌سازی" : "مسدودسازی";
        if (!confirm(`آیا از ${verb} این حساب کاربری اطمینان دارید؟`)) return;
        try {
          await apiFetch(`/api/users/${uid}/status`, {
            method: "PATCH",
            body: { is_active: nextActive },
          });
          toast(
            nextActive
              ? "حساب کاربری فعال شد."
              : "حساب کاربری مسدود شد و نشست‌های فعال آن بسته شدند.",
            "success"
          );
          await loadUsers();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
  } catch (err) {
    toast(err.message, "error");
  }
}

document.addEventListener("DOMContentLoaded", () => {
  document.getElementById("add-user-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiFetch("/api/users", {
        method: "POST",
        body: {
          first_name: document.getElementById("u-first").value,
          last_name: document.getElementById("u-last").value,
          user_name: document.getElementById("u-username").value,
          password: document.getElementById("u-password").value,
          role_id: document.getElementById("u-role").value,
        },
      });
      e.target.reset();
      await loadRoles();
      toast("کاربر جدید ایجاد شد.", "success");
      loadUsers();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  loadRoles();
  loadUsers();
});
