import assert from 'node:assert/strict';
import test from 'node:test';
import { buildAuthHeaders } from './app/auth.ts';

test('attaches Bearer Authorization header when token is valid', () => {
  const res = buildAuthHeaders('sample-token-value');
  assert.equal(res.hasToken, true);
  assert.equal(res.hasNonEmptyToken, true);
  assert.equal(res.hasAuthHeader, true);
  assert.equal(res.headers.Authorization, 'Bearer sample-token-value');
});

test('trims whitespace around pasted token', () => {
  const res = buildAuthHeaders('  sample-token-value \n ');
  assert.equal(res.hasToken, true);
  assert.equal(res.hasNonEmptyToken, true);
  assert.equal(res.hasAuthHeader, true);
  assert.equal(res.headers.Authorization, 'Bearer sample-token-value');
});

test('does not attach Authorization header when token is empty or whitespace', () => {
  for (const empty of ['', '   ', null, undefined]) {
    const res = buildAuthHeaders(empty);
    assert.equal(res.hasNonEmptyToken, false);
    assert.equal(res.hasAuthHeader, false);
    assert.equal(res.headers.Authorization, undefined);
  }
});

test('preserves existing headers and replaces differently-cased authorization', () => {
  const res = buildAuthHeaders('abc123', {
    'Content-Type': 'application/json',
    authorization: 'Bearer stale',
    'X-Operator-Id': 'ops-1',
  });
  assert.equal(res.headers['Content-Type'], 'application/json');
  assert.equal(res.headers['X-Operator-Id'], 'ops-1');
  assert.equal(res.headers.Authorization, 'Bearer abc123');
  assert.equal(res.headers.authorization, undefined);
});
