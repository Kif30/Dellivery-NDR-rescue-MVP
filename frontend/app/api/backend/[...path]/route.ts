import { NextRequest, NextResponse } from 'next/server';

const BACKEND_BASE = (
  process.env.BACKEND_API_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  'http://localhost:8000'
).replace(/\/+$/, '');

async function handleProxy(req: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  if (!path || path.length === 0) {
    return NextResponse.json({ detail: 'Invalid API path' }, { status: 400 });
  }

  // Block path traversal and webhook routes from dashboard proxy.
  const joined = path.join('/');
  if (joined.includes('..') || joined.startsWith('webhooks/')) {
    return NextResponse.json({ detail: 'Path not permitted through dashboard proxy' }, { status: 403 });
  }

  const targetUrl = `${BACKEND_BASE}/api/${joined}${req.nextUrl.search}`;
  const headers = new Headers();
  const contentType = req.headers.get('content-type');
  if (contentType) headers.set('content-type', contentType);
  const operatorId = req.headers.get('x-operator-id');
  if (operatorId) headers.set('x-operator-id', operatorId);

  // Forward admin Authorization header when supplied.
  const incomingAuth = req.headers.get('authorization');
  if (incomingAuth && incomingAuth.trim().length > 0) {
    headers.set('authorization', incomingAuth.trim());
  }

  const method = req.method.toUpperCase();
  const body = method === 'GET' || method === 'HEAD' ? undefined : await req.arrayBuffer();
  const upstream = await fetch(targetUrl, { method, headers, body, cache: 'no-store' });

  const responseBody = await upstream.arrayBuffer();
  const outHeaders = new Headers();
  const upstreamCT = upstream.headers.get('content-type');
  if (upstreamCT) outHeaders.set('content-type', upstreamCT);
  outHeaders.set('cache-control', 'no-store');

  return new NextResponse(responseBody, { status: upstream.status, headers: outHeaders });
}

export const GET = handleProxy;
export const POST = handleProxy;
export const PUT = handleProxy;
