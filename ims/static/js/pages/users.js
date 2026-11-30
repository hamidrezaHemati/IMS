import { apiFetch } from "../api.js";
import { escapeHtml, fmtDate, fmtQty, roleLabel, toast } from "../ui.js";

async function loadRoles() {
  const roleSel = document.getElementById("u-role");
  try {
    const data = await apiFetch("/api/roles");
    const roles = data.roles || [];
    roleSel.innerHTML = roles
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
    const data = await apiFetch("/api/users");
    const users = data.users || [];
    tbody.innerHTML = users
      .map((u) => {
        const isAdmin = String(u.role_name || "").toLowerCase() === "admin";
        const badgeCls = isAdmin ? "badge-success" : "badge-neutral";
        const active = u.is_active !== false;
        const statusBadge = active
          ? `<span class="badge badge-success">فعال</span>`
          : `<span class="badge badge-danger">مسدودشده</span>`;
        const isSelf = currentUserName && u.user_name === currentUserName;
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
        <td><span class="badge ${badgeCls}">${escapeHtml(roleLabel(u.role_name))}</span></td>
        <td>${statusBadge}</td>
        <td class="text-right num">${fmtQty(u.transaction_count)}</td>
        <td class="text-muted ltr">${escapeHtml(fmtDate(u.created_at_jalali || u.created_at))}</td>
        <td class="text-right">${actionBtn}</td>
      </tr>`;
      })
      .join("");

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
