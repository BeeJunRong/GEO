// 后端 API 客户端（FastAPI /api）。POST 用 query 参数（与后端路由一致）。
const BASE = '/api';

export interface AuthUser { username: string; role: string }
let token: string | null = localStorage.getItem('geo_token');
let user: AuthUser | null = (() => {
  try { return JSON.parse(localStorage.getItem('geo_user') || 'null'); } catch { return null; }
})();
export const getToken = () => token;
export const getUser = () => user;
function setAuth(t: string | null, u: AuthUser | null) {
  token = t; user = u;
  if (t) { localStorage.setItem('geo_token', t); localStorage.setItem('geo_user', JSON.stringify(u)); }
  else { localStorage.removeItem('geo_token'); localStorage.removeItem('geo_user'); }
}
export const authHeaders = (extra: Record<string, string> = {}): Record<string, string> =>
  token ? { Authorization: `Bearer ${token}`, ...extra } : extra;

async function req<T = any>(path: string, opts: RequestInit = {}): Promise<T> {
  const r = await fetch(BASE + path, { ...opts, headers: authHeaders(opts.headers as Record<string, string>) });
  if (r.status === 401) {
    if (token) { setAuth(null, null); window.dispatchEvent(new Event('geo-logout')); }
    const body = await r.json().catch(() => null);
    throw new Error(body?.detail || '401 未登录或会话过期');
  }
  if (!r.ok) {
    const body = await r.json().catch(() => null);
    throw new Error(body?.detail || `${r.status} ${path}`);
  }
  return (await r.json()) as T;
}

async function saveFile(path: string, name: string) {
  const r = await fetch(BASE + path, { headers: authHeaders() });
  if (!r.ok) {
    const body = await r.json().catch(() => null);
    throw new Error(body?.detail || `${r.status} 下载失败`);
  }
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement('a');
  a.href = url; a.download = name; a.click();
  URL.revokeObjectURL(url);
}
const jsonBody = (method: string, b: unknown): RequestInit =>
  ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) });

let curProduct = '';  // 登录后取产品列表的第一个
export const setProduct = (id: string) => { curProduct = id; };
export const getProduct = () => curProduct;
function withP(path: string): string {
  const sep = path.includes('?') ? '&' : '?';
  return `${path}${sep}product_id=${encodeURIComponent(curProduct)}`;
}

export interface Question {
  question_id: string; text: string; intent_layer: string;
  contains_brand_word: boolean; is_time_sensitive: boolean; frozen: boolean; is_control?: boolean;
}
export type ReviewStatus = 'draft' | 'approved' | 'withdrawn';
export interface ReportRun {
  run_id: string; platform: string; platform_label: string; collect_round?: number; created_at: string;
  summary?: { k: number; n: number };
  // 以下只有内部账号能拿到；旧报表没有 audience 和 review，按内部版处理
  question_set_version?: string; audience?: 'internal' | 'client'; review?: { status: ReviewStatus; note?: string };
}
export interface Rate { k: number; n: number; ci: [number, number] | null }
export interface Comparison {
  comparison_id?: string; platform_label: string; base_round: number; cur_round: number; created_at: string;
  base: Rate; cur: Rate; control?: null | { base: Rate; cur: Rate }; conclusion?: { status: string; text: string };
  delta_total?: number | null; review?: { status: ReviewStatus };
}
// 取整后变成 0% 或 100% 而实际不是的，留一位小数。算法和后端 utils/stats.py 的 percent 一样，两边要一起改
export const percent = ({ k, n }: { k: number; n: number }) => {
  const whole = Math.floor((200 * k + n) / (2 * n));
  if ((whole === 0 || whole === 100) && k > 0 && k < n) return `${(Math.floor((2000 * k + n) / (2 * n)) / 10).toFixed(1)}%`;
  return `${whole}%`;
};
// 库里存的是 UTC，接口返回时不带时区标记
export const localTime = (s: string) => {
  const t = s.replace(' ', 'T');
  return new Date(/Z|[+-]\d\d:\d\d$/.test(t) ? t : `${t}Z`).toLocaleString('zh-CN', { dateStyle: 'short', timeStyle: 'short' });
};
export interface TrashItem { kind: string; id: string; title: string; deleted_at: string; deleted_by: string | null }
export interface RunSummary { [k: string]: unknown }
export interface RunCurrent {
  current: null | {
    eval_run_id: string; eval_number?: number; status: string; stage?: string;
    chain?: string[]; version: string; platform: string; scope?: string; collect_round: number; repeats?: number;
    started_at: string | null; ended_at: string | null; error: string | null; collect_failures: number;
  };
  collect?: { done: number; total: number };
  score?: { done: number; total: number };
  diagnose?: null | { diagnose_run_id: string; status: string; gaps?: number; facts?: number };
  report?: { new_count: number; last_created_at: string | null };
}

