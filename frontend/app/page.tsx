'use client';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { buildAuthHeaders, persistStoredToken, readStoredToken } from './auth';

// Route browser calls through the same-origin Next.js server-side proxy so evaluator access
// works automatically without ever exposing any backend token to client-side JavaScript.
const API = '/api/backend';
const PAGE_SIZE = 20;

type SectionId =
  | 'overview' | 'shipments' | 'conversations' | 'takeover'
  | 'analytics' | 'financial' | 'evaluation' | 'brands'
  | 'voice' | 'health' | 'settings';

type NavItem = { id: SectionId; label: string; group: string; icon: string };
const NAV_ITEMS: NavItem[] = [
  { id: 'overview', label: 'Overview', group: 'Operations', icon: 'M3 12l2-2m0 0l7-7 7 7M5 10v10a1 1 0 001 1h3m10-11l2 2m-2-2v10a1 1 0 01-1 1h-3m-6 0h6' },
  { id: 'shipments', label: 'NDR Shipments', group: 'Operations', icon: 'M20 7l-8-4-8 4m16 0l-8 4m8-4v10l-8 4m0-10L4 7m8 4v10' },
  { id: 'conversations', label: 'Conversations', group: 'Operations', icon: 'M8 10h.01M12 10h.01M16 10h.01M21 12c0 4.418-4.03 8-9 8a9.863 9.863 0 01-4.255-.949L3 20l1.395-3.72C3.512 15.042 3 13.574 3 12c0-4.418 4.03-8 9-8s9 3.582 9 8z' },
  { id: 'takeover', label: 'Human Takeover', group: 'Operations', icon: 'M16 7a4 4 0 11-8 0 4 4 0 018 0zM12 14a7 7 0 00-7 7h14a7 7 0 00-7-7z' },
  { id: 'analytics', label: 'Analytics', group: 'Intelligence', icon: 'M9 19v-6a2 2 0 00-2-2H5a2 2 0 00-2 2v6a2 2 0 002 2h2a2 2 0 002-2zm0 0V9a2 2 0 012-2h2a2 2 0 012 2v10m-6 0a2 2 0 002 2h2a2 2 0 002-2m0 0V5a2 2 0 012-2h2a2 2 0 012 2v14a2 2 0 01-2 2h-2a2 2 0 01-2-2z' },
  { id: 'financial', label: 'Financial Analytics', group: 'Intelligence', icon: 'M12 8c-1.657 0-3 .895-3 2s1.343 2 3 2 3 .895 3 2-1.343 2-3 2m0-8c1.11 0 2.08.402 2.599 1M12 8V7m0 1v8m0 0v1m0-1c-1.11 0-2.08-.402-2.599-1M21 12a9 9 0 11-18 0 9 9 0 0118 0z' },
  { id: 'evaluation', label: 'Evaluation', group: 'Intelligence', icon: 'M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z' },
  { id: 'brands', label: 'Brand Configuration', group: 'Configuration', icon: 'M7 7h.01M7 3h5c.512 0 1.024.195 1.414.586l7 7a2 2 0 010 2.828l-7 7a2 2 0 01-2.828 0l-7-7A2 2 0 013 12V7a4 4 0 014-4z' },
  { id: 'voice', label: 'Voice Operations', group: 'Configuration', icon: 'M3 5a2 2 0 012-2h3.28a1 1 0 01.948.684l1.498 4.493a1 1 0 01-.502 1.21l-2.257 1.13a11.042 11.042 0 005.516 5.516l1.13-2.257a1 1 0 011.21-.502l4.493 1.498a1 1 0 01.684.949V19a2 2 0 01-2 2h-1C9.716 21 3 14.284 3 6V5z' },
  { id: 'health', label: 'System Health', group: 'System', icon: 'M13 10V3L4 14h7v7l9-11h-7z' },
  { id: 'settings', label: 'Settings', group: 'System', icon: 'M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z' },
];

type Conv = {
  id: string; awb: string; ndr_id?: string | null; language: string; reason: string;
  state: string; human_takeover: number; opted_out?: number; outcome: any;
  brand_id?: string; created_at?: string; updated_at?: string; ndr_created_at?: string;
  customer_name?: string | null; payment_mode?: string | null; cod_amount?: number | null; attempt_number?: number | null;
};
type Detail = Conv & {
  messages: { sender: string; text: string; created_at: string }[];
  timeline: { event_type: string; created_at: string; details: any }[];
};
type ConfirmModal = { title: string; body: string; confirmLabel: string; danger?: boolean; onConfirm: () => Promise<void> };

