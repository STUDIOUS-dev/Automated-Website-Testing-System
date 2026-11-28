// Base URL of the backend. Empty by default: in development, Vite proxies
// /api and /screenshots to the backend (see vite.config.js). Set
// VITE_API_URL (e.g. in frontend/.env) to call a backend elsewhere.
export const API_BASE = (import.meta.env.VITE_API_URL || '').replace(/\/$/, '');

export const BACKEND_DOWN_MESSAGE =
  'Cannot connect to the backend server. Make sure it is running (cd backend && python main.py).';

/** Turn a FastAPI error body into a readable message. */
function errorMessage(body, response) {
  const detail = body?.detail;
  if (Array.isArray(detail)) {
    // Pydantic validation errors: [{loc: [..., 'url'], msg: '...'}]
    return detail
      .map((d) => `${d.loc?.[d.loc.length - 1] ?? 'input'}: ${String(d.msg).replace(/^Value error, /, '')}`)
      .join('\n');
  }
  return detail || `Server error: ${response.status} ${response.statusText}`;
}

export async function postJson(path, payload) {
  let response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
  } catch {
    throw new Error(BACKEND_DOWN_MESSAGE);
  }

  const body = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error(errorMessage(body, response));
  }
  return body;
}

export async function getJson(path) {
  const response = await fetch(`${API_BASE}${path}`);
  if (!response.ok) throw new Error(`Server error: ${response.status}`);
  return response.json();
}

/** Screenshot URLs from the API are relative to the backend. */
export function assetUrl(path) {
  if (!path) return null;
  return /^https?:\/\//.test(path) ? path : `${API_BASE}${path}`;
}