export const api = {
  health: () => req<{ mongo: boolean }>('/health'),
  login: async (username: string, password: string): Promise<AuthUser> => {
    const r = await req<{ token: string; username: string; role: string }>(
      '/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username, password }) });
    setAuth(r.token, { username: r.username, role: r.role });
    return { username: r.username, role: r.role };
  },
  logout: () => req('/auth/logout', { method: 'POST' }).finally(() => setAuth(null, null)),
  me: () => req<AuthUser & { products?: string[] }>('/auth/me'),
  questions: (version = 'formal') => req<Question[]>(withP(`/questions?version=${encodeURIComponent(version)}`)),
  reports: () => req<ReportRun[]>(withP('/reports')),
  triggerRun: (version = 'formal', platform = 'doubao', scope = 'standard', repeats = 5) =>
    req<RunSummary>(withP(`/runs?version=${encodeURIComponent(version)}&platform=${encodeURIComponent(platform)}&scope=${encodeURIComponent(scope)}&repeats=${repeats}`), { method: 'POST' }),
  runCurrent: () => req<RunCurrent>(withP('/runs/current')),
  // SSE 无法带 Authorization 头，用 ?token=（后端仅对无头的请求读 query）
  runStreamUrl: () => `${BASE}${withP(`/runs/stream?token=${encodeURIComponent(token || '')}`)}`,
  runHistory: () => req<any[]>(withP('/runs')),
  // 报表在线查看：iframe 不能带 Authorization 头，走 ?token=
  reportViewUrl: (runId: string) =>
    `${BASE}/reports/${encodeURIComponent(runId)}/view?token=${encodeURIComponent(token || '')}`,
  downloadReport: (runId: string) => saveFile(`/reports/${encodeURIComponent(runId)}/download`, `${runId}.html`),
  makeClientReport: (version: string, platform: string, round?: number) =>
    req<{ run_id: string }>(withP(`/reports/client?version=${encodeURIComponent(version)}&platform=${encodeURIComponent(platform)}${round ? `&collect_round=${round}` : ''}`), { method: 'POST' }),
  reviewReport: (runId: string, status: ReviewStatus, note = '') =>
    req(`/reports/${encodeURIComponent(runId)}/review`, jsonBody('POST', { status, note })),
  exportRaw: (version: string, platform: string, round?: number) =>
    saveFile(withP(`/export/raw?version=${encodeURIComponent(version)}&platform=${encodeURIComponent(platform)}${round ? `&collect_round=${round}` : ''}`),
      `原始回答-${platform}${round ? `-第${round}轮` : ''}.jsonl`),
  // ---- 全功能（docs/14） ----
  facts: (entity?: string) => req(withP(`/facts${entity ? `?entity=${encodeURIComponent(entity)}` : ''}`)),
  addFact: (b: { entity: string; fact: string; fact_type: string; source_url: string }) =>
    req('/facts', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...b, product_id: curProduct }) }),
  genQuestions: (b: { brand?: string; competitor?: string; count?: number }) =>
    req('/questions/generate', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...b, product_id: curProduct }) }),
  batchAddQuestions: (version: string, items: string[]) =>
    req('/questions/batch', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ version, items, product_id: curProduct }) }),
  confirmQuestions: (ids?: string[], version?: string) =>
    req<{ confirmed: number }>('/questions/confirm', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids, version, product_id: curProduct }) }),
  collectStatus: (version = 'formal', round = 1) =>
    req(withP(`/collect/status?version=${encodeURIComponent(version)}&collect_round=${round}`)),
  assistSend: (text: string, keys: string[] = []) =>
    req<{ queued: number }>('/collect/assist', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text, keys }),
    }),
  gaps: (version = 'formal', platform = 'doubao', round?: number) =>
    req(withP(`/gaps?version=${encodeURIComponent(version)}&platform=${encodeURIComponent(platform)}${round != null ? `&round=${round}` : ''}`)),
  gapRounds: (version = 'formal', platform = 'doubao') =>
    req<any[]>(withP(`/gaps/rounds?version=${encodeURIComponent(version)}&platform=${encodeURIComponent(platform)}`)),
  gapDetail: (reportId: string) => req<any>(`/gaps/${encodeURIComponent(reportId)}/detail`),
  // 截图 <img> 不能带 Authorization 头，走 ?token=
  gapShotUrl: (reportId: string) =>
    `${BASE}/gaps/${encodeURIComponent(reportId)}/screenshot?token=${encodeURIComponent(token || '')}`,
  // 品牌名由后端按当前产品取，前端不传
  genContent: (gapId: string) =>
    req(withP(`/content/generate?gap_id=${encodeURIComponent(gapId)}`), { method: 'POST' }),
  drafts: () => req(withP('/content/drafts')),
  pending: () => req(withP('/content/pending')),
  publish: (b: { draft_id: string; channel: string; published_url: string; owner: string }) =>
    req('/publish', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) }),
  retest: (version = 'formal', platform = 'doubao', baseline = 'previous') =>
    req<Comparison>(withP(`/retest?version=${encodeURIComponent(version)}&platform=${encodeURIComponent(platform)}&baseline=${baseline}`), { method: 'POST' }),
  comparisons: () => req<Comparison[]>(withP('/comparisons')),
  reviewComparison: (id: string, status: ReviewStatus, note = '') =>
    req(`/comparisons/${encodeURIComponent(id)}/review`, jsonBody('POST', { status, note })),
  setControls: (ids: string[]) =>
    req<{ controls: number }>('/retest/controls', jsonBody('PUT', { product_id: curProduct, question_ids: ids })),
  deploy: (draftId: string) => req(`/deploy?draft_id=${encodeURIComponent(draftId)}`, { method: 'POST' }),
  importFact: (file: File, entity = '') => {
    const fd = new FormData();
    fd.append('file', file);
    return req(withP(`/facts/import${entity ? `?entity=${encodeURIComponent(entity)}` : ''}`), { method: 'POST', body: fd });
  },
  confirmFact: (factId: string) => req(`/facts/${encodeURIComponent(factId)}/confirm`, { method: 'POST' }),
  confirmFactsAll: () => req<{ ok: boolean; confirmed: number }>(withP('/facts/confirm_all'), { method: 'POST' }),
  documents: () => req(withP('/facts/documents')),
  chunks: (docId?: string) => req(withP(`/facts/chunks${docId ? `?doc_id=${encodeURIComponent(docId)}` : ''}`)),
  ask: (question: string, entity?: string) =>
    req('/facts/ask', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ question, entity, product_id: curProduct }) }),
  // ---- 删除支持（docs/17） ----
  delDocument: (docId: string) => req(`/facts/documents/${encodeURIComponent(docId)}`, { method: 'DELETE' }),
  delFact: (factId: string) => req(`/facts/${encodeURIComponent(factId)}`, { method: 'DELETE' }),
  delQuestion: (qid: string) => req(`/questions/${encodeURIComponent(qid)}`, { method: 'DELETE' }),
  delQuestions: (ids: string[]) =>
    req<{ ok: boolean; marked: number }>('/questions/batch_delete', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids, product_id: curProduct }) }),
  delReport: (runId: string) => req(`/reports/${encodeURIComponent(runId)}`, { method: 'DELETE' }),
  delDraft: (draftId: string) => req(withP(`/content/${encodeURIComponent(draftId)}`), { method: 'DELETE' }),
  delPending: (pid: string) => req(withP(`/content/pending/${encodeURIComponent(pid)}`), { method: 'DELETE' }),
  delPublish: (rid: string) => req(withP(`/publish/${encodeURIComponent(rid)}`), { method: 'DELETE' }),
  delComparison: (cid: string) => req(`/retest/${encodeURIComponent(cid)}`, { method: 'DELETE' }),
  // ---- 回收站（仅管理员） ----
  trash: () => req<TrashItem[]>(withP('/trash')),
  restore: (kind: string, id: string) =>
    req<{ ok: boolean; restored: Record<string, number> }>('/trash/restore', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ kind, id, product_id: curProduct }) }),
  publishList: () => req(withP('/publish')),
  products: () => req('/products'),
  delProduct: (id: string) => req(`/products/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  createProduct: (b: { name: string; category?: string; company_id?: string;
    match?: Record<string, string[]> }) =>
    req('/products', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) }),
  updateProduct: (id: string, b: Record<string, unknown>) =>
    req(`/products/${encodeURIComponent(id)}`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) }),
  settingsLlm: () => req('/settings/llm'),
  // ---- 抽检（ADR-002） ----
  inspection: () => req(withP('/inspection')),
  inspectionStats: () => req(withP('/inspection/stats')),
  // ---- 公司 / 账号 / API（「输入公司」面板） ----
  company: () => req<{ company_id: string; name: string } | null>('/settings/company'),
  setCompany: (name: string) =>
    req<{ company_id: string; name: string }>('/settings/company', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name }) }),
  users: () => req<any[]>('/settings/users'),
  userAdd: (b: { username: string; password: string; role: string }) =>
    req('/settings/users', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) }),
  userUpd: (id: string, b: { password?: string; role?: string; products?: string[] }) =>
    req(`/settings/users/${encodeURIComponent(id)}`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) }),
  userDel: (id: string) => req(`/settings/users/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  llmSave: (b: { base_url?: string; model?: string; api_key?: string }) =>
    req('/settings/llm', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) }),
  llmProbe: () => req<{ ok: boolean; msg: string }>('/settings/llm/probe', { method: 'POST' }),
  reviewSample: (snapshotId: string, agree: boolean, note = '', category?: string) =>
    req(`/inspection/${encodeURIComponent(snapshotId)}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ agree, note, category }),
    }),
  // ---- 流式问答（SSE） ----
  askStream: (question: string, onDelta: (t: string) => void, onSources: (s: any[]) => void) =>
    fetch(`${BASE}/facts/ask/stream`, {
      method: 'POST', headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ question, product_id: curProduct }),
    }).then(async (resp) => {
      const reader = resp.body!.getReader();
      const dec = new TextDecoder();
      let buf = '';
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let idx;
        while ((idx = buf.indexOf('\n\n')) >= 0) {
          const chunk = buf.slice(0, idx); buf = buf.slice(idx + 2);
          let ev = '', data = '';
          for (const line of chunk.split('\n')) {
            if (line.startsWith('event:')) ev = line.slice(6).trim();
            else if (line.startsWith('data:')) data += line.slice(5).trim();
          }
          if (ev === 'sources') { try { onSources(JSON.parse(data)); } catch { /* noop */ } }
          else if (ev === 'delta') { try { onDelta(JSON.parse(data)); } catch { /* noop */ } }
        }
      }
    }),
};