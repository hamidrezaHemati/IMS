/**
 * ابزارهای متمرکز ارتباط با API و دریافت فایل اکسل (همراه با ارسال خودکار توکن CSRF)
 */

let _csrfTokenCache = null;

function getCsrfToken() {
  if (_csrfTokenCache) return _csrfTokenCache;
  const meta = document.querySelector('meta[name="csrf-token"]');
  const val = meta ? meta.getAttribute("content") : "";
  if (val) _csrfTokenCache = val;
  return val || "";
}

export function setCsrfToken(token) {
  if (!token) return;
  _csrfTokenCache = token;
  const meta = document.querySelector('meta[name="csrf-token"]');
  if (meta) {
    meta.setAttribute("content", token);
  }
}

function attachCsrfIfNeeded(opts) {
  const method = String(opts.method || "GET").toUpperCase();
  opts.credentials = "same-origin";
  if (method !== "GET" && method !== "HEAD" && method !== "OPTIONS") {
    const token = getCsrfToken();
    if (token) {
      opts.headers = {
        "X-CSRF-Token": token,
        ...(opts.headers || {}),
      };
    }
  }
}

export async function apiFetch(url, options = {}) {
  const opts = { ...options };
  const isFormData = opts.body instanceof FormData;

  if (!isFormData && opts.body && typeof opts.body !== "string") {
    opts.headers = {
      "Content-Type": "application/json",
      ...(opts.headers || {}),
    };
    opts.body = JSON.stringify(opts.body);
  }
  attachCsrfIfNeeded(opts);

  const response = await fetch(url, opts);

  if (response.status === 401 && !url.startsWith("/api/auth/login")) {
    window.location.href = "/login";
    throw new Error("احراز هویت الزامی است.");
  }

  const contentType = response.headers.get("content-type") || "";
  let payload = null;
  if (contentType.includes("application/json")) {
    payload = await response.json();
    if (payload && payload.csrf_token) {
      setCsrfToken(payload.csrf_token);
    }
  } else if (!response.ok) {
    const text = await response.text();
    throw new Error(text || `خطا در انجام درخواست (${response.status})`);
  }

  if (!response.ok) {
    const err = new Error(
      (payload && payload.error) || `خطا در انجام درخواست (${response.status})`
    );
    err.status = response.status;
    err.code = payload && payload.code;
    err.details = payload && payload.details;
    throw err;
  }

  return payload;
}

export function buildQuery(params) {
  const sp = new URLSearchParams();
  Object.entries(params || {}).forEach(([k, v]) => {
    if (v !== null && v !== undefined && String(v).trim() !== "") {
      sp.set(k, String(v).trim());
    }
  });
  const qs = sp.toString();
  return qs ? `?${qs}` : "";
}

export async function downloadExcel(url, options = {}, fallbackName = "report.xlsx") {
  const opts = { ...options };
  if (opts.body && typeof opts.body !== "string" && !(opts.body instanceof FormData)) {
    opts.headers = {
      "Content-Type": "application/json",
      ...(opts.headers || {}),
    };
    opts.body = JSON.stringify(opts.body);
  }
  attachCsrfIfNeeded(opts);

  const response = await fetch(url, opts);
  if (response.status === 401) {
    window.location.href = "/login";
    throw new Error("احراز هویت الزامی است.");
  }
  if (!response.ok) {
    const contentType = response.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      const data = await response.json();
      throw new Error(data.error || "دریافت فایل اکسل ناموفق بود.");
    }
    throw new Error(`دریافت فایل اکسل ناموفق بود (${response.status})`);
  }

  const blob = await response.blob();
  const disp = response.headers.get("Content-Disposition") || "";
  const match = disp.match(/filename="?([^"]+)"?/i);
  const filename = match ? match[1] : fallbackName;

  const objectUrl = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(objectUrl);
}
