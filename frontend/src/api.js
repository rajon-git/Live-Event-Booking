const host = window.location.hostname || "localhost";
const API_BASE = import.meta.env.VITE_API_BASE_URL || `http://${host}:8000`;
export const WS_BASE = import.meta.env.VITE_WS_BASE_URL || `ws://${host}:8000`;

const ACCESS_KEY = "jwt_access_token";
const REFRESH_KEY = "jwt_refresh_token";

export function getAccessToken() {
  return localStorage.getItem(ACCESS_KEY) || "";
}

export function getRefreshToken() {
  return localStorage.getItem(REFRESH_KEY) || "";
}

export function setTokens({ access, refresh }) {
  if (access) localStorage.setItem(ACCESS_KEY, access);
  if (refresh) localStorage.setItem(REFRESH_KEY, refresh);
}

export function clearTokens() {
  localStorage.removeItem(ACCESS_KEY);
  localStorage.removeItem(REFRESH_KEY);
}

export function formatBdt(amount) {
  return "BDT " + (amount / 100).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

export class ApiError extends Error {
  constructor(status, body) {
    super(String(body.error || body.detail || "Request failed"));
    this.status = status;
    this.body = body;
  }
}

async function refreshAccessToken() {
  const refresh = getRefreshToken();
  if (!refresh) return "";
  const res = await fetch(`${API_BASE}/api/auth/refresh`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh }),
  });
  if (!res.ok) {
    clearTokens();
    return "";
  }
  const data = await res.json().catch(() => ({}));
  if (data.access) {
    setTokens({ access: data.access });
    return data.access;
  }
  clearTokens();
  return "";
}

export async function apiFetch(path, options = {}, allowRetry = true) {
  const headers = new Headers(options.headers || {});
  if (!headers.has("Content-Type") && options.body) {
    headers.set("Content-Type", "application/json");
  }
  const token = getAccessToken();
  if (token && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  if (options.idempotencyKey) {
    headers.set("Idempotency-Key", options.idempotencyKey);
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
  });

  if (
    res.status === 401 &&
    allowRetry &&
    path !== "/api/auth/login" &&
    path !== "/api/auth/refresh" &&
    getRefreshToken()
  ) {
    const newAccess = await refreshAccessToken();
    if (newAccess) {
      return apiFetch(path, options, false);
    }
  }

  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new ApiError(res.status, data);
  }
  return data;
}
