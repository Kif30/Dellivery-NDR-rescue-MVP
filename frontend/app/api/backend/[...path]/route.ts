import { NextRequest, NextResponse } from 'next/server';

const BACKEND_BASE = (
  process.env.BACKEND_API_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  'http://localhost:8000'
).replace(/\/+$/, '');

// Server-only credential: NEVER expose as NEXT_PUBLIC_* or return to browser.
const EVALUATOR_KEY = (process.env.EVALUATOR_ACCESS_TOKEN || '').trim();

let cachedSession: { token: string; expiresAt: number } | null = null;

async function getEvaluatorSessionToken(forceRefresh = false): Promise<string | null> {
  if (!EVALUATOR_KEY) return null;
  const nowSec = Math.floor(Date.now() / 1000);
  if (!forceRefresh && cachedSession && cachedSession.expiresAt - 60 > nowSec) {
    return cachedSession.token;
  }
  const resp = await fetch(`${BACKEND_BASE}/api/auth/evaluator-session`, {
    method: 'POST',
    headers: { 'X-Evaluator-Key': EVALUATOR_KEY },
    cache: 'no-store',
  });
  if (!resp.ok) {
    cachedSession = null;
    return null;
  }
  const data = await resp.json();
  if (typeof data?.token === 'string' && typeof data?.expires_at === 'number') {
    cachedSession = { token: data.token, expiresAt: data.expires_at };
    return data.token;
  }
  return null;
}

async function handleProxy(req: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  if (!path || path.length === 0) {
    return NextResponse.json({ detail: 'Invalid API path' }, { status: 400 });
  }

  // Block path traversal or non-api routes.
  const joined = path.join('/');
  if (joined.includes('..') || joined.startsWith('webhooks/') || joined.startsWith('auth/')) {
    return NextResponse.json({ detail: 'Path not permitted through dashboard proxy' }, { status: 403 });
  }

  const targetUrl = `${BACKEND_BASE}/api/${joined}${req.nextUrl.search}`;
  const headers = new Headers();
  const contentType = req.headers.get('content-type');
  if (contentType) headers.set('content-type', contentType);
  const operatorId = req.headers.get('x-operator-id');
  if (operatorId) headers.set('x-operator-id', operatorId);

  // Preserve explicit admin Authorization header if provided by an administrator.
  const incomingAuth = req.headers.get('authorization');
  let usedEvaluator = false;
  if (incomingAuth && incomingAuth.trim().length > 0) {
    headers.set('authorization', incomingAuth.trim());
  } else {
    const evalTok = await getEvaluatorSessionToken(false);
    if (evalTok) {
      headers.set('authorization', `Bearer ${evalTok}`);
      usedEvaluator = true;
    }
  }

  const method = req.method.toUpperCase();
  const body = method === 'GET' || method === 'HEAD' ? undefined : await req.arrayBuffer();

  let upstream = await fetch(targetUrl, { method, headers, body, cache: 'no-store' });

  // Refresh expired evaluator session once transparently.
  if (upstream.status === 401 && usedEvaluator) {
    const refreshed = await getEvaluatorSessionToken(true);
    if (refreshed) {
      headers.set('authorization', `Bearer ${refreshed}`);
      upstream = await fetch(targetUrl, { method, headers, body, cache: 'no-store' });
    }
  }

  const responseBody = await upstream.arrayBuffer();
  const outHeaders = new Headers();
  const upstreamCT = upstream.headers.get('content-type');
  if (upstreamCT) outHeaders.set('content-type', upstreamCT);
  outHeaders.set('cache-control', 'no-store');
  outHeaders.set('x-auth-mode', incomingAuth ? 'admin' : usedEvaluator ? 'evaluator' : 'none');

  return new NextResponse(responseBody, { status: upstream.status, headers: outHeaders });
}

export const GET = handleProxy;
export const POST = handleProxy;
export const PUT = handleProxy;
