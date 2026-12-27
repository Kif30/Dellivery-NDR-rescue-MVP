export const TOKEN_STORAGE_KEY = 'dellivery_dashboard_token';

/**
 * Build a plain header object with Authorization: Bearer <token> when a non-empty token is provided.
 * Uses a plain Record instead of mutating Headers so header inspection/merging is deterministic.
 */
export function buildAuthHeaders(
  token: string | null | undefined,
  initHeaders?: HeadersInit,
): { headers: Record<string, string>; hasToken: boolean; hasNonEmptyToken: boolean; hasAuthHeader: boolean } {
  const headers: Record<string, string> = {};

  if (initHeaders instanceof Headers) {
    initHeaders.forEach((value, key) => {
      headers[key] = value;
    });
  } else if (Array.isArray(initHeaders)) {
    for (const [key, value] of initHeaders) {
      headers[key] = value;
    }
  } else if (initHeaders) {
    Object.assign(headers, initHeaders);
  }

  const rawToken = typeof token === 'string' ? token : '';
  const cleanToken = rawToken.trim();
  const hasToken = rawToken.length > 0;
  const hasNonEmptyToken = cleanToken.length > 0;

  if (hasNonEmptyToken) {
    // Remove any differently-cased existing Authorization key before setting the canonical one.
    for (const key of Object.keys(headers)) {
      if (key.toLowerCase() === 'authorization') delete headers[key];
    }
    headers['Authorization'] = `Bearer ${cleanToken}`;
  }

  const hasAuthHeader = Object.keys(headers).some((k) => k.toLowerCase() === 'authorization' && headers[k].length > 0);
  return { headers, hasToken, hasNonEmptyToken, hasAuthHeader };
}

export function readStoredToken(): string {
  try {
    return (sessionStorage.getItem(TOKEN_STORAGE_KEY) || '').trim();
  } catch {
    return '';
  }
}

export function persistStoredToken(value: string): string {
  const clean = value.trim();
  try {
    if (clean) sessionStorage.setItem(TOKEN_STORAGE_KEY, clean);
    else sessionStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {}
  return clean;
}
