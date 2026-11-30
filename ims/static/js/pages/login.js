import { apiFetch } from "../api.js";
import { translateServerError } from "../ui.js";

export function isSafeNextUrl(rawUrl) {
  if (!rawUrl || typeof rawUrl !== "string") return false;
  const trimmed = rawUrl.trim();
  if (!trimmed.startsWith("/") || trimmed.startsWith("//") || trimmed.startsWith("/\\")) {
    return false;
  }
  if (/[\r\n\0\\]/.test(trimmed)) {
    return false;
  }
  return true;
}

document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("login-form");
  const errBox = document.getElementById("login-error");
  const submitBtn = document.getElementById("login-submit");
  if (!form) return;

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    errBox.classList.add("hidden");
    submitBtn.disabled = true;
    submitBtn.textContent = "در حال ورود...";

    try {
      await apiFetch("/api/auth/login", {
        method: "POST",
        body: {
          user_name: document.getElementById("user_name").value,
          password: document.getElementById("password").value,
        },
      });
      const params = new URLSearchParams(window.location.search);
      const rawNext = params.get("next");
      window.location.href = isSafeNextUrl(rawNext) ? rawNext.trim() : "/";
    } catch (err) {
      errBox.textContent = translateServerError(err.message);
      errBox.classList.remove("hidden");
      submitBtn.disabled = false;
      submitBtn.textContent = "ورود به سامانه";
    }
  });
});