function safeTime(c: Conv) {
  for (const v of [c.ndr_created_at, c.created_at, c.updated_at]) {
    const t = v ? Date.parse(v) : NaN;
    if (!Number.isNaN(t)) return t;
  }
  return 0;
}
function fmtDate(value?: string | null) {
  if (!value) return '—';
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? value : d.toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' });
}
function money(value?: number | null) {
  if (value == null || Number.isNaN(Number(value))) return '—';
  return `₹${Number(value).toLocaleString('en-IN', { maximumFractionDigits: 2 })}`;
}
function badgeClass(state: string) {
  if (state === 'resolved') return 'badge badge-success';
  if (state === 'refused' || state === 'closed_abuse' || state.includes('failed')) return 'badge badge-danger';
  if (state === 'needs_human' || state.startsWith('awaiting_')) return 'badge badge-warning';
  if (state === 'opted_out') return 'badge badge-neutral';
  return 'badge badge-info';
}
function statusLabel(s: string) { return s.replaceAll('_', ' '); }
function Icon({ d }: { d: string }) {
  return <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={d} /></svg>;
}
function useDebounced<T>(value: T, ms: number) {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setDebounced(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return debounced;
}

export default function Home() {
  const [section, setSection] = useState<SectionId>('overview');
  const [collapsed, setCollapsed] = useState(false);
  const [mobileNav, setMobileNav] = useState(false);
  const [token, setToken] = useState('');
  const [tokenDraft, setTokenDraft] = useState('');
  const [authReady, setAuthReady] = useState(false);
  const [authRequired, setAuthRequired] = useState(false);

  // Core data
  const [rows, setRows] = useState<Conv[]>([]);
  const [selected, setSelected] = useState('');
  const [detail, setDetail] = useState<Detail | null>(null);
  const [metrics, setMetrics] = useState<any>({});
  const [analytics, setAnalytics] = useState<any>(null);
  const [evaluation, setEvaluation] = useState<any>(null);
  const [brands, setBrands] = useState<any[]>([]);
  const [health, setHealth] = useState<any>(null);
  const [voiceSessions, setVoiceSessions] = useState<any[]>([]);
  const [settings, setSettings] = useState<any>(null);

  // Filters / Pagination / Sorting
  const [query, setQuery] = useState('');
  const debouncedQuery = useDebounced(query, 180);
  const [statusFilter, setStatusFilter] = useState('all');
  const [brandFilter, setBrandFilter] = useState('');
  const [reasonFilter, setReasonFilter] = useState('');
  const [sortBy, setSortBy] = useState<'newest' | 'oldest' | 'awb' | 'cod_desc'>('newest');
  const [page, setPage] = useState(1);

  // Analytics & Overview filters
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const [ovPreset, setOvPreset] = useState<'all' | 'today' | '7d' | '30d' | 'custom'>('all');
  const [ovStart, setOvStart] = useState('');
  const [ovEnd, setOvEnd] = useState('');
  const [overview, setOverview] = useState<any>(null);

  // Forms
  const [awbInput, setAwbInput] = useState('');
  const [operatorText, setOperatorText] = useState('');
  const [simText, setSimText] = useState('');
  const [brandDraft, setBrandDraft] = useState<any>({
    id: 'brand_new', name: 'New brand', enabled: true,
    supported_languages: ['en'], default_language: 'en',
    reattempt_window_days: 3, reminder_after_hours: 24, max_reminders: 1,
    tone: 'helpful and concise', templates: {}, escalation: { on_write_failure: true, on_abuse: true },
  });
  const [templateText, setTemplateText] = useState('{}');
  const [voiceId, setVoiceId] = useState('');
  const [voiceText, setVoiceText] = useState('');
  const [voiceConf, setVoiceConf] = useState(0.95);
  const [transcriptSession, setTranscriptSession] = useState<any>(null);

  // UI Feedback & concurrency guards
  const [syncing, setSyncing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [lastSynced, setLastSynced] = useState<string | null>(null);
  const [confirmModal, setConfirmModal] = useState<ConfirmModal | null>(null);
  const refreshSeqRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const tokenRef = useRef('');
  const syncPollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const [syncJob, setSyncJob] = useState<any>(null);

  const api = useCallback(async (path: string, init: RequestInit = {}) => {
    // Always read the latest token from ref, React state, or sessionStorage to prevent stale closures.
    const effectiveToken = tokenRef.current || token || readStoredToken();
    const { headers, hasToken, hasNonEmptyToken, hasAuthHeader } = buildAuthHeaders(effectiveToken, init.headers);
    console.debug('[auth] request', {
      path,
      method: init.method || 'GET',
      hasToken,
      hasNonEmptyToken,
      hasAuthHeader,
    });
    const response = await fetch(`${API}${path.replace(/^\/api(?=\/|$)/, '')}`, { ...init, headers });
    if (!response.ok) {
      let msg = `Request failed (${response.status})`;
      try {
        const body = await response.json();
        msg = body.detail || msg;
      } catch {
        const text = await response.text();
        if (text) msg = text;
      }
      if (response.status === 401) {
        setAuthRequired(true);
        msg = 'Dashboard access token required or invalid. Enter your token and click Save.';
      }
      throw new Error(msg);
    }
    setAuthRequired(false);
    return response.json();
  }, [token]);

  const saveToken = useCallback((value: string) => {
    const clean = persistStoredToken(value);
    tokenRef.current = clean;
    setToken(clean);
    setTokenDraft(clean);
    setAuthRequired(false);
    setError('');
    setNotice(clean ? 'Access token saved for this browser tab session.' : 'Access token cleared.');
  }, []);

  useEffect(() => {
    const saved = readStoredToken();
    tokenRef.current = saved;
    if (saved) {
      setToken(saved);
      setTokenDraft(saved);
    }
    setAuthReady(true);
  }, []);

  const loadDashboardData = useCallback(async (signal?: AbortSignal) => {
    const ovParams = new URLSearchParams({ preset: ovPreset });
    if (ovPreset === 'custom') {
      if (ovStart) ovParams.set('start_date', ovStart);
      if (ovEnd) ovParams.set('end_date', ovEnd);
    }
    const [conversations, summary, brandList, analyticsData, overviewData] = await Promise.all([
      api('/api/conversations', { signal }),
      api('/api/metrics', { signal }),
      api('/api/brands', { signal }),
      api('/api/analytics', { signal }),
      api(`/api/overview?${ovParams}`, { signal }),
    ]);
    setRows(Array.isArray(conversations) ? conversations : []);
    setMetrics(summary || {});
    setBrands(Array.isArray(brandList) ? brandList : []);
    setAnalytics(analyticsData);
    setOverview(overviewData);
    setLastSynced(new Date().toLocaleTimeString('en-IN'));
  }, [api, ovPreset, ovStart, ovEnd]);

  const pollSyncJob = useCallback((jobId: string) => {
    if (syncPollRef.current) clearInterval(syncPollRef.current);
    const check = async () => {
      try {
        const status = await api(`/api/ndr/sync/status/${jobId}`);
        setSyncJob(status);
        if (status.status !== 'running') {
          if (syncPollRef.current) { clearInterval(syncPollRef.current); syncPollRef.current = null; }
          setSyncing(false);
          if (status.status === 'failed') {
            setError(`NDR sync failed (${(status.errors || []).map((e: any) => e.error).join(', ') || 'check backend logs'}).`);
          } else if (status.status === 'completed_with_errors') {
            setNotice(`Sync partially completed: ${status.records_saved} new NDRs saved across ${status.pages_fetched} pages.`);
            setError(`Some TMS pages failed (${status.errors.length}). Partial progress was saved.`);
          } else {
            setNotice(`Sync completed: ${status.records_saved} new NDR${status.records_saved === 1 ? '' : 's'} saved (${status.records_processed} processed across ${status.pages_fetched} pages).`);
            setError('');
          }
          setPage(1);
          await loadDashboardData();
        }
      } catch (e: any) {
        if (syncPollRef.current) { clearInterval(syncPollRef.current); syncPollRef.current = null; }
        setSyncing(false);
        setError(e.message || 'Failed to check sync status.');
      }
    };
    void check();
    syncPollRef.current = setInterval(() => void check(), 2000);
  }, [api, loadDashboardData]);

  const refresh = useCallback(async (syncTms = false) => {
    const seq = ++refreshSeqRef.current;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    if (syncTms) {
      setSyncing(true);
      setError('');
      try {
        const syncRes = await api('/api/ndr/sync', { method: 'POST', signal: controller.signal });
        if (syncRes?.job_id) {
          setSyncJob(syncRes);
          setNotice(syncRes.already_running
            ? 'A TMS sync job is already running. Showing live progress…'
            : 'Background TMS sync started. Fetching pages incrementally…');
          pollSyncJob(syncRes.job_id);
        }
      } catch (e: any) {
        if (e.name === 'AbortError') return;
        setSyncing(false);
        setError(e.message || 'Failed to start NDR sync.');
      }
    }
    try {
      await loadDashboardData(controller.signal);
      if (seq !== refreshSeqRef.current) return;
      if (!syncTms) setError('');
    } catch (e: any) {
      if (e.name === 'AbortError') return;
      if (seq === refreshSeqRef.current) setError(e.message || 'Unable to load dashboard data from backend.');
    }
  }, [api, loadDashboardData, pollSyncJob]);

  const openConversation = useCallback(async (id: string, switchTab = false) => {
    setSelected(id);
    if (switchTab) setSection('conversations');
    try {
      setDetail(await api(`/api/conversations/${id}`));
    } catch (e: any) {
      setError(e.message);
    }
  }, [api, ovPreset, ovStart, ovEnd]);

  useEffect(() => {
    if (!authReady) return;
    if (authRequired && !token.trim()) return;
    void refresh(true);
    const timer = setInterval(() => {
      if (!authRequired || token.trim()) void refresh(false);
    }, 12000);
    return () => {
      clearInterval(timer);
      if (syncPollRef.current) { clearInterval(syncPollRef.current); syncPollRef.current = null; }
      abortRef.current?.abort();
    };
  }, [refresh, authReady, authRequired, token]);

  useEffect(() => {
    if (!authReady || (authRequired && !token.trim())) return;
    if (!selected || (section !== 'conversations' && section !== 'takeover')) return;
    const timer = setInterval(() => void openConversation(selected), 8000);
    return () => clearInterval(timer);
  }, [selected, section, openConversation, authReady, authRequired, token]);

  useEffect(() => {
    if (!authReady) return;
    if (authRequired && !token.trim()) return;
    async function loadSection() {
      try {
        if (section === 'analytics' || section === 'financial') {
          const params = new URLSearchParams();
          if (startDate) params.set('start_date', startDate);
          if (endDate) params.set('end_date', endDate);
          if (brandFilter) params.set('brand_id', brandFilter);
          setAnalytics(await api(`/api/analytics?${params}`));
        }
        if (section === 'evaluation') setEvaluation(await api('/api/evaluation'));
        if (section === 'brands') {
          const list = await api('/api/brands');
          setBrands(list);
          if (list.length && !list.some((b: any) => b.id === brandDraft.id)) {
            const first = list[0];
            setBrandDraft({ id: first.id, name: first.name, enabled: first.enabled, ...first.config });
            setTemplateText(JSON.stringify(first.config.templates || {}, null, 2));
          }
        }
        if (section === 'voice') setVoiceSessions(await api('/api/voice/sessions'));
        if (section === 'health') setHealth(await api('/api/system/health'));
        if (section === 'settings') setSettings(await api('/api/settings'));
      } catch (e: any) {
        setError(e.message);
      }
    }
    void loadSection();
  }, [section, api, startDate, endDate, brandFilter, authReady, authRequired, token]);

  // Derived data
  const handoffCount = useMemo(() => rows.filter(r => r.human_takeover === 1 || r.state === 'needs_human').length, [rows]);
  const openCount = useMemo(() => rows.filter(r => !['resolved', 'refused', 'opted_out', 'closed_abuse'].includes(r.state)).length, [rows]);
  const reasons = useMemo(() => Array.from(new Set(rows.map(r => r.reason).filter(Boolean))).sort(), [rows]);

  const statusDist = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const r of rows) counts[r.state] = (counts[r.state] || 0) + 1;
    return Object.entries(counts).sort((a, b) => b[1] - a[1]);
  }, [rows]);

  const filteredRows = useMemo(() => {
    const q = debouncedQuery.trim().toLowerCase();
    const list = rows.filter(x => {
      if (section === 'takeover' && !(x.human_takeover === 1 || x.state === 'needs_human')) return false;
      if (statusFilter !== 'all' && x.state !== statusFilter) return false;
      if (brandFilter && (x.brand_id || 'default') !== brandFilter) return false;
      if (reasonFilter && x.reason !== reasonFilter) return false;
      if (!q) return true;
      return `${x.awb} ${x.ndr_id || ''} ${x.customer_name || ''} ${x.reason} ${x.state} ${x.brand_id || ''}`.toLowerCase().includes(q);
    });
    return [...list].sort((a, b) => {
      if (sortBy === 'oldest') return safeTime(a) - safeTime(b);
      if (sortBy === 'awb') return a.awb.localeCompare(b.awb);
      if (sortBy === 'cod_desc') return (b.cod_amount || 0) - (a.cod_amount || 0);
      return safeTime(b) - safeTime(a);
    });
  }, [rows, section, statusFilter, brandFilter, reasonFilter, debouncedQuery, sortBy]);

  const totalPages = Math.max(1, Math.ceil(filteredRows.length / PAGE_SIZE));
  const currentPage = Math.min(page, totalPages);
  const pagedRows = useMemo(() => filteredRows.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE), [filteredRows, currentPage]);

  // Actions
  async function loadShipment(e: React.FormEvent) {
    e.preventDefault();
    if (!awbInput.trim()) return;
    setBusy(true);
    setError('');
    try {
      const res = await api('/api/conversations/start', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ awb: awbInput.trim() }),
      });
      setAwbInput('');
      setPage(1);
      setNotice('Shipment conversation loaded.');
      await refresh(false);
      await openConversation(res.conversation_id, true);
    } catch (err: any) {
      setError(err.message);
    } finally { setBusy(false); }
  }

  async function sendOperatorReply() {
    if (!selected || !operatorText.trim()) return;
    setBusy(true); setError('');
    try {
      await api(`/api/conversations/${selected}/operator-reply`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: operatorText }),
      });
      setOperatorText('');
      setNotice('Operator reply recorded.');
      await openConversation(selected);
      await refresh(false);
    } catch (err: any) { setError(err.message); } finally { setBusy(false); }
  }

  async function sendSimulation() {
    if (!selected || !simText.trim()) return;
    setBusy(true); setError('');
    try {
      await api(`/api/conversations/${selected}/simulate`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: simText }),
      });
      setSimText('');
      setNotice('Simulated customer message processed.');
      await openConversation(selected);
      await refresh(false);
    } catch (err: any) { setError(err.message); } finally { setBusy(false); }
  }

  async function toggleTakeover(enabled: boolean) {
    if (!selected) return;
    const execute = async () => {
      setBusy(true); setError('');
      try {
        await api(`/api/conversations/${selected}/takeover`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ enabled }),
        });
        setNotice(enabled ? 'Human takeover activated. AI replies are paused.' : 'Control returned to AI agent.');
        await openConversation(selected);
        await refresh(false);
      } catch (err: any) { setError(err.message); } finally { setBusy(false); }
    };
    if (!enabled) {
      setConfirmModal({
        title: 'Return control to AI?',
        body: 'The automated NDR rescue agent will resume responding to new customer messages on this conversation.',
        confirmLabel: 'Resume AI',
        onConfirm: execute,
      });
      return;
    }
    await execute();
  }

  async function saveBrand() {
    setBusy(true); setError('');
    try {
      const parsedTemplates = JSON.parse(templateText || '{}');
      const langs = Array.isArray(brandDraft.supported_languages)
        ? brandDraft.supported_languages
        : String(brandDraft.supported_languages).split(',').map(v => v.trim()).filter(Boolean);
      const payload = { ...brandDraft, supported_languages: langs, templates: parsedTemplates };
      await api(`/api/brands/${payload.id}`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      setBrands(await api('/api/brands'));
      setNotice(`Saved configuration for brand "${payload.name}".`);
    } catch (err: any) { setError(err.message); } finally { setBusy(false); }
  }

  async function startVoice() {
    if (!selected) return;
    setBusy(true); setError('');
    try {
      const res = await api('/api/voice/sessions', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ conversation_id: selected }),
      });
      setVoiceId(res.session_id);
      setVoiceSessions(await api('/api/voice/sessions'));
      setNotice('Mock voice session started (no live phone call placed).');
    } catch (err: any) { setError(err.message); } finally { setBusy(false); }
  }

  async function submitVoiceTranscript() {
    if (!voiceId || !voiceText.trim()) return;
    setBusy(true); setError('');
    try {
      await api(`/api/voice/sessions/${voiceId}/transcript`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: voiceText, confidence: voiceConf }),
      });
      setVoiceText('');
      setVoiceSessions(await api('/api/voice/sessions'));
      if (selected) await openConversation(selected);
      setNotice('Voice transcript processed.');
    } catch (err: any) { setError(err.message); } finally { setBusy(false); }
  }

  async function completeVoice(sessionId: string) {
    setBusy(true); setError('');
    try {
      await api(`/api/voice/sessions/${sessionId}/complete`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ outcome: 'completed_by_operator', duration_seconds: 60 }),
      });
      if (voiceId === sessionId) setVoiceId('');
      setVoiceSessions(await api('/api/voice/sessions'));
      setNotice('Voice session marked completed.');
    } catch (err: any) { setError(err.message); } finally { setBusy(false); }
  }

  async function runReminders() {
    setBusy(true); setError('');
    try {
      const res = await api('/api/reminders/run', { method: 'POST' });
      setNotice(`Reminder job completed. Reminders sent: ${res.reminders_sent}.`);
      await refresh(false);
    } catch (err: any) { setError(err.message); } finally { setBusy(false); }
  }

  async function checkTmsHealth() {
    setBusy(true); setError('');
    try {
      await api('/api/system/health/tms', { method: 'POST' });
      setHealth(await api('/api/system/health'));
      setNotice('TMS connectivity check succeeded.');
    } catch (err: any) {
      setError(err.message);
      try { setHealth(await api('/api/system/health')); } catch {}
    } finally { setBusy(false); }
  }

  const currentNav = NAV_ITEMS.find(n => n.id === section)!;
  const groups = ['Operations', 'Intelligence', 'Configuration', 'System'];

  return (
    <div className="app-shell">
      <div className={`mobile-backdrop ${mobileNav ? 'open' : ''}`} onClick={() => setMobileNav(false)} />

      <aside className={`sidebar ${collapsed ? 'collapsed' : ''} ${mobileNav ? 'mobile-open' : ''}`} aria-label="Main navigation">
        <div className="sidebar-brand">
          <div className="brand-mark">
            <span className="brand-logo">D</span>
            <span className="brand-text">
              Dellivery
              <span className="brand-sub">NDR Rescue</span>
            </span>
          </div>
          <button
            className="icon-btn"
            aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            onClick={() => setCollapsed(c => !c)}
          >
            <Icon d={collapsed ? 'M9 5l7 7-7 7' : 'M15 19l-7-7 7-7'} />
          </button>
        </div>

        <nav className="sidebar-nav">
          {groups.map(group => (
            <div key={group}>
              <div className="nav-group-label">{group}</div>
              {NAV_ITEMS.filter(item => item.group === group).map(item => (
                <button
                  key={item.id}
                  className={`nav-item ${section === item.id ? 'active' : ''}`}
                  aria-current={section === item.id ? 'page' : undefined}
                  onClick={() => { setSection(item.id); setMobileNav(false); setPage(1); }}
                  title={collapsed ? item.label : undefined}
                >
                  <Icon d={item.icon} />
                  <span className="nav-label">{item.label}</span>
                  {item.id === 'takeover' && handoffCount > 0 && (
                    <span className="nav-badge">{handoffCount}</span>
                  )}
                </button>
              ))}
            </div>
          ))}
        </nav>

        <div className="sidebar-footer">
          <span className="nav-label">IST · Asia/Kolkata</span>
        </div>
      </aside>

      <div className="main-col">
        <header className="topbar">
          <div className="topbar-left">
            <button className="icon-btn mobile-menu-btn" aria-label="Open menu" onClick={() => setMobileNav(true)}>
              <Icon d="M4 6h16M4 12h16M4 18h16" />
            </button>
            <div>
              <div className="breadcrumbs">{currentNav.group} / {currentNav.label}</div>
              <h1 className="page-title">{currentNav.label}</h1>
            </div>
          </div>
          <div className="topbar-right">
            {lastSynced && <span className="sync-meta">Synced {lastSynced}</span>}
            <form
              style={{ display: 'flex', alignItems: 'center', gap: 6 }}
              onSubmit={e => { e.preventDefault(); saveToken(tokenDraft); }}
            >
              <span className={token ? 'badge badge-success' : 'badge badge-info'}>
                {token ? 'Admin' : 'Evaluator'}
              </span>
              <input
                className="token-input"
                type="password"
                aria-label="Admin access token"
                placeholder="Admin token (optional)"
                value={tokenDraft}
                onChange={e => setTokenDraft(e.target.value)}
              />
              <button className="btn btn-secondary btn-sm" type="submit">
                Save
              </button>
              {token && (
                <button className="btn btn-secondary btn-sm" type="button" onClick={() => saveToken('')}>
                  Clear
                </button>
              )}
            </form>
            <button className="btn btn-primary btn-sm" disabled={syncing} onClick={() => void refresh(true)}>
              {syncing && <span className="spinner" />}
              {syncing ? 'Syncing…' : 'Refresh / Sync'}
            </button>
          </div>
        </header>

        <main className="page-content">
          {error && (
            <div className="banner banner-error" role="alert">
              <span>{error}</span>
              <button className="banner-close" aria-label="Dismiss error" onClick={() => setError('')}>×</button>
            </div>
          )}
          {syncJob?.status === 'running' && (
            <div className="banner banner-info" role="status">
              <span>
                Background sync running — page {syncJob.current_page ?? 1} ({syncJob.pages_fetched ?? 0} fetched, {syncJob.records_processed ?? 0} processed, {syncJob.records_saved ?? 0} new saved)
              </span>
            </div>
          )}
          {notice && (
            <div className="banner banner-success" role="status">
              <span>{notice}</span>
              <button className="banner-close" aria-label="Dismiss notice" onClick={() => setNotice('')}>×</button>
            </div>
          )}

          {/* OVERVIEW COMMAND CENTRE */}
          {section === 'overview' && (
            <>
              <div className="ov-filter-bar">
                <div className="segmented" role="group" aria-label="Overview date range">
                  {([['all', 'All time'], ['today', 'Today'], ['7d', 'Last 7 days'], ['30d', 'Last 30 days'], ['custom', 'Custom']] as const).map(([key, label]) => (
                    <button key={key} className={`seg-btn ${ovPreset === key ? 'active' : ''}`} onClick={() => setOvPreset(key)}>{label}</button>
                  ))}
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  {ovPreset === 'custom' && (
                    <>
                      <input className="input" type="date" aria-label="Overview start date" value={ovStart} onChange={e => setOvStart(e.target.value)} />
                      <input className="input" type="date" aria-label="Overview end date" value={ovEnd} onChange={e => setOvEnd(e.target.value)} />
                    </>
                  )}
                  <span className="text-sm text-muted">Timezone: Asia/Kolkata (IST)</span>
                </div>
              </div>

              {!overview ? (
                <div className="card"><div className="empty-state">Loading operational summary…</div></div>
              ) : (
                <>
                  <div className="ov-kpi-grid">
                    <button className="ov-kpi tone-info" onClick={() => { setStatusFilter('all'); setPage(1); setSection('shipments'); }}>
                      <span className="ov-kpi-label">Open NDR Shipments</span>
                      <strong className="ov-kpi-val">{overview.kpis.open_ndr_shipments}</strong>
                      <span className="ov-kpi-def">Unresolved in queue</span>
                    </button>
                    <button className="ov-kpi" onClick={() => { setStatusFilter('all'); setPage(1); setSection('conversations'); }}>
                      <span className="ov-kpi-label">Contacted Customers</span>
                      <strong className="ov-kpi-val">{overview.kpis.contacted_customers}</strong>
                      <span className="ov-kpi-def">≥1 outbound message</span>
                    </button>
                    <button className="ov-kpi tone-success" onClick={() => { setStatusFilter('resolved'); setPage(1); setSection('shipments'); }}>
                      <span className="ov-kpi-label">Verified Rescued</span>
                      <strong className="ov-kpi-val">{overview.kpis.verified_rescued_shipments}</strong>
                      <span className="ov-kpi-def">Confirmed TMS event</span>
                    </button>
                    <button className="ov-kpi" onClick={() => { setStatusFilter('all'); setPage(1); setSection('conversations'); }}>
                      <span className="ov-kpi-label">Pending Responses</span>
                      <strong className="ov-kpi-val">{overview.kpis.pending_customer_responses}</strong>
                      <span className="ov-kpi-def">Awaiting customer reply</span>
                    </button>
                    <button className="ov-kpi tone-warn" onClick={() => { setStatusFilter('all'); setPage(1); setSection('takeover'); }}>
                      <span className="ov-kpi-label">Human Intervention</span>
                      <strong className="ov-kpi-val">{overview.kpis.human_intervention_required}</strong>
                      <span className="ov-kpi-def">Takeover or escalation</span>
                    </button>
                    <button className="ov-kpi tone-danger" onClick={() => { setStatusFilter('refused'); setPage(1); setSection('shipments'); }}>
                      <span className="ov-kpi-label">RTO Cases</span>
                      <strong className="ov-kpi-val">{overview.kpis.rto_cases}</strong>
                      <span className="ov-kpi-def">Customer-confirmed RTO</span>
                    </button>
                  </div>

                  <div className="ov-main-grid">
                    <div className="card">
                      <div className="card-header">
                        <div>
                          <h2 className="card-title">Priority Queue</h2>
                          <div className="card-subtitle">Human handoffs, failed writebacks, and open NDRs needing immediate action</div>
                        </div>
                        <button className="btn btn-secondary btn-sm" onClick={() => setSection('shipments')}>All shipments</button>
                      </div>
                      {!overview.priority_queue.length ? (
                        <div className="empty-state">No shipments currently require immediate attention in this range.</div>
                      ) : (
                        <div className="table-wrap">
                          <table>
                            <thead><tr><th>AWB / NDR</th><th>Priority</th><th>Brand</th><th>Status</th><th>Action</th></tr></thead>
                            <tbody>
                              {overview.priority_queue.map((item: any) => (
                                <tr key={item.id} className="clickable" onClick={() => void openConversation(item.id, true)}>
                                  <td><div className="mono" style={{ fontWeight: 700 }}>{item.awb}</div>{item.ndr_id && <div className="text-muted" style={{ fontSize: 11 }}>{item.ndr_id}</div>}</td>
                                  <td>
                                    <span className={item.human_takeover || item.state === 'needs_human' ? 'badge badge-warning' : item.has_failed_writeback ? 'badge badge-danger' : 'badge badge-info'}>
                                      {item.priority_label}
                                    </span>
                                  </td>
                                  <td>{item.brand_id}</td>
                                  <td><span className={badgeClass(item.state)}>{statusLabel(item.state)}</span></td>
                                  <td><button className="btn btn-secondary btn-sm" onClick={e => { e.stopPropagation(); void openConversation(item.id, true); }}>Open</button></td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      )}
                    </div>

                    <div className="ov-side-stack">
                      <div className="card">
                        <div className="card-header">
                          <div>
                            <h2 className="card-title">Recent Activity</h2>
                            <div className="card-subtitle">Actual timeline events recorded in SQLite</div>
                          </div>
                        </div>
                        {!overview.recent_activity.length ? (
                          <div className="empty-state">No recorded events in this date range.</div>
                        ) : (
                          <div className="feed-list">
                            {overview.recent_activity.map((ev: any, idx: number) => (
                              <div key={idx} className="feed-item">
                                <div>
                                  <div className="feed-awb">{ev.awb}</div>
                                  <div className="feed-label">{ev.label}</div>
                                </div>
                                <span className="feed-time">{fmtDate(ev.created_at)}</span>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>

                      <div className="card">
                        <div className="card-header">
                          <div>
                            <h2 className="card-title">Shipment Status Overview</h2>
                            <div className="card-subtitle">{overview.performance.total_shipments} total in selected period</div>
                          </div>
                        </div>
                        {!overview.status_breakdown.length ? (
                          <div className="empty-state">No data yet for this period.</div>
                        ) : (
                          <div className="dist-list">
                            {overview.status_breakdown.map((row: any) => {
                              const pct = overview.performance.total_shipments ? Math.round((row.count / overview.performance.total_shipments) * 100) : 0;
                              const fillCls = row.state === 'resolved' ? 'success' : row.state === 'needs_human' || row.state.startsWith('awaiting_') ? 'warning' : row.state === 'refused' ? 'danger' : '';
                              return (
                                <div key={row.state} className="dist-row">
                                  <span style={{ textTransform: 'capitalize' }}>{statusLabel(row.state)}</span>
                                  <div className="dist-track"><div className={`dist-fill ${fillCls}`} style={{ width: `${pct}%` }} /></div>
                                  <strong style={{ textAlign: 'right' }}>{row.count}</strong>
                                </div>
                              );
                            })}
                          </div>
                        )}
                      </div>
                    </div>
                  </div>

                  <div className="card">
                    <div className="card-header">
                      <div>
                        <h2 className="card-title">Operational Performance</h2>
                        <div className="card-subtitle">Calculated strictly from recorded backend outcomes</div>
                      </div>
                    </div>
                    <div className="ov-perf-grid">
                      <div className="ov-metric-box">
                        <span>Contact Rate</span>
                        <strong>{overview.performance.contact_rate_percent == null ? 'No data yet' : `${overview.performance.contact_rate_percent}%`}</strong>
                        <small>Contacted ÷ total NDRs</small>
                      </div>
                      <div className="ov-metric-box">
                        <span>Resolution Rate</span>
                        <strong>{overview.performance.resolution_rate_percent == null ? 'No data yet' : `${overview.performance.resolution_rate_percent}%`}</strong>
                        <small>(Verified rescued + RTO + opt-out) ÷ total</small>
                      </div>
                      <div className="ov-metric-box">
                        <span>Verified Rescue Rate</span>
                        <strong>{overview.performance.verified_rescue_rate_percent == null ? 'No data yet' : `${overview.performance.verified_rescue_rate_percent}%`}</strong>
                        <small>Verified rescued ÷ contacted</small>
                      </div>
                      <div className="ov-metric-box">
                        <span>Avg Resolution Time</span>
                        <strong>{overview.performance.average_resolution_seconds == null ? 'Not available' : `${Math.round(overview.performance.average_resolution_seconds / 60)} min`}</strong>
                        <small>For verified rescued cases</small>
                      </div>
                      <div className="ov-metric-box">
                        <span>Failed Writebacks</span>
                        <strong>{overview.performance.failed_writebacks}</strong>
                        <small>TMS writeback_failed events</small>
                      </div>
                    </div>
                  </div>

                  <div className="card">
                    <div className="card-header">
                      <div>
                        <h2 className="card-title">Financial Summary <span className="est-tag">Estimate</span></h2>
                        <div className="card-subtitle">
                          Assumption-based estimates using only verified rescued shipments (RTO {money(overview.financial.assumptions.cost_per_rto)}, ops {money(overview.financial.assumptions.operational_cost_per_conversation)}/conv).
                        </div>
                      </div>
                      <button className="btn btn-secondary btn-sm" onClick={() => setSection('financial')}>Detailed financials</button>
                    </div>
                    <div className="ov-fin-grid">
                      <div className="ov-metric-box">
                        <span>Est. RTO Cost Avoided</span>
                        <strong>{money(overview.financial.estimated_rto_cost_avoided)}</strong>
                        <small>Verified rescued × RTO cost</small>
                      </div>
                      <div className="ov-metric-box">
                        <span>Est. Savings</span>
                        <strong>{money(overview.financial.estimated_savings)}</strong>
                        <small>Avoided RTO − est. ops cost</small>
                      </div>
                      <div className="ov-metric-box">
                        <span>Cost per Verified Rescued</span>
                        <strong>{overview.financial.cost_per_verified_rescued == null ? 'Not measured' : money(overview.financial.cost_per_verified_rescued)}</strong>
                        <small>{overview.financial.actual_operating_cost_available ? 'Actual ops cost enabled' : 'Ops cost not configured'}</small>
                      </div>
                    </div>
                  </div>
                </>
              )}
            </>
          )}

          {/* NDR SHIPMENTS TABLE */}
          {section === 'shipments' && (
            <div className="card">
              <div className="card-header">
                <div>
                  <h2 className="card-title">NDR Shipments Queue</h2>
                  <div className="card-subtitle">{filteredRows.length} shipment{filteredRows.length === 1 ? '' : 's'} matching current filters</div>
                </div>
                <form className="start-form-row" onSubmit={loadShipment}>
                  <input className="input" style={{ width: 200 }} placeholder="Load AWB manually…" value={awbInput} onChange={e => setAwbInput(e.target.value)} aria-label="Load AWB manually" />
                  <button className="btn btn-secondary btn-sm" disabled={busy || !awbInput.trim()}>Load</button>
                </form>
              </div>

              <div className="toolbar">
                <input className="input search-input" placeholder="Search AWB, NDR ID, customer, brand or reason…" value={query} onChange={e => { setQuery(e.target.value); setPage(1); }} aria-label="Search shipments" />
                <select className="select" value={statusFilter} onChange={e => { setStatusFilter(e.target.value); setPage(1); }} aria-label="Filter by status">
                  <option value="all">All statuses</option>
                  <option value="started">Started</option>
                  <option value="awaiting_slot">Awaiting slot</option>
                  <option value="awaiting_address">Awaiting address</option>
                  <option value="awaiting_address_confirmation">Awaiting address confirm</option>
                  <option value="awaiting_slot_confirmation">Awaiting slot confirm</option>
                  <option value="resolved">Resolved</option>
                  <option value="refused">RTO confirmed</option>
                  <option value="needs_human">Needs human</option>
                  <option value="opted_out">Opted out</option>
                </select>
                <select className="select" value={brandFilter} onChange={e => { setBrandFilter(e.target.value); setPage(1); }} aria-label="Filter by brand">
                  <option value="">All brands</option>
                  {brands.map(b => <option key={b.id} value={b.id}>{b.name}</option>)}
                </select>
                <select className="select" value={reasonFilter} onChange={e => { setReasonFilter(e.target.value); setPage(1); }} aria-label="Filter by reason">
                  <option value="">All reasons</option>
                  {reasons.map(r => <option key={r} value={r}>{statusLabel(r)}</option>)}
                </select>
                <select className="select" value={sortBy} onChange={e => setSortBy(e.target.value as any)} aria-label="Sort shipments">
                  <option value="newest">Newest first</option>
                  <option value="oldest">Oldest first</option>
                  <option value="awb">AWB A–Z</option>
                  <option value="cod_desc">COD High–Low</option>
                </select>
              </div>

              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>AWB / NDR ID</th>
                      <th>Customer</th>
                      <th>Brand</th>
                      <th>Reason</th>
                      <th>Payment</th>
                      <th>COD</th>
                      <th>Attempt</th>
                      <th>Attempt Date</th>
                      <th>Status</th>
                      <th>Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {pagedRows.length === 0 ? (
                      <tr><td colSpan={10}><div className="empty-state">{rows.length ? 'No shipments match your filters.' : 'No NDR shipments loaded yet.'}</div></td></tr>
                    ) : pagedRows.map(r => (
                      <tr key={r.id} className="clickable" onClick={() => void openConversation(r.id, true)}>
                        <td><div className="mono" style={{ fontWeight: 700 }}>{r.awb}</div>{r.ndr_id && <div className="text-muted" style={{ fontSize: 11 }}>{r.ndr_id}</div>}</td>
                        <td>{r.customer_name || <span className="text-muted">—</span>}</td>
                        <td>{r.brand_id || 'default'}</td>
                        <td>{statusLabel(r.reason)}</td>
                        <td>{r.payment_mode || <span className="text-muted">—</span>}</td>
                        <td>{money(r.cod_amount)}</td>
                        <td>{r.attempt_number ?? <span className="text-muted">—</span>}</td>
                        <td className="text-sm text-muted">{fmtDate(r.ndr_created_at || r.created_at)}</td>
                        <td>
                          <span className={badgeClass(r.state)}>{statusLabel(r.state)}</span>
                          {r.human_takeover === 1 && <span className="badge badge-warning" style={{ marginLeft: 4 }}>Human</span>}
                        </td>
                        <td><button className="btn btn-secondary btn-sm" onClick={e => { e.stopPropagation(); void openConversation(r.id, true); }}>Open</button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="pagination">
                <span>Showing {filteredRows.length ? (currentPage - 1) * PAGE_SIZE + 1 : 0}–{Math.min(currentPage * PAGE_SIZE, filteredRows.length)} of {filteredRows.length}</span>
                <div className="pagination-actions">
                  <button className="btn btn-secondary btn-sm" disabled={currentPage <= 1} onClick={() => setPage(p => Math.max(1, p - 1))}>Prev</button>
                  <span>Page {currentPage} / {totalPages}</span>
                  <button className="btn btn-secondary btn-sm" disabled={currentPage >= totalPages} onClick={() => setPage(p => Math.min(totalPages, p + 1))}>Next</button>
                </div>
              </div>
            </div>
          )}

          {/* CONVERSATIONS & HUMAN TAKEOVER */}
          {(section === 'conversations' || section === 'takeover') && (
            <div className="conv-workspace">
              <div className="card conv-list-panel">
                <div className="card-header" style={{ marginBottom: 4 }}>
                  <div>
                    <h2 className="card-title">{section === 'takeover' ? 'Human Handoffs' : 'Conversations'}</h2>
                    <div className="card-subtitle">{filteredRows.length} in queue</div>
                  </div>
                </div>
                <form className="start-form" onSubmit={loadShipment}>
                  <div className="start-form-row">
                    <input className="input" placeholder="AWB / tracking number" value={awbInput} onChange={e => setAwbInput(e.target.value)} aria-label="Open NDR by AWB" />
                    <button className="btn btn-primary btn-sm" disabled={busy || !awbInput.trim()}>Load</button>
                  </div>
                </form>
                <input className="input" placeholder="Search AWB, NDR ID, reason…" value={query} onChange={e => { setQuery(e.target.value); setPage(1); }} aria-label="Search conversations" />
                <select className="select" value={statusFilter} onChange={e => { setStatusFilter(e.target.value); setPage(1); }} aria-label="Filter conversation status">
                  <option value="all">All statuses</option>
                  <option value="started">Started</option>
                  <option value="awaiting_slot">Awaiting slot</option>
                  <option value="awaiting_address">Awaiting address</option>
                  <option value="resolved">Resolved</option>
                  <option value="refused">RTO confirmed</option>
                  <option value="needs_human">Needs human</option>
                  <option value="opted_out">Opted out</option>
                </select>
                <div className="conv-items">
                  {pagedRows.length === 0 ? (
                    <div className="empty-state">{section === 'takeover' ? 'No conversations currently need human intervention.' : 'No matching conversations.'}</div>
                  ) : pagedRows.map(c => (
                    <button key={c.id} className={`conv-item ${selected === c.id ? 'active' : ''}`} onClick={() => void openConversation(c.id)}>
                      <div className="conv-item-top">
                        <strong className="mono">{c.awb}</strong>
                        <span className={badgeClass(c.state)}>{statusLabel(c.state)}</span>
                      </div>
                      <div className="conv-item-meta">{c.customer_name || 'Customer'} · {c.brand_id || 'default'} · {c.language.toUpperCase()}</div>
                      <div className="conv-item-meta">{statusLabel(c.reason)}{c.human_takeover === 1 ? ' · Human handling' : ''}{c.outcome?.escalation_reason === 'CUSTOMER_REQUESTED_HUMAN' ? ' · Customer requested human' : ''}</div>
                    </button>
                  ))}
                </div>
                {filteredRows.length > PAGE_SIZE && (
                  <div className="pagination">
                    <button className="btn btn-secondary btn-sm" disabled={currentPage <= 1} onClick={() => setPage(p => Math.max(1, p - 1))}>Prev</button>
                    <span>{currentPage}/{totalPages}</span>
                    <button className="btn btn-secondary btn-sm" disabled={currentPage >= totalPages} onClick={() => setPage(p => Math.min(totalPages, p + 1))}>Next</button>
                  </div>
                )}
              </div>

              <div className="card conv-detail-panel">
                {!detail ? (
                  <div className="empty-state" style={{ padding: '80px 16px' }}>Select a conversation from the queue to inspect messages, simulate customer replies, or take over.</div>
                ) : (
                  <>
                    <div className="card-header" style={{ marginBottom: 0 }}>
                      <div>
                        <h2 className="card-title mono">{detail.awb} {detail.ndr_id ? <span className="text-muted">({detail.ndr_id})</span> : null}</h2>
                        <div className="card-subtitle">
                          <span className={badgeClass(detail.state)}>{statusLabel(detail.state)}</span>
                          {' '}
                          {detail.human_takeover === 1
                            ? <span className="badge badge-warning">Human Operator Active · AI Paused</span>
                            : <span className="badge badge-info">AI Agent Active</span>}
                          {detail.outcome?.escalation_reason === 'CUSTOMER_REQUESTED_HUMAN' && (
                            <> <span className="badge badge-danger">CUSTOMER_REQUESTED_HUMAN</span></>
                          )}
                        </div>
                      </div>
                      <div style={{ display: 'flex', gap: 8 }}>
                        <button
                          className={`btn btn-sm ${detail.human_takeover ? 'btn-primary' : 'btn-warning'}`}
                          disabled={busy}
                          onClick={() => void toggleTakeover(!detail.human_takeover)}
                        >
                          {detail.human_takeover ? 'Return to AI' : 'Take Over Conversation'}
                        </button>
                      </div>
                    </div>

                    <div className="meta-strip">
                      <div className="meta-cell"><span>Customer</span><strong>{detail.customer_name || '—'}</strong></div>
                      <div className="meta-cell"><span>Brand</span><strong>{detail.brand_id || 'default'}</strong></div>
                      <div className="meta-cell"><span>Reason</span><strong>{statusLabel(detail.reason)}</strong></div>
                      <div className="meta-cell"><span>Language</span><strong>{detail.language.toUpperCase()}</strong></div>
                      <div className="meta-cell"><span>Payment / COD</span><strong>{detail.payment_mode || '—'} {detail.cod_amount != null ? `(${money(detail.cod_amount)})` : ''}</strong></div>
                      <div className="meta-cell"><span>Attempt</span><strong>{detail.attempt_number ?? '—'}</strong></div>
                    </div>

                    <div className="chat-thread" aria-label="Conversation messages">
                      {detail.messages.map((m, i) => (
                        <div key={i} className={`msg-bubble ${m.sender}`}>
                          <div className="msg-sender">{m.sender === 'operator' ? 'Human Operator' : m.sender === 'customer' ? 'Customer' : 'AI Agent'}</div>
                          <div>{m.text}</div>
                          <div className="msg-time">{fmtDate(m.created_at)}</div>
                        </div>
                      ))}
                    </div>

                    {detail.human_takeover === 1 ? (
                      <div className="composer-box op-box">
                        <strong className="text-sm">Human Operator Reply (AI automation paused)</strong>
                        <div className="composer-row">
                          <input
                            className="input"
                            value={operatorText}
                            onChange={e => setOperatorText(e.target.value)}
                            placeholder="Write an operator reply to the customer…"
                            onKeyDown={e => e.key === 'Enter' && void sendOperatorReply()}
                          />
                          <button className="btn btn-primary btn-sm" disabled={busy || !operatorText.trim()} onClick={() => void sendOperatorReply()}>Send Operator Reply</button>
                        </div>
                      </div>
                    ) : (
                      <div className="composer-box sim-box">
                        <strong className="text-sm">Customer Simulation (Testing Only — Distinct from Operator Replies)</strong>
                        <div className="composer-row">
                          <input
                            className="input"
                            value={simText}
                            onChange={e => setSimText(e.target.value)}
                            placeholder="Simulate a customer message (e.g. tomorrow morning, address, prepaid, STOP)…"
                            onKeyDown={e => e.key === 'Enter' && void sendSimulation()}
                          />
                          <button className="btn btn-primary btn-sm" disabled={busy || !simText.trim()} onClick={() => void sendSimulation()}>Simulate Customer</button>
                        </div>
                      </div>
                    )}

                    <div>
                      <h3 className="card-title" style={{ marginBottom: 8 }}>Action &amp; Takeover Timeline</h3>
                      <div className="timeline">
                        {detail.timeline.map((t, i) => (
                          <div key={i} className={`timeline-item ${t.event_type.includes('failed') ? 'failed' : t.event_type.includes('takeover') || t.event_type.includes('human_') ? 'takeover' : ['reattempt_scheduled', 'address_updated', 'payment_mode_updated'].includes(t.event_type) ? 'success' : ''}`}>
                            <div>
                              <strong style={{ textTransform: 'capitalize' }}>{statusLabel(t.event_type)}</strong>
                              {t.event_type.includes('failed') && <div className="text-sm">{t.details?.action || t.details?.error_type || 'Requires attention'}</div>}
                            </div>
                            <span className="text-muted">{fmtDate(t.created_at)}</span>
                          </div>
                        ))}
                      </div>
                    </div>
                  </>
                )}
              </div>
            </div>
          )}

          {/* ANALYTICS & FINANCIAL ANALYTICS */}
          {(section === 'analytics' || section === 'financial') && (
            <div className="card">
              <div className="card-header">
                <div>
                  <h2 className="card-title">{section === 'financial' ? 'Financial Analytics' : 'Operational Analytics'}</h2>
                  <div className="card-subtitle">Real recorded outcomes; financial figures are estimates from configurable assumptions.</div>
                </div>
                <div className="toolbar" style={{ marginBottom: 0 }}>
                  <input className="input" type="date" aria-label="Start date" value={startDate} onChange={e => setStartDate(e.target.value)} />
                  <input className="input" type="date" aria-label="End date" value={endDate} onChange={e => setEndDate(e.target.value)} />
                  <select className="select" aria-label="Filter analytics by brand" value={brandFilter} onChange={e => setBrandFilter(e.target.value)}>
                    <option value="">All brands</option>
                    {brands.map(b => <option key={b.id} value={b.id}>{b.name}</option>)}
                  </select>
                </div>
              </div>
              {!analytics ? (
                <div className="empty-state">Loading analytics…</div>
              ) : (
                <>
                  {section === 'analytics' ? (
                    <>
                      <div className="kpi-grid">
                        <div className="kpi-card"><span className="kpi-label">Total NDR Shipments</span><strong className="kpi-value">{analytics.total_ndr_shipments}</strong></div>
                        <div className="kpi-card"><span className="kpi-label">Contacted</span><strong className="kpi-value">{analytics.contacted}</strong></div>
                        <div className="kpi-card accent-success"><span className="kpi-label">Rescued</span><strong className="kpi-value">{analytics.rescued_shipments}</strong></div>
                        <div className="kpi-card"><span className="kpi-label">RTO Confirmed</span><strong className="kpi-value">{analytics.rto_shipments}</strong></div>
                        <div className="kpi-card accent-warn"><span className="kpi-label">Pending</span><strong className="kpi-value">{analytics.pending_shipments}</strong></div>
                        <div className="kpi-card"><span className="kpi-label">Failed Writebacks</span><strong className="kpi-value">{analytics.failed_writebacks}</strong></div>
                        <div className="kpi-card accent-info"><span className="kpi-label">Rescue Rate</span><strong className="kpi-value">{analytics.rescue_rate}%</strong></div>
                        <div className="kpi-card"><span className="kpi-label">Median Resolution</span><strong className="kpi-value">{analytics.median_resolution_seconds == null ? '—' : `${Math.round(analytics.median_resolution_seconds / 60)} min`}</strong></div>
                      </div>
                      <h3 className="card-title" style={{ marginTop: 18 }}>Daily Resolutions</h3>
                      {!analytics.trends?.length ? (
                        <div className="empty-state">No resolved shipments in this date range.</div>
                      ) : (
                        <div className="bar-chart">
                          {analytics.trends.map((pt: any) => (
                            <div key={pt.date} className="bar-col">
                              <span className="bar-val">{pt.resolved}</span>
                              <div className="bar-fill" style={{ height: `${Math.min(120, Math.max(8, pt.resolved * 22))}px` }} title={`${pt.resolved} resolved on ${pt.date}`} />
                              <span>{pt.date.slice(5)}</span>
                            </div>
                          ))}
                        </div>
                      )}
                    </>
                  ) : (
                    <>
                      <div className="banner banner-info" style={{ marginBottom: 14 }}>
                        Financial figures below are estimates calculated from verified rescued shipments and configurable backend assumptions. Actual operating cost tracking is {analytics.financial.actual_operating_cost_available ? 'enabled' : 'not configured'}.
                      </div>
                      <div className="kpi-grid">
                        <div className="kpi-card"><span className="kpi-label">Est. RTO Cost</span><strong className="kpi-value">{money(analytics.financial.estimated_rto_cost)}</strong></div>
                        <div className="kpi-card accent-success"><span className="kpi-label">Avoided RTO Cost</span><strong className="kpi-value">{money(analytics.financial.estimated_rto_cost_avoided)}</strong></div>
                        <div className="kpi-card"><span className="kpi-label">Est. Operation Cost</span><strong className="kpi-value">{money(analytics.financial.estimated_operation_cost)}</strong></div>
                        <div className="kpi-card accent-success"><span className="kpi-label">Est. Net Savings</span><strong className="kpi-value">{money(analytics.financial.estimated_operational_savings)}</strong></div>
                        <div className="kpi-card"><span className="kpi-label">Cost per Rescued</span><strong className="kpi-value">{analytics.financial.estimated_cost_per_rescued == null ? 'Not set' : money(analytics.financial.estimated_cost_per_rescued)}</strong></div>
                        <div className="kpi-card"><span className="kpi-label">ROI</span><strong className="kpi-value">{analytics.financial.estimated_roi_percent == null ? 'Unavailable' : `${analytics.financial.estimated_roi_percent}%`}</strong></div>
                      </div>
                      <div className="kv-grid" style={{ marginTop: 16 }}>
                        <div className="kv-card"><span className="kv-key">Cost per RTO</span><span className="kv-val">{money(analytics.financial.assumptions.cost_per_rto)}</span></div>
                        <div className="kv-card"><span className="kv-key">Message cost</span><span className="kv-val">{money(analytics.financial.assumptions.message_cost)}</span></div>
                        <div className="kv-card"><span className="kv-key">LLM cost / conversation</span><span className="kv-val">{money(analytics.financial.assumptions.llm_cost_per_conversation)}</span></div>
                        <div className="kv-card"><span className="kv-key">Ops cost / conversation</span><span className="kv-val">{money(analytics.financial.assumptions.operational_cost_per_conversation)}</span></div>
                      </div>
                    </>
                  )}
                </>
              )}
            </div>
          )}

          {/* EVALUATION */}
          {section === 'evaluation' && (
            <div className="card">
              <div className="card-header">
                <div>
                  <h2 className="card-title">Agent Evaluation</h2>
                  <div className="card-subtitle">Offline classifier metrics across intents, languages and safety cases</div>
                </div>
              </div>
              {!evaluation ? <div className="empty-state">Loading evaluation results…</div> : (
                <>
                  <div className="banner banner-warning" style={{ marginBottom: 14 }}>{evaluation.source} ({evaluation.count} examples)</div>
                  <div className="kpi-grid">
                    <div className="kpi-card accent-info"><span className="kpi-label">Intent Accuracy</span><strong className="kpi-value">{(evaluation.accuracy * 100).toFixed(1)}%</strong></div>
                    <div className="kpi-card"><span className="kpi-label">Macro Precision</span><strong className="kpi-value">{(evaluation.macro_precision * 100).toFixed(1)}%</strong></div>
                    <div className="kpi-card"><span className="kpi-label">Macro Recall</span><strong className="kpi-value">{(evaluation.macro_recall * 100).toFixed(1)}%</strong></div>
                    <div className="kpi-card"><span className="kpi-label">Macro F1</span><strong className="kpi-value">{(evaluation.macro_f1 * 100).toFixed(1)}%</strong></div>
                    <div className="kpi-card accent-success"><span className="kpi-label">Language Detection</span><strong className="kpi-value">{evaluation.language_detection ? `${(evaluation.language_detection.accuracy * 100).toFixed(1)}%` : '—'}</strong></div>
                    <div className="kpi-card"><span className="kpi-label">Safety Cases</span><strong className="kpi-value">{evaluation.safety.evaluated} ({evaluation.safety.violations} viol.)</strong></div>
                    <div className="kpi-card"><span className="kpi-label">Resolution Rate</span><strong className="kpi-value" style={{ fontSize: 18 }}>Not measured</strong></div>
                  </div>
                  <div className="grid-2" style={{ marginTop: 18 }}>
                    <div>
                      <h3 className="card-title" style={{ marginBottom: 8 }}>Per-Intent Metrics</h3>
                      <div className="table-wrap">
                        <table>
                          <thead><tr><th>Intent</th><th>Support</th><th>Precision</th><th>Recall</th><th>F1</th></tr></thead>
                          <tbody>{Object.entries(evaluation.per_intent).map(([k, v]: any) => (
                            <tr key={k}><td>{k}</td><td>{v.support}</td><td>{(v.precision * 100).toFixed(1)}%</td><td>{(v.recall * 100).toFixed(1)}%</td><td>{(v.f1 * 100).toFixed(1)}%</td></tr>
                          ))}</tbody>
                        </table>
                      </div>
                    </div>
                    <div>
                      <h3 className="card-title" style={{ marginBottom: 8 }}>Per-Language Performance</h3>
                      <div className="table-wrap">
                        <table>
                          <thead><tr><th>Language</th><th>Support</th><th>Accuracy</th><th>Macro F1</th></tr></thead>
                          <tbody>{Object.entries(evaluation.language_performance || {}).map(([lang, v]: any) => (
                            <tr key={lang}><td>{lang.toUpperCase()}</td><td>{v.count}</td><td>{(v.accuracy * 100).toFixed(1)}%</td><td>{(v.macro_f1 * 100).toFixed(1)}%</td></tr>
                          ))}</tbody>
                        </table>
                      </div>
                    </div>
                  </div>
                  <details style={{ marginTop: 16 }}><summary style={{ cursor: 'pointer', fontWeight: 600 }}>Confusion Matrix (JSON)</summary><pre>{JSON.stringify(evaluation.confusion_matrix, null, 2)}</pre></details>
                  {evaluation.conversational_suite_102 && (
                    <div style={{ marginTop: 20 }}>
                      <h3 className="card-title" style={{ marginBottom: 8 }}>102-Case Synthetic Conversational Suite</h3>
                      <div className="banner banner-info" style={{ marginBottom: 12 }}>{evaluation.conversational_suite_102.source}</div>
                      <div className="ov-perf-grid">
                        <div className="ov-metric-box"><span>Intent Accuracy</span><strong>{(evaluation.conversational_suite_102.intent_accuracy * 100).toFixed(1)}%</strong></div>
                        <div className="ov-metric-box"><span>Language Accuracy</span><strong>{(evaluation.conversational_suite_102.language_detection_accuracy * 100).toFixed(1)}%</strong></div>
                        <div className="ov-metric-box"><span>Slot Extraction</span><strong>{(evaluation.conversational_suite_102.slot_extraction_accuracy * 100).toFixed(1)}%</strong></div>
                        <div className="ov-metric-box"><span>Date Extraction</span><strong>{(evaluation.conversational_suite_102.date_extraction_accuracy * 100).toFixed(1)}%</strong></div>
                        <div className="ov-metric-box"><span>Unsafe Action Rate</span><strong>{(evaluation.conversational_suite_102.unsafe_action_rate * 100).toFixed(1)}%</strong></div>
                      </div>
                    </div>
                  )}
                </>
              )}
            </div>
          )}

          {/* BRAND CONFIGURATION */}
          {section === 'brands' && (
            <div className="card">
              <div className="card-header">
                <div>
                  <h2 className="card-title">Brand Configuration</h2>
                  <div className="card-subtitle">Isolated per-brand language, tone, reattempt and reminder policies</div>
                </div>
                <button className="btn btn-secondary btn-sm" onClick={() => {
                  setBrandDraft({
                    id: 'brand_new', name: 'New brand', enabled: true,
                    supported_languages: ['en'], default_language: 'en',
                    reattempt_window_days: 3, reminder_after_hours: 24, max_reminders: 1,
                    tone: 'helpful and concise', templates: {}, escalation: { on_write_failure: true, on_abuse: true },
                  });
                  setTemplateText('{}');
                }}>+ New Brand</button>
              </div>
              <div className="form-grid">
                <label className="form-field"><span className="form-label">Select Existing Brand</span>
                  <select className="select" value={brands.some(b => b.id === brandDraft.id) ? brandDraft.id : ''} onChange={e => {
                    const b = brands.find(x => x.id === e.target.value);
                    if (b) { setBrandDraft({ id: b.id, name: b.name, enabled: b.enabled, ...b.config }); setTemplateText(JSON.stringify(b.config.templates || {}, null, 2)); }
                  }}>
                    <option value="">New configuration</option>
                    {brands.map(b => <option key={b.id} value={b.id}>{b.name} ({b.id})</option>)}
                  </select>
                </label>
                <label className="form-field"><span className="form-label">Brand ID</span><input className="input" value={brandDraft.id || ''} onChange={e => setBrandDraft({ ...brandDraft, id: e.target.value })} /></label>
                <label className="form-field"><span className="form-label">Brand Name</span><input className="input" value={brandDraft.name || ''} onChange={e => setBrandDraft({ ...brandDraft, name: e.target.value })} /></label>
                <label className="form-field"><span className="form-label">Supported Languages (comma separated)</span><input className="input" value={Array.isArray(brandDraft.supported_languages) ? brandDraft.supported_languages.join(',') : brandDraft.supported_languages || ''} onChange={e => setBrandDraft({ ...brandDraft, supported_languages: e.target.value })} /></label>
                <label className="form-field"><span className="form-label">Default Language</span>
                  <select className="select" value={brandDraft.default_language || 'en'} onChange={e => setBrandDraft({ ...brandDraft, default_language: e.target.value })}>
                    {['en', 'hi', 'hinglish', 'ta'].map(l => <option key={l} value={l}>{l}</option>)}
                  </select>
                </label>
                <label className="form-field"><span className="form-label">Reattempt Window (0–3 days)</span><input className="input" type="number" min={0} max={3} value={brandDraft.reattempt_window_days ?? 3} onChange={e => setBrandDraft({ ...brandDraft, reattempt_window_days: Number(e.target.value) })} /></label>
                <label className="form-field"><span className="form-label">Reminder Delay (hours)</span><input className="input" type="number" min={1} max={168} value={brandDraft.reminder_after_hours ?? 24} onChange={e => setBrandDraft({ ...brandDraft, reminder_after_hours: Number(e.target.value) })} /></label>
                <label className="form-field"><span className="form-label">Conversation Tone</span><input className="input" value={brandDraft.tone || ''} onChange={e => setBrandDraft({ ...brandDraft, tone: e.target.value })} /></label>
                <label className="form-field full"><span className="form-label">Message Templates JSON</span><textarea className="textarea" rows={6} value={templateText} onChange={e => setTemplateText(e.target.value)} /></label>
                <label className="checkbox-row form-field full"><input type="checkbox" checked={brandDraft.enabled !== false} onChange={e => setBrandDraft({ ...brandDraft, enabled: e.target.checked })} /> Brand enabled for automated rescue</label>
                <div className="form-field full"><button className="btn btn-primary" style={{ alignSelf: 'flex-start' }} disabled={busy} onClick={() => void saveBrand()}>Save Brand Configuration</button></div>
              </div>
            </div>
          )}

          {/* VOICE OPERATIONS */}
          {section === 'voice' && (
            <div className="card">
              <div className="card-header">
                <div>
                  <h2 className="card-title">Voice Operations</h2>
                  <div className="card-subtitle">Provider-neutral voice session management (mock adapter active)</div>
                </div>
                <button className="btn btn-primary btn-sm" disabled={busy || !selected} onClick={() => void startVoice()}>
                  {selected ? 'Start Mock Session (Selected)' : 'Select a Conversation First'}
                </button>
              </div>
              <div className="banner banner-info" style={{ marginBottom: 14 }}>
                Mock voice provider is active. No real phone calls or audio streams are produced. Low-confidence transcripts (&lt;0.70) automatically trigger human takeover.
              </div>
              {voiceId && (
                <div className="composer-box sim-box" style={{ marginBottom: 16 }}>
                  <strong className="text-sm">Active Mock Session: <span className="mono">{voiceId}</span></strong>
                  <div className="composer-row">
                    <input className="input" value={voiceText} onChange={e => setVoiceText(e.target.value)} placeholder="Simulated customer speech transcript…" />
                    <select className="select" aria-label="Confidence" value={voiceConf} onChange={e => setVoiceConf(Number(e.target.value))}>
                      <option value={0.95}>High conf (0.95)</option>
                      <option value={0.5}>Low conf (0.50 → handoff)</option>
                    </select>
                    <button className="btn btn-primary btn-sm" disabled={busy || !voiceText.trim()} onClick={() => void submitVoiceTranscript()}>Process</button>
                    <button className="btn btn-secondary btn-sm" disabled={busy} onClick={() => void completeVoice(voiceId)}>Complete</button>
                  </div>
                </div>
              )}
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Session ID</th><th>Conversation</th><th>Provider</th><th>Status</th><th>Outcome</th><th>Created</th><th>Action</th></tr></thead>
                  <tbody>
                    {voiceSessions.length === 0 ? (
                      <tr><td colSpan={7}><div className="empty-state">No voice sessions recorded yet.</div></td></tr>
                    ) : voiceSessions.map(s => (
                      <tr key={s.id}>
                        <td className="mono">{s.id.slice(0, 8)}</td>
                        <td className="mono">{s.conversation_id.slice(0, 8)}</td>
                        <td><span className={s.provider === 'mock' ? 'badge badge-info' : 'badge badge-success'}>{s.provider === 'mock' ? 'Mock (simulated)' : s.provider}</span></td>
                        <td><span className={badgeClass(s.status)}>{statusLabel(s.status)}</span></td>
                        <td>{s.outcome || '—'}</td>
                        <td className="text-muted text-sm">{fmtDate(s.created_at)}</td>
                        <td style={{ display: 'flex', gap: 6 }}>
                          <button className="btn btn-secondary btn-sm" onClick={() => setTranscriptSession(s)}>Transcript</button>
                          {['simulated_connected', 'in_progress'].includes(s.status) && (
                            <button className="btn btn-secondary btn-sm" disabled={busy} onClick={() => void completeVoice(s.id)}>Complete</button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* SYSTEM HEALTH */}
          {section === 'health' && (
            <div className="card">
              <div className="card-header">
                <div>
                  <h2 className="card-title">System Health</h2>
                  <div className="card-subtitle">Live service status, rate-limit counters and writeback reliability (no secrets exposed)</div>
                </div>
                <button className="btn btn-primary btn-sm" disabled={busy} onClick={() => void checkTmsHealth()}>Check TMS Connectivity</button>
              </div>
              {!health ? <div className="empty-state">Loading health status…</div> : (
                <div className="kv-grid">
                  {Object.entries(health).map(([k, v]: any) => (
                    <div key={k} className="kv-card">
                      <span className="kv-key">{statusLabel(k)}</span>
                      <span className="kv-val mono">{typeof v === 'object' ? JSON.stringify(v) : String(v)}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* SETTINGS */}
          {section === 'settings' && (
            <>
              <div className="card">
                <div className="card-header">
                  <div>
                    <h2 className="card-title">Dashboard Authentication</h2>
                    <div className="card-subtitle">Stored in sessionStorage for this browser tab only. Never hardcoded or logged.</div>
                  </div>
                  <span className={token ? 'badge badge-success' : 'badge badge-warning'}>
                    {token ? 'Token saved' : 'No token set'}
                  </span>
                </div>
                <form
                  className="composer-row"
                  onSubmit={e => { e.preventDefault(); saveToken(tokenDraft); }}
                >
                  <input
                    className="input"
                    type="password"
                    aria-label="API access token"
                    placeholder="Enter backend API_ACCESS_TOKEN"
                    value={tokenDraft}
                    onChange={e => setTokenDraft(e.target.value)}
                  />
                  <button className="btn btn-primary btn-sm" type="submit">Save Token</button>
                  {token && (
                    <button className="btn btn-secondary btn-sm" type="button" onClick={() => saveToken('')}>Clear Token</button>
                  )}
                </form>
              </div>
              <div className="card">
                <div className="card-header">
                  <div>
                    <h2 className="card-title">Runtime Settings</h2>
                    <div className="card-subtitle">Non-secret backend configuration and reminder controls</div>
                  </div>
                  <button className="btn btn-primary btn-sm" disabled={busy} onClick={() => void runReminders()}>Run Due Reminders Now</button>
                </div>
                {!settings ? <div className="empty-state">Loading settings…</div> : (
                  <div className="kv-grid">
                    {Object.entries(settings).map(([k, v]: any) => (
                      <div key={k} className="kv-card">
                        <span className="kv-key">{statusLabel(k)}</span>
                        <span className="kv-val mono">{typeof v === 'object' ? JSON.stringify(v) : String(v)}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </>
          )}
        </main>

        <footer className="app-footer">Dellivery NDR Rescue Operations Console · Live backend data · Financial figures are estimates unless marked actual.</footer>
      </div>

      {transcriptSession && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="transcript-title">
          <div className="modal" style={{ maxWidth: 560 }}>
            <h3 id="transcript-title">Voice Transcript · <span className="mono">{transcriptSession.id.slice(0, 8)}</span></h3>
            <p>{transcriptSession.provider === 'mock' ? 'Simulated transcript (no real phone call or audio).' : `Provider: ${transcriptSession.provider}`}</p>
            <div className="chat-thread" style={{ maxHeight: 320 }}>
              {(() => {
                let turns: any[] = [];
                try { turns = JSON.parse(transcriptSession.transcript_json || '[]'); } catch {}
                if (!turns.length) return <div className="empty-state">No transcript turns recorded for this session.</div>;
                return turns.map((t, idx) => (
                  <div key={idx} className={`msg-bubble ${t.speaker}`}>
                    <div className="msg-sender">{t.speaker}{t.confidence != null ? ` · conf ${Number(t.confidence).toFixed(2)}` : ''}</div>
                    <div>{t.text}</div>
                    {t.created_at && <div className="msg-time">{fmtDate(t.created_at)}</div>}
                  </div>
                ));
              })()}
            </div>
            <div className="modal-actions">
              <button className="btn btn-primary btn-sm" onClick={() => setTranscriptSession(null)}>Close</button>
            </div>
          </div>
        </div>
      )}

      {confirmModal && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="modal-title">
          <div className="modal">
            <h3 id="modal-title">{confirmModal.title}</h3>
            <p>{confirmModal.body}</p>
            <div className="modal-actions">
              <button className="btn btn-secondary btn-sm" onClick={() => setConfirmModal(null)}>Cancel</button>
              <button
                className={`btn btn-sm ${confirmModal.danger ? 'btn-danger' : 'btn-primary'}`}
                onClick={async () => { const fn = confirmModal.onConfirm; setConfirmModal(null); await fn(); }}
              >
                {confirmModal.confirmLabel}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
