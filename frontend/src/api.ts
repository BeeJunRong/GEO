// 后端 API 客户端（FastAPI /api）。参数放在网址上还是请求体里以后端为准，写接口由 tests/test_frontend_api.py 逐个对。
import type { PageKey } from './App';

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

// 内容不合规定时 detail 是一个列表，一项说一个字段
const detailText = (detail: any): string | undefined => (Array.isArray(detail)
  ? `提交的内容不对。${detail.map((x) => `${x.loc.slice(-1)}${x.type === 'missing' ? ' 没有填' : `：${x.msg}`}`).join('；')}`
  : detail);

async function req<T = any>(path: string, opts: RequestInit = {}): Promise<T> {
  const requestToken = token;
  const r = await fetch(BASE + path, { ...opts, headers: authHeaders(opts.headers as Record<string, string>) });
  if (r.status === 401) {
    if (token && token === requestToken) { setAuth(null, null); window.dispatchEvent(new Event('geo-logout')); }
    const body = await r.json().catch(() => null);
    throw new Error(body?.detail || '401 未登录或会话过期');
  }
  if (!r.ok) {
    const body = await r.json().catch(() => null);
    throw new Error(detailText(body?.detail) || `${r.status} ${path}`);
  }
  return (await r.json()) as T;
}

async function fetchBlob(path: string, errorLabel = '资源加载失败'): Promise<Blob> {
  const r = await fetch(BASE + path, { headers: authHeaders() });
  if (r.status === 401) {
    if (token) { setAuth(null, null); window.dispatchEvent(new Event('geo-logout')); }
    throw new Error('401 未登录或会话过期');
  }
  if (!r.ok) {
    const body = await r.json().catch(() => null);
    throw new Error(detailText(body?.detail) || `${r.status} ${errorLabel}`);
  }
  return r.blob();
}

async function saveFile(path: string, name: string) {
  const url = URL.createObjectURL(await fetchBlob(path, '下载失败'));
  const a = document.createElement('a');
  a.href = url; a.download = name; a.click();
  URL.revokeObjectURL(url);
}

async function authorizedBlobUrl(path: string): Promise<string> {
  return URL.createObjectURL(await fetchBlob(path));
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
  question_id: string; text: string; intent_layer: string | null;  // 空的是待分类
  contains_brand_word: boolean; is_time_sensitive: boolean; frozen: boolean; is_fixed?: boolean; strategy?: string; is_control?: boolean; source?: string; group?: string;
  review_note?: string;  // 可能在引导 AI，要人看一眼
}
/** 意图层，和后端 questions/rules.py 的 LAYERS 一致。带品牌名的只能是 G，不带的不能是 G。 */
export const LAYERS: Record<string, string> = {
  A: '品类发现', B: '场景需求', C: '推荐排行', D: '对比', E: '口碑', F: '事实核验', G: '品牌守卫',
};
export interface GenQuestions {
  asked: number; added: number; missing: number; not_given: number; rejected: { text: string; reason: string }[];
  brand_ratio: number; warnings: string[]; matched_product?: { product_id: string; name: string };
}
export type ReviewStatus = 'draft' | 'approved' | 'withdrawn';
export interface ReportGroup { k: number; n: number; k_q?: number; n_q?: number }
export interface ReportLayer {
  n: number; valid_n: number; score: number | null; coverage: number; status: string; core_missing?: string[];
}
export interface ReportSummary {
  k: number; n: number; k_q?: number; n_q?: number;
  natural?: ReportGroup; branded?: ReportGroup;
  layers?: Record<string, ReportLayer>;
  composite?: number | null; composite_status?: string; composite_missing?: string[];
  common_sense_baseline?: { n: number; score: number | null };
}
export interface ReportRun {
  run_id: string; platform: string; platform_label: string; collect_round?: number; created_at: string;
  summary?: ReportSummary;
  scope?: string;  // 这一轮问的是哪些题：standard 全部，priority 重点题，quick 随机抽几题，manual 人工录入
  manual?: boolean;  // 这一轮是人工录入的。早期报表没有存
  // 以下只有内部账号能拿到；旧报表没有 audience 和 review，按内部版处理
  question_set_version?: string; audience?: 'internal' | 'client'; review?: { status: ReviewStatus; note?: string };
}
export type PeriodKind = 'day' | 'week' | 'month';
export interface PeriodReport {
  run_id: string; title: string; kind: PeriodKind; headline: string; days: string; created_at: string;
  created_by?: string; review?: { status: ReviewStatus; note?: string };  // 客户拿不到这两项
}
export interface PeriodStart { title: string; days: string; plan: string; platforms: number; posts: number; headline: string }
/** 能自动采集的平台。why 不是空的，就是现在还不能用的原因。 */
export interface AutoPlatform { id: string; label: string; why: string }
export type PlanKind = 'collect' | 'report' | 'write';
export interface Plan { schedule_id: string; kind: PlanKind; on: boolean; scope?: string; title: string; when: string; repeats: number | null; next_at: string | null; last: { at: string; ok: boolean; text: string } | null }
/** 行业模板：换上这个品牌的品类和名字以后的样子（docs/31 §6.3） */
export interface Template {
  key: string; name: string; note: string; asks: string[]; avoid: { text: string; have: boolean }[];
  questions: { text: string; layer: string; layer_name: string; have: boolean }[];
}
// ---- 官网（docs/31 §6.1、§6.2） ----
export type SiteState = 'bad' | 'warn' | 'ok' | 'info';
export interface SiteFile { name: string; label: string; count: number | null; text: string; how: string }
export interface SiteCheck {
  domain: string; at: string; by: string | null;
  items: { key: string; label: string; state: SiteState; text: string; fix: string; was: SiteState | null }[];
  wrong: { said: string; fact: string; where: string }[];
  pages: { url: string; status: number | null; error: string; title: string; chars: number }[];
}
export interface SiteVisits {
  at: string; lines: number; first: string | null; last: string | null; absent: string[];
  bots: { bot: string; owner: string; n: number; paths: { path: string; n: number }[] }[];
  articles: { title: string; url: string; n: number; links: { title: string; url: string; n: number | null }[] }[]; came_from: boolean;
}
export interface Helper { helper_id: string; name: string; expires_at: string; last_used: string | null }
export interface OpenKey { key_id: string; name: string; created_by: string; last_used: string | null }
export interface Machine { machine_id: string; name: string; online: boolean; last_seen: string | null; created_by: string }
export interface ShareLink { share_id: string; created_by: string; created_at: string; expires_at: string; views: number; last_view_at: string | null; state: 'open' | 'expired' | 'revoked' }
export interface AuditPage {
  groups: string[]; people: string[]; more: boolean;
  rows: { at: string; who: string; what: string; target: string | null; detail: Record<string, string> }[];
}
export interface NotifyView { group: string | null; fixed: boolean; always: string[]; kinds: { key: string; label: string; when: string; on: boolean }[] }
export interface Rate { k: number; n: number; ci: [number, number] | null; unmeasured?: number }

/** 有回答的平台，和后端 collector/platforms.py 一致。 */
export const PLATFORMS = [['doubao', '豆包（网页）'], ['deepseek_api', 'DeepSeek（官方 API）'], ['qwen_api', '通义千问（官方 API）'],
  ['doubao_api', '豆包（官方 API）'], ['kimi_api', 'Kimi（官方 API）'], ['hunyuan_api', '腾讯混元（官方 API）'], ['ernie_api', '文心一言（官方 API）'],
  ['deepseek_web', 'DeepSeek（网页）'], ['qwen_web', '通义千问（网页）'],
  ['wenxin_web', '文心一言（网页）'], ['yuanbao_web', '元宝（网页）'], ['kimi_web', 'Kimi（网页）']];
/** 能手动导入的：人只能在网页上问。 */
export const BY_HAND = ['doubao', 'deepseek_web', 'qwen_web', 'wenxin_web', 'yuanbao_web', 'kimi_web'];

export interface Comparison {
  comparison_id?: string; platform_label: string; base_round: number; cur_round: number; created_at: string;
  common_questions?: number | null; base: Rate; cur: Rate; control?: null | { base: Rate; cur: Rate }; conclusion?: { status: string; text: string };
  source_note?: string | null;  // 两轮的提问方式不同时的提示
  delta_total?: number | null; total_reason?: string | null; review?: { status: ReviewStatus };
}
// 取整后变成 0% 或 100% 而实际不是的，留一位小数。算法和后端 utils/stats.py 的 percent 一样，两边要一起改
export const percent = ({ k, n }: { k: number; n: number }) => {
  const whole = Math.floor((200 * k + n) / (2 * n));
  if ((whole === 0 || whole === 100) && k > 0 && k < n) return `${(Math.floor((2000 * k + n) / (2 * n)) / 10).toFixed(1)}%`;
  return `${whole}%`;
};
// 库里存的是 UTC，接口返回时不带时区标记
export const fmtTime = (s: string) => {
  const t = s.replace(' ', 'T');
  return new Date(/Z|[+-]\d\d:\d\d$/.test(t) ? t : `${t}Z`).toLocaleString('zh-CN', { dateStyle: 'short', timeStyle: 'short' });
};
// 缺口对应的问题。- 是整套问题一起的缺口；别的查不到原文，就是问题删了
export const questionText = (id: string, text?: string) => text || (id === '-' ? '（整套问题）' : '（问题已删除）');
/** 只有 http 和 https 的网址能做成链接。 */
export const isWeb = (u?: string | null) => /^https?:\/\//i.test(u || '');
// 没被引用的原因：stage 为 unknown 时表示「无法判断」
export interface Evidence { text: string; quote?: string; own_quote?: string; url?: string }
export interface Cause {
  stage: 'read' | 'answer' | 'usable' | 'external' | 'unknown';
  reason: string; label: string; advice: string; patchable: boolean; evidence: Evidence[]; checked_at?: string;
  review?: { ok: boolean; reason: string | null; label: string | null; by: string; at: string }; // 人工抽查
}
// ---- 专题（docs/29 §14） ----
export interface Picture { picture_id: string; note: string; kind: string; width: number; height: number; created_by: string; created_at: string }
export interface DraftImage { picture_id: string; after: number; note: string } // 放在第几段后面，从 1 数起
export type Placement = Pick<DraftImage, 'picture_id' | 'after'>;
export interface HubItem { record_id: string; url: string; title: string; summary: string }
export interface HubText { title: string; summary: string; body_paragraphs: string[]; record_ids: string[]; every: number }
export interface Hub {
  draft_id: string; rev: number; title: string; summary: string; body_paragraphs: string[]; items: HubItem[]; every: number; checked_at: string;
  block: string; published: { url: string; rev: number }[]; due: boolean; news: string[];
}
export interface HubBoard { hubs: Hub[]; articles: (HubItem & { published_at: string })[]; fewest: number; most: number }
export interface BatchResult { queued: string[]; skipped: { question_id: string; text: string; why: string }[] }
export interface GenResult { status: 'queued' | 'approved' | 'pending_fact' | 'advice'; draft_id?: string; reasons: string[]; message?: string }
export type ReviewKind = 'editor' | 'fact';
export interface Review { by: string; at: string; ok: boolean; note: string }
export interface Draft {
  draft_id: string; kind?: 'patch' | 'hub'; items?: HubItem[]; images?: DraftImage[]; status: string; title?: string; question_text?: string; last_reasons?: string[];
  reviews: Partial<Record<ReviewKind, Review>>; publishable: boolean; block: string; created_at: string;
  question_id?: string; format?: string; site?: string; stage?: string; round?: number; // 按稿型写的才有
}
// 写稿每一步的产物（docs/08 §3）
export interface Outline {
  can_answer: boolean; reader: string; answer: string; choose: string[]; points: { say: string; fact_ids: string[] }[]; missing: { need: string; why: string }[];
}
export interface PageRead { url: string; ok: boolean; why: string; title?: string; reused?: boolean; chunks?: number; candidate_facts?: number; notice?: string }
export interface DraftText { title: string; summary: string; body_paragraphs: string[] }
export interface Checked { rules: string[]; critic: { quote?: string; why: string }[]; advice: string[] }
export interface Picked { looked: number; picked: DraftImage[] }
export interface DraftStep { step: 'plan' | 'write' | 'check' | 'revise' | 'pictures'; round: number; out: Outline | DraftText | Checked | Picked }
export interface ContentFormats {
  formats: { id: string; label: string; where: string }[]; worker_alive: boolean;
  sites: { site_id: string; name: string; formats: string[]; publish: PublishKey; ad_label: string }[];
}
// 缺证据清单（docs/08 §9）
export interface EvidenceRow {
  key: string; need: string; why: string; source: string | null; state: 'todo' | 'wait' | 'ready'; count: number;
  questions: { question_id: string | null; text: string }[]; pending_ids: string[];
}
export interface FormRow { line: number; key: string; need: string; source: string; fact: string; state: 'new' | 'dup' | 'empty' | 'unknown' | 'bad'; why: string }
export interface EvidenceImport { rows: FormRow[]; counts: Partial<Record<FormRow['state'], number>>; added: number }
export type Pieces = [text: string, changed: boolean][];
export interface DraftDetail extends Draft {
  rev: number; summary?: string; body_paragraphs: string[]; page_url?: string; tips?: string[];
  changes?: { what: string }[]; facts: { fact_id: string; fact: string; source_url?: string }[];
  evidence: EvidenceTrace[];
  last_text: { title: string; summary: string; body_paragraphs: string[] } | null; // 没写成的稿，给人接着改
  steps?: DraftStep[]; step_facts: { fact_id: string; fact: string }[]; material?: { total: number; given: number; conflicts: number };
  rows: { where: string; changed: boolean; before: Pieces; after: Pieces }[];
}
// 去哪发：每家 AI 引用或搜到的网站和网页（docs/05 §13）
export type PublishKey = 'yes' | 'limited' | 'no' | 'unknown';
export interface SiteForm {
  name: string; domains: string[]; publish: PublishKey; how: string; formats: string[]; ad_label: string;
  rule_url: string; rule_checked_on: string | null; owner: string;
}
/** rev 是第几版。改的时候带上看到的那一版，免得冲掉别人刚填的。 */
export interface SiteProfile extends SiteForm { site_id: string; rev: number; updated_by: string | null; updated_at: string | null }
/** known 是有来源信息的回答数；times 是有几条回答引用（或搜到）过，不是链接数。 */
export interface WhereCell {
  asked: number; known: number; mentioned: number; gap: boolean;
  sites: { site: string; times: number; pages: { url: string; times: number; owner?: Owner | null }[] }[];
}
/** sources：cited 是回答引用的网页，searched 只是搜到的网页，两种数不能放在一起比。 */
export interface WherePlatform {
  sources: 'cited' | 'searched';
  platform: string; label: string; state: 'ok' | 'partial' | 'none'; round: number | null; asked: number; known: number;
  diagnosed_round: number | null;
  whose?: { own: number; article: number; rival: number };  // 几条回答引用了我们官网、我们发的文章、竞品官网
}
/** site 是登记过的网站编号，没登记过的是域名。 */
export interface WhereSite { site: string; name: string; times: Record<string, number>; profile: SiteProfile | null; owner?: Owner | null }
export interface WhereData {
  platforms: WherePlatform[]; sites: WhereSite[];
  questions: { question_id: string; text: string; platforms: Record<string, WhereCell> }[];
}
// ---- 看结果：回答、可见度、竞品（docs/31 §2） ----
export type AnswerShow = 'all' | 'hit' | 'miss' | 'bad' | 'wrong';
export interface Owner { kind: 'own' | 'article' | 'rival'; name: string }
/** sources 是有几个来源，null 是没拿到来源信息。 */
export interface AnswerRow {
  search_state: 'searched' | 'not_searched' | 'unknown';
  citation_state: 'cited' | 'none' | 'unsupported' | 'missing';
  snapshot_id: string; question_id: string; question: string; branded: boolean; repeat_idx: number; collected_at: string | null;
  hit: boolean; rank: number | null; category: string | null; wrong: number; scored: boolean; rivals: string[]; sources: number | null; snippet: string;
}
export interface AnswerPage {
  platforms: { platform: string; label: string; rounds: number[] }[]; platform: string | null; round: number | null;
  counts: Record<AnswerShow, number>; questions: { question_id: string; text: string }[]; items: AnswerRow[]; pages: number; page: number;
}
export interface AnswerDetail extends AnswerRow {
  text: string; marks: { kind: 'own' | 'rival' | 'wrong'; start: number; end: number; name: string }[];
  platform: string; platform_label: string; round: number; model: string | null; manual: boolean;
  claims: { category: string; claim: string; span: string | null; basis: string | null; verdict: string }[];
  urls: { url: string; site: string | null; owner: Owner | null }[];
  score: null | { total: number | null; rule_version: string; parts: { key: string; label: string; weight: number | null; score: number | null; why: string }[] };
}
export interface RoundMetrics {
  scope: string; by_strategy: Record<string, Rate>;
  repeats: number | null; few: boolean;  // few：回答不到 10 条，只能参考
  completion: { planned: number; answers: number; failed: number } | null;
  collect_round: number; answers: number; manual: boolean; started_at: string | null; ended_at: string | null;
  mention: Rate; first: Rate; recommend: Rate; tone: { good: number; neutral: number; bad: number };
  score: number | null; unmeasured: number; layers: Record<string, Rate>;
}
export interface VisibilityPlatform { platform: string; label: string; state: 'ok' | 'partial' | 'none'; rounds: RoundMetrics[]; common_questions?: number }
// ---- 两轮对比、专项诊断 ----
export interface SiteMove { site: string; base: string[]; cur: string[] }
export interface SourceChange {
  kind: 'cited' | 'searched'; added: SiteMove[]; gone: SiteMove[]; kept: SiteMove[]; unsure: SiteMove[];
  base: { asked: number; known: number }; cur: { asked: number; known: number };
}
export interface RoundPair {
  platform: string; label: string; base_round: number; cur_round: number; common_questions: number; rewritten: number; source_note: string | null;
  conclusion: { status: string; text: string }; base: Rate; cur: Rate; control: null | { questions: number; base: Rate; cur: Rate }; sources: SourceChange;
}
export interface SpecialCase {
  special_id: string; platform: string; platform_label: string; base_round: number; cur_round: number; common_questions: number; created_at: string;
  status: 'pending' | 'running' | 'done' | 'rejected' | 'failed'; status_label: string; stuck?: boolean; base: Rate; cur: Rate; control: { questions: number; base: Rate; cur: Rate };
  questions: { question_id: string; text: string; base: [number, number]; cur: [number, number]; base_ids: string[]; cur_ids: string[] }[];
  review: null | { by: string; at: string; ok: boolean; note: string };
  result: null | { text?: string; error?: string; gaps?: { report_id: string; question_id: string; gap_type: string; evidence: string }[]; sources?: SourceChange };
}
export interface FourWeeks {
  priority_week: number; full_week: number; four_weeks: number; warnings: string[];
  platforms: { platform: string; label: string; priority_week: number; full_week: number; four_weeks: number }[];
}
export interface HistoryTask {
  task_id: string; text: string; strategy: string | null; status: string; reason: string; repeat_idx: number;
  finished_at: string | null; elapsed_s: number | null; cost: number | null; snapshot_id: string | null;
}
/** 一篇稿、一个任务是由哪些回答引出来的 */
export interface EvidenceTrace {
  key: string; why: string; rounds: number[]; platform_label: string; total: number;
  answers: { snapshot_id: string; question: string; round: number; repeat: number; collected_at: string | null; text: string; urls: string[]; citation_state: AnswerRow['citation_state'] }[];
}
export interface Rival { name: string; aliases: string[]; domains: string[] }
/** hits 和 first 里，空的名字是我们自己。 */
export interface RivalsData {
  brand: string; domains: string[]; rivals: Rival[]; suggestions: { name: string; times: number }[];
  platforms: { platform: string; label: string; round: number; asked: number; hits: Record<string, number>; first: Record<string, number> }[];
  questions: { question_id: string; text: string; asked: number; hits: Record<string, number> }[];
}
// ---- 今天做什么（docs/31 §3） ----
export interface MonthlyCap { limit: number; global_limit: number; remaining: number }
export type WorkKind = 'fact' | 'write' | 'page' | 'publish' | 'collect' | 'other';
export interface Work {
  task_id: string; title: string; kind: WorkKind; question_id: string | null; question_text: string; assignee: string | null; due: string | null;
  note: string | null; status: 'todo' | 'doing' | 'done' | 'dropped'; created_by: string; reused?: boolean;
  evidence?: { key: string; why: string; rounds: number[]; platform: string; snapshot_ids: string[] }[];
}
export interface WorkBoard {
  tasks: Work[]; people: { username: string; role: string }[]; kinds: Record<WorkKind, string>; status: Record<Work['status'], string>;
  scheduled: { task_id: string; title: string; account: string | null; day: string }[];
}
export interface TopicCell { draft_id: string; state: 'writing' | 'lack' | 'failed' | 'review' | 'ready' | 'out' }
export interface TopicRow {
  question_id: string; text: string; layer: string | null; branded: boolean; control: boolean; hits: Record<string, [number, number]>;
  asked: number; mentioned: number; drafts: Partial<Record<string, TopicCell>>; published: number; lacks: number;
  task: null | { task_id: string; kind: WorkKind; assignee: string | null; due: string | null };
}
export interface TopicsData { platforms: { platform: string; label: string; round: number }[]; formats: Record<string, string>; rows: TopicRow[] }
export interface SetupStep { key: string; title: string; note: string; page: string; done: boolean }
export interface CheckRow { key: string; need: string; why: string; count: number; example: string; state: 'have' | 'wait' | 'asked' | 'none' }
export interface OutsideResult { wrong: { said: string; fact: string }[]; problems: string[]; mentions: number; facts: number }
export interface Brand {
  product_id: string; name: string; category?: string; match?: { names?: string[]; aliases?: string[]; exclude?: string[] };
  domains?: string[]; rivals?: Rival[]; voice?: { style: string; avoid: string[] };
}
// ---- 发布（docs/29） ----
export type PublishResult = 'published' | 'not_sent' | 'rejected' | 'cancelled';
export type PublishStatus = 'waiting' | 'sending' | 'draft_box' | 'in_review' | 'published' | 'failed' | 'unknown' | 'cancelled' | 'withdrawn';
export interface PublishInfo { is_ad: boolean; ai_used: boolean; ai_label: 'text' | 'platform' | 'both' | null; cover_url: string; categories?: string[]; tags?: string[] }
export interface Consent { agreed_by: string; agreed_on: string; note: string }
export interface AccountSettings { name: string; per_day: number; gap_minutes: number; origin_url: string }
export interface ChannelAccount extends AccountSettings {
  account_id: string; platform: string; platform_label: string; keys_ok: boolean; enabled: boolean; auto: boolean; day_used: number;
  stopped: { reason: string; by: string; at: string } | null;
  consent: (Consent & { recorded_by: string; recorded_at: string }) | null;
}
export interface ChannelPlatform { key: string; label: string; way: 'direct' | 'draft_box' | 'manual'; needs_origin: boolean; key_fields: string[]; origin_label: string; can_check: boolean; takes_links: boolean; takes_pictures: boolean; updates: boolean }
export interface PoolLink {
  link_id: string; url: string; title: string; keywords: string[]; enabled: boolean; state: 'ok' | 'dead' | 'unsure'; why: string; checked_at: string | null;
}
export interface SuggestedLink { link_id: string; url: string; title: string; state: PoolLink['state']; hits: string[] }
export interface PublishDraft {
  draft_id: string; rev: number; kind?: 'patch' | 'hub' | null; title: string; question_text?: string | null; by_ai: boolean;
  block: string; info: PublishInfo | null; not_for: Record<string, string>; pictures: number;
}
export interface PublishTask {
  task_id: string; draft_id: string; rev: number; account_id: string; title: string; platform_label: string; way: ChannelPlatform['way'];
  account: string | null; status: PublishStatus; status_label: string; reason: string; next: { who: string; what: string };
  choices: PublishResult[]; can_withdraw: boolean; not_before?: string | null; published_url?: string | null; created_at: string; created_by: string; updated_at: string;
}
export interface PublishBoard {
  platforms: ChannelPlatform[]; accounts: ChannelAccount[]; drafts: PublishDraft[]; tasks: PublishTask[]; worker_alive: boolean;
}
export interface StaleArticle {
  record_id: string; draft_id: string | null; hub: boolean; rev: number; draft_rev: number; title: string; url?: string; channel?: string; published_at?: string;
  changes: { fact_id: string; why: string; was: string; now: string }[];
}
export interface LlmSettings {
  base_url: string; model: string; api_key_masked: string; price_in: number | null; price_out: number | null; month_cap: number | null; most_backups: number;
  backups: { id: string; base_url: string; model: string; api_key_masked: string; price_in: number | null; price_out: number | null }[];
}
export interface LlmProbe { ok: boolean; msg: string; backups: { model: string; ok: boolean; msg: string }[] }
export interface LlmBackupIn { id: string; base_url: string; model: string; api_key: string; price_in: number | null; price_out: number | null }
export interface SpendRow { name: string; calls: number; failed: number; guessed: number; no_price: number; input_tokens: number; output_tokens: number; cost: number }
export interface LlmSpend {
  month: string; months: string[]; cap: number | null; blocked: string; total: Omit<SpendRow, 'name'>; by_purpose: SpendRow[]; by_product: SpendRow[]; by_model: SpendRow[];
}
export type LeadStatus = 'new' | 'doing' | 'won' | 'lost' | 'junk';
export interface LeadFormIn { title: string; intro: string; owner: string; contact: string; public_url: string; keep_days: number; lang: 'zh' | 'en' }
export interface LeadForm extends LeadFormIn { form_id: string; on: boolean; url: string; in_articles: boolean }
export interface LeadFormChange { title?: string; intro?: string; owner?: string; contact?: string; public_url?: string; keep_days?: number; lang?: 'zh' | 'en'; on?: boolean }
export interface Lead {
  lead_id: string; status: LeadStatus; name: string; contact: string; message: string; note: string; article: string; article_url: string; came_from: string;
  form_title: string; handled_by: string; at: string; erase_at: string; erased: boolean;
}
export interface LeadBoard {
  forms: LeadForm[]; leads: Lead[]; sources: { name: string; url: string; n: number; won: number }[]; statuses: { key: LeadStatus; label: string }[]; keep_days: number[];
}
export interface AssistantReply {
  said: string; only_looks: boolean; hidden: string[]; can: string[]; how: { text: string; page: PageKey }[];
  found: { key: string; label: string; page: PageKey; lines: { text: string; args: string[] }[] }[];
}
export interface Recipe {
  recipe_id: string; no: number; plan: string; write: string; note: string; in_use: boolean; created_by: string; created_at: string;
  trial: { status: 'queued' | 'running' | 'done' | 'failed'; question: string; at?: string; model?: string | null; text?: DraftText; problems?: string[]; advice?: string[]; reasons?: string[];
    before?: (DraftText & { version?: string | null }) | null } | null;
}
export interface RecipeFormat { id: string; label: string; where: string; chars: [number, number]; own: { plan: string; write: string }; versions: Recipe[] }
export interface RecipeBoard { formats: RecipeFormat[]; questions: { question_id: string; text: string }[]; plan_max: number; write_max: number; blocked: string }
export type CommentTab = 'now' | 'wait' | 'done';
export type CommentStatus = 'new' | 'ready' | 'sending' | 'human' | 'failed' | 'unknown' | 'replied' | 'ignored' | 'closed';
export type CommentResult = 'replied' | 'not_sent' | 'ignored' | 'human' | 'again' | 'closed' | 'wrong';
export interface Stopped { reason: string; by: string; at: string }
export interface CommentItem {
  comment_id: string; text: string; at: string; status: CommentStatus; status_label: string; type_label: string; level_label: string; why: string[];
  due_at: string | null; overdue: boolean; reason: string; account: string | null; platform_label: string; post: { title?: string; url?: string };
  reply: { no: number; text: string; by_ai: boolean; answer_id: string | null; answer_rev: number | null; edited_by?: string | null } | null;
  can_send: boolean; auto_wait: string; choices: CommentResult[];
  sent_by: string | null; sent_at: string | null; auto: boolean; platform_says: string; wrong: { by: string; at: string; note: string } | null;
}
export interface ReplyAccount {
  account_id: string; name: string; platform_label: string; enabled: boolean; reply_api: boolean; read: boolean; limits: Record<string, number>;
  auto: { on: boolean; permit: string; operator: string; by: string | null; at: string | null; stopped: Stopped | null };
  duty: { by: string; until: string } | null; read_at: string | null; read_note: string; auto_today: number; click_today: number;
}
export interface ReplyBoard {
  accounts: ReplyAccount[]; counts: Record<CommentTab, number>; items: CommentItem[]; worker_alive: boolean;
  stopped_posts: { post_id: string; title: string; account: string | null; reason: string; at: string }[];
  limit_fields: { key: string; label: string; low: number; high: number; default: number }[];
}
export interface AnswerText {
  type: string; question: string; about: string; text: string; used_fact_ids: string[]; valid_from: string; valid_to: string;
}
export interface ReplyAnswer extends AnswerText {
  answer_id: string; rev: number; type_label: string; block: string; stopped: Stopped | null;
  reviews: Partial<Record<ReviewKind, Review>>; facts: { fact_id: string; fact: string }[];
}
export interface PublishPackage {
  title: string; summary: string; body: string; title_len: number; body_len: number; title_max: number | null; body_max: number | null;
  limit_note: string; todo: string[]; warnings: string[]; images: DraftImage[];
}
export interface TrashItem { kind: string; id: string; title: string; deleted_at: string; deleted_by: string | null }
// 评测集：答案格式和后端 K2 一致
export interface GoldClaim {
  span: string; start: number; end: number; verdict: string;
  error_type: string | null; fact_id: string | null; time_sensitive: boolean;
}
export interface GoldAnswer { mentioned: boolean; recommend: string | null; rank: number | null; facts: GoldClaim[] | null }
export interface GoldItem {
  item_id: string; question: string; answer: string; brand: string; facts_version: string | null;
  brand_match: { names: string[]; aliases: string[]; exclude: string[] };
  facts: { fact_id: string; fact: string; fact_type: string; product_list_complete: boolean }[] | null;
}
export interface GoldProgress {
  total: number; todo: number; done: number; skipped: number; repeat_left: number; repeat_ready: number; repeat_done: number;
  repeat_from: string | null; outdated: number; needs_human: number | null; by_human: number; by_ai: number | null;
}
export type Agreement = { kind: string; a: { type: string; name: string }; b: { type: string; name: string }; n: number }
  & Record<string, any>;
export interface GoldRun {
  run_id: string; at?: string | null; set?: string | null; llm?: string | null; model?: string | null;
  claim_mode?: string | null; claim_llm?: string | null; code_version?: string | null; rule_version?: string | null; fact_versions?: string[] | null;
  n_items?: number | null; n_groups?: number | null; paper_changed: boolean;
  /** half：AI 标的题里，前三项由人标的有几题。agreement：每组标注者一致率最低的那个考点，只给管理员；没有这一项是没记。 */
  label_source: {
    ai?: number; human?: number; half?: number; people?: number; models?: number;
    agreement?: { type: 'human' | 'ai'; kind: 'repeat' | 'between'; n: number;
      lowest: { point: string; rate: number; agree: number; n: number } }[];
  };
  gate?: { ok: boolean; overridden: boolean; reasons: string[] } | null;
  points: Record<string, null | {
    value: number | null; k: number | null; n: number | null; ci: [number, number] | null;
    unavailable: number | null; change: number | null; not_measured: boolean;
    contradicted: { k: number; n: number } | null;
  }>;
}
export const FACT_TYPE: Record<string, string> = { spec: '规格', price: '价格', feature: '特点', claim: '说法' };
/** 一条事实拆出来的要点（三元组）。scope 是只适用于什么情况，rest 是没读懂的条件。 */
export interface FactPoint {
  subject: string; attribute: string; value: string; unit: string; polarity: '+' | '-';
  valid_from: string | null; valid_to: string | null; scope: string[]; rest: string;
}
export const pointText = (p: Pick<FactPoint, 'subject' | 'attribute' | 'value' | 'unit'>) => `${p.subject} ${p.attribute} ${p.value}${p.unit}`;
export const ERROR_TYPE: Record<string, string> = {
  factual: '和事实不符', outdated: '说的是旧情况', confusion: '和别的产品或品牌弄混了',
  overclaim: '夸大效果', bad_comparison: '比较不成立', fabricated: '没有的事',
};
export type ReviewResult = 'said_wrong' | 'not_wrong' | 'fact_wrong';
export type ReviewStatusKey = 'pending' | 'waiting' | 'done' | 'closed';
export interface ReviewItem {
  review_id: string; status: ReviewStatusKey; current: boolean; platform_label: string; collect_round: number;
  question: string; answer: string; span: string; start: number; claim: string; category: string; error_type: string; method: string;
  fact_id: string; fact: string; source_url: string | null;
  decision: { result: ReviewResult; error_type: string | null; note: string; by: string; at: string } | null;
}
export interface FactVersion { version_id: string; created_at: string; created_by: string; count: number }
export interface RunEstimate {
  job_id: string; version: string; scope: string; platform_label: string; questions: number; repeats: number; total: number;
  duration_s: number; duration_basis: 'measured' | 'guess'; cost: number | null;
  remaining: { day: number; month: number }; problems: string[]; notes: string[];
}
export interface RunJob {
  job_id: string; eval_run_id: string | null; status: string; stage: string | null; platform: string; platform_label: string;
  kind: 'rescore' | 'retest' | null;  // 空的是采集任务
  score_done: number | null; score_total: number | null;
  collect_round: number; total: number; done: number; failed: number; asked: number; failed_asks: number;
  elapsed_s: number; input_tokens: number; output_tokens: number; search_count: number; captcha?: number; cost: number | null;
  pause_reason: string | null; error: string | null; confirmed_at: string | null; confirmed_by: string | null;
  manual?: boolean | null;  // 手动导入的
}
export interface RunCurrent {
  jobs: RunJob[]; worker_alive: boolean;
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

// 手动导入回答（docs/27 §8）
export interface ImportRow {
  key: string | null; line: number | null; question_id: string; question: string; repeat: number; text: string;
  urls: string; no_urls: '' | 'none' | 'unknown'; asked_at: string; asked_by: string; problems: string[];
}
export interface ImportView {
  job_id: string | null; rev: number; platform: string; platform_label: string; repeats: number; total: number; filled: number; problems: number;
  questions: { question_id: string; text: string }[]; missing: { question_id: string; question: string; repeat: number }[]; notes: string[]; rows: ImportRow[];
}
// 发出去的内容（docs/09 §2.1）
export interface PublishedCited {
  platform: string; label: string; round: number; manual: boolean; asked: number; known: number; hits: number;
  state: 'cited' | 'not_cited' | 'searched' | 'not_searched' | 'unknown';
  questions: { question_id: string; text: string; hits: number; asked: number }[];
}
export interface PublishedChange {
  platform: string; label: string; base: (Rate & { round: number }) | null; cur: (Rate & { round: number }) | null;
  control: null | { base: Rate; cur: Rate }; source_note: string | null; conclusion: { status: string; text: string };
}
export interface PublishedItem {
  record_id: string; title: string; channel: string; site: string | null; owner: string; url: string; published_at: string;
  question_ids: string[]; cited: PublishedCited[]; change: PublishedChange[];
}
export interface PublishedData {
  records: PublishedItem[]; overall: PublishedChange[]; min_answers: number; spent_controls: { question_id: string; text: string }[];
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
  restoreSession: async (): Promise<AuthUser> => {
    const session = token;
    const { username, role } = await req<AuthUser>('/auth/me');
    if (!session || session !== token) throw new Error('会话已变更');
    setAuth(session, { username, role });
    return { username, role };
  },
  me: () => req<AuthUser & { products?: string[] }>('/auth/me'),
  questions: (version = 'formal') => req<Question[]>(withP(`/questions?version=${encodeURIComponent(version)}`)),
  reports: () => req<ReportRun[]>(withP('/reports')),
  runEstimate: (version: string, platform: string, scope: string, repeats: number) =>
    req<RunEstimate>(withP(`/runs/estimate?version=${encodeURIComponent(version)}&platform=${encodeURIComponent(platform)}&scope=${encodeURIComponent(scope)}&repeats=${repeats}`), { method: 'POST' }),
  runStart: (jobId: string) => req<RunJob>(withP(`/runs?job_id=${encodeURIComponent(jobId)}&confirm=true`), { method: 'POST' }),
  runJobAction: (jobId: string, action: 'pause' | 'resume' | 'cancel') =>
    req<RunJob>(`/runs/jobs/${encodeURIComponent(jobId)}/${action}`, { method: 'POST' }),
  runCurrent: () => req<RunCurrent>(withP('/runs/current')),
  // SSE 无法带 Authorization 头，用 ?token=（后端仅对无头的请求读 query）
  runStreamUrl: () => `${BASE}${withP(`/runs/stream?token=${encodeURIComponent(token || '')}`)}`,
  // ---- 手动导入回答 ----
  importTemplate: (platform: string, repeats: number, name: string) =>
    saveFile(withP(`/imports/template?platform=${encodeURIComponent(platform)}&repeats=${repeats}`), name),
  importDraft: (platform: string, repeats: number) =>
    req<ImportView>(withP(`/imports/draft?platform=${encodeURIComponent(platform)}&repeats=${repeats}`)),
  importSave: (platform: string, repeats: number, rows: Omit<ImportRow, 'line' | 'question' | 'problems'>[], drop: string[]) =>
    req<ImportView>('/imports/draft', jsonBody('PUT', { product_id: curProduct, platform, repeats, rows, drop })),
  importFile: (platform: string, file: File) => {
    const fd = new FormData();
    fd.append('file', file);
    return req<ImportView>(withP(`/imports/file?platform=${encodeURIComponent(platform)}`), { method: 'POST', body: fd });
  },
  importConfirm: (id: string, rev: number) =>
    req<RunJob>(withP(`/imports/${encodeURIComponent(id)}/confirm?rev=${rev}`), { method: 'POST' }),
  runHistory: () => req<any[]>(withP('/runs')),
  // 报表在线查看：用 Authorization header 取 Blob，令牌不进入 iframe URL。
  reportViewBlob: (runId: string) => authorizedBlobUrl(`/reports/${encodeURIComponent(runId)}/view`),
  downloadReport: (runId: string) => saveFile(`/reports/${encodeURIComponent(runId)}/download`, `${runId}.html`),
  // 用已经采到的回答重新打分、出内部报表，不再提问。只排队，进度看 runCurrent
  makeReport: (platform: string) => req<RunJob>(withP(`/reports?platform=${encodeURIComponent(platform)}`), { method: 'POST' }),
  makeClientReport: (version: string, platform: string, round?: number) =>
    req<{ run_id: string; unreviewed: number }>(withP(`/reports/client?version=${encodeURIComponent(version)}&platform=${encodeURIComponent(platform)}${round ? `&collect_round=${round}` : ''}`), { method: 'POST' }),
  reviewReport: (runId: string, status: ReviewStatus, note = '') =>
    req(`/reports/${encodeURIComponent(runId)}/review`, jsonBody('POST', { status, note })),
  exportRaw: (version: string, platform: string, round?: number) =>
    saveFile(withP(`/export/raw?version=${encodeURIComponent(version)}&platform=${encodeURIComponent(platform)}${round ? `&collect_round=${round}` : ''}`),
      `原始回答-${platform}${round ? `-第${round}轮` : ''}.jsonl`),
  // ---- 全功能（docs/14） ----
  facts: (entity?: string) => req(withP(`/facts${entity ? `?entity=${encodeURIComponent(entity)}` : ''}`)),
  addFact: (b: { entity: string; fact: string; fact_type: string; source_url: string }) =>
    req(withP('/facts'), jsonBody('POST', b)),
  genQuestions: (b: { strategy?: string; brand?: string; competitor?: string; audience?: string; scene?: string; count?: number }) =>
    req<GenQuestions>('/questions/generate', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...b, product_id: curProduct }) }),
  setLayer: (id: string, layer: string) =>
    req<{ question_id: string; intent_layer: string }>(`/questions/${encodeURIComponent(id)}/layer`, jsonBody('PUT', { product_id: curProduct, layer })),
  batchAddQuestions: (version: string, items: string[], strategy = "natural") =>
    req<{ added: number; skipped: number; unsorted: number; flagged: number }>('/questions/batch', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ version, items, strategy, product_id: curProduct }) }),
  fixQuestions: (ids: string[], is_fixed: boolean) =>
    req<{ updated: number }>('/questions/fixed', jsonBody('PUT', { product_id: curProduct, ids, is_fixed })),
  groupQuestions: (ids: string[], group: string) =>
    req<{ grouped: number }>('/questions/group', jsonBody('POST', { product_id: curProduct, ids, group })),
  templates: () => req<{ key: string; name: string; example: string }[]>('/questions/templates'),
  template: (key: string) => req<Template>(withP(`/questions/templates/${encodeURIComponent(key)}`)),
  useTemplate: (key: string, questions: string[], avoid: boolean, asks: boolean) =>
    req<{ added: number; skipped: number; avoid: number; asks: number }>(`/questions/templates/${encodeURIComponent(key)}`, jsonBody('POST', { product_id: curProduct, questions, avoid, asks })),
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
  // 截图也使用鉴权后的 Blob URL，不把令牌放进 img URL。
  gapShotBlob: (reportId: string) => authorizedBlobUrl(`/gaps/${encodeURIComponent(reportId)}/screenshot`),
  // 品牌名由后端按当前产品取，前端不传
  genMany: (ids: string[], format: string) => req<BatchResult>('/content/generate/batch', jsonBody('POST', { product_id: curProduct, question_ids: ids, format })),
  genContent: (questionId: string, format: string, site: string) =>
    req<GenResult>(withP(`/content/generate?question_id=${encodeURIComponent(questionId)}&format=${encodeURIComponent(format)}&site=${encodeURIComponent(site)}`), { method: 'POST' }),
  contentFormats: () => req<ContentFormats>('/content/formats'),
  evidence: () => req<{ rows: EvidenceRow[] }>(withP('/content/evidence')),
  exportEvidence: () => saveFile(withP('/content/evidence/export'), '缺的资料.xlsx'),
  importEvidence: (file: File, confirm: boolean) => {
    const fd = new FormData();
    fd.append('file', file);
    return req<EvidenceImport>(withP(`/content/evidence/import?confirm=${confirm}`), { method: 'POST', body: fd });
  },
  rewriteEvidence: (keys: string[]) =>
    req<{ queued: number; skipped: { question: string; why: string }[] }>(withP('/content/evidence/rewrite'), jsonBody('POST', { keys })),
  // 查没被引用的原因：要抓网页、调模型，最长一分多钟
  checkCause: (reportId: string, ownUrl: string) =>
    req<Cause>(`/gaps/${encodeURIComponent(reportId)}/cause`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ own_url: ownUrl }) }),
  reviewCause: (reportId: string, seen: string, ok: boolean, reason?: string) =>
    req<Cause>(`/gaps/${encodeURIComponent(reportId)}/cause/review`, jsonBody('POST', { seen, ok, reason })),
  patchContent: (gapId: string) =>
    req<GenResult>(withP(`/content/patch?gap_id=${encodeURIComponent(gapId)}`), { method: 'POST' }),
  draft: (draftId: string) => req<DraftDetail>(`/content/drafts/${encodeURIComponent(draftId)}`),
  editDraft: (draftId: string, b: { rev: number; title: string; summary: string; body_paragraphs: string[] }) =>
    req<{ rev: number }>(`/content/drafts/${encodeURIComponent(draftId)}`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) }),
  draftPictures: (draftId: string, b: { rev: number; pictures: Placement[] }) =>
    req<{ rev: number }>(`/content/drafts/${encodeURIComponent(draftId)}/pictures`, jsonBody('PUT', b)),
  exportDraft: (draftId: string, format: 'docx' | 'md', name: string) => saveFile(`/content/drafts/${encodeURIComponent(draftId)}/export?format=${format}`, name),
  pictures: () => req<{ rows: Picture[]; most: number; per_article: number }>(withP('/pictures')),
  addPicture: (file: File, note: string) => {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('note', note);
    return req<{ picture_id: string }>(withP('/pictures'), { method: 'POST', body: fd });
  },
  editPicture: (id: string, note: string) => req(`/pictures/${encodeURIComponent(id)}`, jsonBody('PATCH', { note })),
  delPicture: (id: string) => req(`/pictures/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  pictureBlob: (id: string) => authorizedBlobUrl(`/pictures/${encodeURIComponent(id)}/file`),
  reviewDraft: (draftId: string, b: { kind: ReviewKind; ok: boolean; rev: number; note: string }) =>
    req<{ publishable: boolean }>(`/content/drafts/${encodeURIComponent(draftId)}/review`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) }),
  drafts: () => req<Draft[]>(withP('/content/drafts')),
  hubs: () => req<HubBoard>(withP('/hubs')),
  addHub: (b: HubText) => req<{ draft_id: string }>('/hubs', jsonBody('POST', { product_id: curProduct, title: b.title, summary: b.summary, body_paragraphs: b.body_paragraphs, record_ids: b.record_ids, every: b.every })),
  editHub: (id: string, b: HubText & { rev: number }) => req<{ rev: number }>(`/hubs/${encodeURIComponent(id)}`, jsonBody('PUT', { rev: b.rev, title: b.title, summary: b.summary, body_paragraphs: b.body_paragraphs, record_ids: b.record_ids, every: b.every })),
  hubSeen: (id: string) => req(`/hubs/${encodeURIComponent(id)}/seen`, { method: 'POST' }),
  publishBoard: () => req<PublishBoard>(withP('/publish/board')),
  addAccount: (b: { platform: string; name: string; per_day: number; gap_minutes: number; origin_url: string }) =>
    req<{ account_id: string }>('/publish/accounts', jsonBody('POST', { ...b, product_id: curProduct })),
  editAccount: (id: string, b: { name?: string; per_day?: number; gap_minutes?: number; origin_url?: string; auto?: boolean; consent?: Consent }) =>
    req(`/publish/accounts/${encodeURIComponent(id)}`, jsonBody('PUT', b)),
  accountState: (id: string, enabled: boolean, reason = '') =>
    req(`/publish/accounts/${encodeURIComponent(id)}/state`, jsonBody('POST', { enabled, reason })),
  checkAccount: (id: string) => req<{ message: string }>(`/publish/accounts/${encodeURIComponent(id)}/check`, { method: 'POST' }),
  savePublishInfo: (draftId: string, b: { rev: number; is_ad: boolean; ai_used: boolean; ai_label: PublishInfo['ai_label']; cover_url: string; categories: string[]; tags: string[] }) =>
    req(`/publish/drafts/${encodeURIComponent(draftId)}/info`, jsonBody('PUT', b)),
  addPublishTask: (draftId: string, rev: number, accountId: string, notBefore: string | null, linkIds: string[] = []) =>
    req<{ task_id: string }>('/publish/tasks', jsonBody('POST', { draft_id: draftId, rev, account_id: accountId, not_before: notBefore, link_ids: linkIds })),
  links: () => req<{ links: PoolLink[]; per_article: number }>(withP('/publish/links')),
  addLink: (b: { url: string; title: string; keywords: string[] }) => req<{ link_id: string }>('/publish/links', jsonBody('POST', { ...b, product_id: curProduct })),
  editLink: (id: string, b: { title?: string; keywords?: string[]; enabled?: boolean }) => req(`/publish/links/${encodeURIComponent(id)}`, jsonBody('PUT', b)),
  delLink: (id: string) => req(`/publish/links/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  checkLink: (id: string) => req(`/publish/links/${encodeURIComponent(id)}/check`, { method: 'POST' }),
  collectLinks: () => req<{ added: number }>('/publish/links/import', jsonBody('POST', { product_id: curProduct })),
  linksFor: (draftId: string) => req<{ links: SuggestedLink[] }>(`/publish/drafts/${encodeURIComponent(draftId)}/links`),
  setPublishDay: (taskId: string, notBefore: string | null) =>
    req(`/publish/tasks/${encodeURIComponent(taskId)}/schedule`, jsonBody('PUT', { not_before: notBefore })),
  publishPackage: (taskId: string) => req<PublishPackage>(`/publish/tasks/${encodeURIComponent(taskId)}/package`),
  publishResult: (taskId: string, result: PublishResult, url = '', note = '') =>
    req(`/publish/tasks/${encodeURIComponent(taskId)}/result`, jsonBody('POST', { result, url, note })),
  withdrawArticle: (taskId: string, reason: string, by_hand: boolean) =>
    req(`/publish/tasks/${encodeURIComponent(taskId)}/withdraw`, jsonBody('POST', { reason, by_hand })),
  staleArticles: () => req<{ rows: StaleArticle[] }>(withP('/publish/stale')),
  staleSeen: (recordId: string) => req(`/publish/records/${encodeURIComponent(recordId)}/seen`, { method: 'POST' }),
  recipes: () => req<RecipeBoard>(withP('/recipes')),
  saveRecipe: (format: string, plan: string, write: string, note: string) =>
    req<{ recipe_id: string }>('/recipes', jsonBody('POST', { product_id: curProduct, format, plan, write, note })),
  useRecipe: (format: string, recipe_id: string | null) => req('/recipes/use', jsonBody('PUT', { product_id: curProduct, format, recipe_id })),
  tryRecipe: (id: string, question_id: string) => req(`/recipes/${encodeURIComponent(id)}/try`, jsonBody('POST', { question_id })),
  leads: () => req<LeadBoard>(withP('/leads')),
  addLeadForm: (b: LeadFormIn) =>
    req<{ form_id: string }>('/leads/forms', jsonBody('POST', { product_id: curProduct, title: b.title, intro: b.intro, owner: b.owner, contact: b.contact, public_url: b.public_url, keep_days: b.keep_days, lang: b.lang })),
  setLeadForm: (id: string, b: LeadFormChange) =>
    req(`/leads/forms/${encodeURIComponent(id)}`, jsonBody('PUT', { title: b.title, intro: b.intro, owner: b.owner, contact: b.contact, public_url: b.public_url, keep_days: b.keep_days, lang: b.lang, on: b.on })),
  delLeadForm: (id: string) => req(`/leads/forms/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  setLead: (id: string, status: LeadStatus, note?: string) => req(`/leads/${encodeURIComponent(id)}`, jsonBody('PUT', { status, note })),
  eraseLead: (id: string) => req(`/leads/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  exportLeads: () => saveFile(withP('/leads/export'), 'leads.xlsx'),
  askAssistant: (question: string) => req<AssistantReply>('/assistant', jsonBody('POST', { product_id: curProduct, question })),
  replyBoard: (tab: CommentTab) => req<ReplyBoard>(withP(`/replies/board?tab=${tab}`)),
  pasteComments: (b: { account_id: string; title: string; url: string; texts: string[] }) =>
    req<{ added: number; same: number }>('/replies/paste', jsonBody('POST', b)),
  replyText: (id: string) => req<{ text: string; no: number }>(`/replies/items/${encodeURIComponent(id)}/text`),
  editReply: (id: string, no: number, text: string) => req(`/replies/items/${encodeURIComponent(id)}/text`, jsonBody('PUT', { no, text })),
  sendReply: (id: string, no: number) => req<{ status: CommentStatus }>(`/replies/items/${encodeURIComponent(id)}/send`, jsonBody('POST', { no })),
  commentResult: (id: string, result: CommentResult, note = '') =>
    req(`/replies/items/${encodeURIComponent(id)}/result`, jsonBody('POST', { result, note })),
  replyAnswers: () => req<{ answers: ReplyAnswer[]; types: { key: string; label: string }[] }>(withP('/replies/answers')),
  addAnswer: (b: { type: string; question: string; about: string; text: string; used_fact_ids: string[]; valid_from: string; valid_to: string }) =>
    req<{ answer_id: string }>('/replies/answers', jsonBody('POST', { ...b, product_id: curProduct })),
  editAnswer: (id: string, b: { rev: number; type: string; question: string; about: string; text: string; used_fact_ids: string[]; valid_from: string; valid_to: string }) =>
    req(`/replies/answers/${encodeURIComponent(id)}`, jsonBody('PUT', b)),
  reviewAnswer: (id: string, b: { kind: ReviewKind; ok: boolean; rev: number; note: string }) =>
    req(`/replies/answers/${encodeURIComponent(id)}/review`, jsonBody('POST', b)),
  stopAnswer: (id: string, reason: string) => req(`/replies/answers/${encodeURIComponent(id)}/stop`, jsonBody('POST', { reason })),
  replySettings: (accountId: string, b: { read?: boolean; limits?: Record<string, number> }) =>
    req(`/replies/accounts/${encodeURIComponent(accountId)}`, jsonBody('PUT', b)),
  autoReply: (accountId: string, b: { on: boolean; permit?: string; operator?: string; reason?: string }) =>
    req(`/replies/accounts/${encodeURIComponent(accountId)}/auto`, jsonBody('POST', b)),
  replyDuty: (accountId: string) => req(`/replies/accounts/${encodeURIComponent(accountId)}/duty`, { method: 'POST' }),
  resumePost: (postId: string) => req(`/replies/posts/${encodeURIComponent(postId)}/resume`, { method: 'POST' }),
  publish: (b: { draft_id: string; channel: string; published_url: string; owner: string }) =>
    req('/publish', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) }),
  retest: (version = 'formal', platform = 'doubao', baseline = 'previous') =>
    req<RunJob>(withP(`/retest?version=${encodeURIComponent(version)}&platform=${encodeURIComponent(platform)}&baseline=${baseline}`), { method: 'POST' }),
  comparisons: () => req<Comparison[]>(withP('/comparisons')),
  reviewComparison: (id: string, status: ReviewStatus, note = '') =>
    req(`/comparisons/${encodeURIComponent(id)}/review`, jsonBody('POST', { status, note })),
  setControls: (ids: string[]) =>
    req<{ controls: number }>('/retest/controls', jsonBody('PUT', { product_id: curProduct, question_ids: ids })),
  published: () => req<PublishedData>(withP('/retest/published')),
  setPublishedQuestions: (recordId: string, ids: string[]) =>
    req<{ question_ids: string[] }>(`/retest/published/${encodeURIComponent(recordId)}/questions`, jsonBody('PUT', { question_ids: ids })),
  site: () => req<{ domains: string[]; check: SiteCheck | null; visits: SiteVisits | null }>(withP('/site')),
  checkSite: (domain: string) => req<SiteCheck>('/site/check', jsonBody('POST', { product_id: curProduct, domain })),
  siteFiles: (domain: string) => req<{ files: SiteFile[] }>(withP(`/site/files?domain=${encodeURIComponent(domain)}`)),
  importVisits: (file: File) => {
    const fd = new FormData();
    fd.append('file', file);
    return req<SiteVisits>(withP('/site/visits'), { method: 'POST', body: fd });
  },
  importFact: (file: File, entity = '') => {
    const fd = new FormData();
    fd.append('file', file);
    return req(withP(`/facts/import${entity ? `?entity=${encodeURIComponent(entity)}` : ''}`), { method: 'POST', body: fd });
  },
  importPages: (urls: string[]) => req<{ rows: PageRead[] }>('/facts/import/url', jsonBody('POST', { product_id: getProduct(), urls })),
  editFact: (factId: string, b: Record<string, unknown>) =>
    req<{ labels_to_review: number }>(`/facts/${encodeURIComponent(factId)}`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) }),
  saveFactPoints: (factId: string, triples: FactPoint[] | null) =>
    req<{ labels_to_review: number }>(`/facts/${encodeURIComponent(factId)}/triples`, jsonBody('PUT', { triples })),
  keepFact: (factId: string) => req(`/facts/${encodeURIComponent(factId)}/review`, { method: 'POST' }),
  // 两条事实对不上时，定下用哪一条
  resolveFact: (factId: string, keepId: string) =>
    req(`/facts/resolve?fact_id=${encodeURIComponent(factId)}&keep_id=${encodeURIComponent(keepId)}`, { method: 'POST' }),
  factHistory: (factId: string) => req<any[]>(`/facts/${encodeURIComponent(factId)}/history`),
  factVersions: () => req<FactVersion[]>(withP('/facts/versions')),
  factVersion: (id: string) => req<FactVersion & { facts: any[] }>(`/facts/versions/${encodeURIComponent(id)}`),
  saveFactVersion: () =>
    req<{ version_id: string; count: number; reused: boolean; goldset_items: number }>(withP('/facts/versions'), { method: 'POST' }),
  // ---- 去哪发 ----
  where: () => req<WhereData>(withP('/where')),
  answers: (w: { matrix?: boolean; platform: string; round: number; question_id: string; show: AnswerShow; text: string; page: number }) => {
    const q = new URLSearchParams({ show: w.show, page: String(w.page), text: w.text });
    if (w.platform) q.set('platform', w.platform);
    if (w.round) q.set('collect_round', String(w.round));
    if (w.matrix) q.set('matrix', 'true');
    if (w.question_id) q.set('question_id', w.question_id);
    return req<AnswerPage>(withP(`/answers?${q}`));
  },
  answer: (id: string) => req<AnswerDetail>(`/answers/${id}`),
  collectionHistory: (offset: number) => req<{jobs: RunJob[]; more: boolean}>(withP(`/runs/history?offset=${offset}`)),
  collectionDetail: (id: string) => req<{ job: RunJob; tasks: HistoryTask[] }>(withP(`/runs/history/${encodeURIComponent(id)}`)),
  monthlyCap: (platform: string) => req<MonthlyCap>(withP(`/runs/monthly-cap?platform=${encodeURIComponent(platform)}`)),
  saveMonthlyCap: (platform: string, limit: number) => req<MonthlyCap>(withP(`/runs/monthly-cap?platform=${encodeURIComponent(platform)}&limit=${limit}`), { method: 'PUT' }),
  fourWeeks: () => req<FourWeeks>(withP('/runs/four-weeks')),
  // rounds 只在看共同题时有用：只比选中的几轮，不选就是全部
  visibilitySamples: (platform: string, round: number, metric: string, common: boolean, rounds: number[] = []) =>
    req<{ k: number; n: number; items: { id: string; hit: boolean; question: string; repeat: number; collected_at: string | null }[] }>(
      withP(`/visibility/samples?platform=${encodeURIComponent(platform)}&collect_round=${round}&metric=${metric}&common=${common}${rounds.map((r) => `&rounds=${r}`).join('')}`)),
  visibility: (common = false, platform = '', rounds: number[] = []) =>
    req<{ platforms: VisibilityPlatform[] }>(withP(`/visibility?common=${common}${platform ? `&platform=${encodeURIComponent(platform)}` : ''}${rounds.map((r) => `&rounds=${r}`).join('')}`)),
  roundPair: (platform: string, base: number, cur: number) =>
    req<RoundPair>(withP(`/visibility/pair?platform=${encodeURIComponent(platform)}&base=${base}&cur=${cur}`)),
  specials: () => req<SpecialCase[]>(withP('/special-diagnoses')),
  decideSpecial: (id: string, ok: boolean, note: string) => req<SpecialCase>(`/special-diagnoses/${encodeURIComponent(id)}/decision`, jsonBody('POST', { ok, note })),
  tasks: () => req<WorkBoard>(withP('/tasks')),
  addTask: (t: { title: string; kind: WorkKind; question_id?: string | null; assignee?: string | null; due?: string | null; note?: string; gap_id?: string; special_id?: string }) =>
    req<Work>('/tasks', jsonBody('POST', { ...t, product_id: curProduct })),
  setTask: (id: string, t: { title?: string; kind?: WorkKind; assignee?: string | null; due?: string | null; note?: string; status?: Work['status'] }) =>
    req<Work>(`/tasks/${encodeURIComponent(id)}`, jsonBody('PUT', t)),
  topics: () => req<TopicsData>(withP('/topics')),
  setup: () => req<{ steps: SetupStep[] }>(withP('/setup')),
  checklist: () => req<{ rows: CheckRow[] }>(withP('/content/checklist')),
  askChecklist: (keys: string[]) => req<{ added: number }>(withP('/content/checklist'), jsonBody('POST', { keys })),
  checkOutside: (title: string, text: string) => req<OutsideResult>('/content/check', jsonBody('POST', { title, text, product_id: curProduct })),
  saveVoice: (id: string, style: string, avoid: string[]) => req(`/products/${encodeURIComponent(id)}/voice`, jsonBody('PUT', { style, avoid })),
  rivals: () => req<RivalsData>(withP('/rivals')),
  saveRivals: (domains: string[], rivals: { name: string; aliases: string[]; domains: string[] }[]) =>
    req('/rivals', jsonBody('PUT', { product_id: curProduct, domains, rivals })),
  addSite: (b: { name: string; domains: string[]; publish: PublishKey; how: string; formats: string[]; ad_label: string; rule_url: string; rule_checked_on: string | null; owner: string }) =>
    req<SiteProfile>('/where/sites', jsonBody('POST', b)),
  updSite: (id: string, b: { rev: number; name: string; domains: string[]; publish: PublishKey; how: string; formats: string[]; ad_label: string; rule_url: string; rule_checked_on: string | null; owner: string }) =>
    req<SiteProfile>(`/where/sites/${encodeURIComponent(id)}`, jsonBody('PUT', b)),
  // ---- 矛盾复核 ----
  reviewQueue: (status: ReviewStatusKey) =>
    req<{ counts: Record<ReviewStatusKey, number>; items: ReviewItem[] }>(withP(`/verify?status=${status}`)),
  decideReview: (id: string, b: { result: ReviewResult; error_type: string; note: string }) =>
    req(`/verify/${encodeURIComponent(id)}`, jsonBody('POST', b)),
  // ---- 评测集 ----
  goldNext: (mode: 'new' | 'repeat') => req<{ item: GoldItem | null; why: string | null }>(withP(`/goldset/next?mode=${mode}`)),
  goldSave: (b: { item_id: string; answer: GoldAnswer | null; skipped: boolean; note: string }) =>
    req('/goldset/labels', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) }),
  goldProgress: () => req<GoldProgress>(withP('/goldset/progress')),
  goldItems: () => req<{ item_id: string; question: string; labelled: boolean; can_open: boolean; differs: boolean | null; outdated: boolean | null; needs_human?: boolean }[]>(withP('/goldset/items')),
  goldOpen: (id: string, confirm: boolean) => req(`/goldset/items/${encodeURIComponent(id)}/open?confirm=${confirm}`, { method: 'POST' }),
  goldAgreement: () => req<Agreement[]>(withP('/goldset/agreement')),
  goldRuns: () => req<GoldRun[]>(withP('/goldset/runs')),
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
  // ---- 日周月报、分享链接（docs/31 §4） ----
  periods: () => req<PeriodReport[]>(withP('/reports/period')),
  periodStart: (kind: PeriodKind, day: string) => req<PeriodStart>(withP(`/reports/period/start?kind=${kind}&day=${day}`)),
  makePeriod: (b: { kind: PeriodKind; day: string; note: string; plan: string }) =>
    req<{ run_id: string }>('/reports/period', jsonBody('POST', { product_id: curProduct, kind: b.kind, day: b.day, note: b.note, plan: b.plan })),
  shares: (runId: string) => req<ShareLink[]>(`/reports/${encodeURIComponent(runId)}/shares`),
  addShare: (runId: string, days: number) => req<{ share_id: string; token: string }>(`/reports/${encodeURIComponent(runId)}/shares`, jsonBody('POST', { days })),
  delShare: (shareId: string) => req(`/reports/shares/${encodeURIComponent(shareId)}`, { method: 'DELETE' }),
  shareUrl: (token: string) => `${window.location.origin}${BASE}/share?t=${token}`,
  // ---- 定时计划、采集机 ----
  autoPlatforms: () => req<AutoPlatform[]>('/runs/platforms'),
  plans: (kind: PlanKind) => req<{ worker_alive: boolean; plans: Plan[] }>(withP(`/schedules?kind=${kind}`)),
  addPlan: (b: { kind: PlanKind; every: string; at_day: number; hour: number; platform: string; scope: string; repeats: number; format: string; count: number }) =>
    req<Plan>('/schedules', jsonBody('POST', { product_id: curProduct, kind: b.kind, every: b.every, at_day: b.at_day, hour: b.hour, platform: b.platform || null, scope: b.scope, repeats: b.repeats, format: b.format, count: b.count })),
  switchPlan: (id: string, on: boolean) => req<Plan>(`/schedules/${encodeURIComponent(id)}`, jsonBody('PUT', { on })),
  delPlan: (id: string) => req(`/schedules/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  helpers: () => req<Helper[]>('/helpers'),
  addHelper: (name: string) => req<{ helper_id: string; token: string }>('/helpers', jsonBody('POST', { name })),
  stopHelper: (id: string) => req(`/helpers/${encodeURIComponent(id)}/stop`, { method: 'POST' }),
  downloadHelper: () => saveFile('/helpers/extension.zip', 'geo-browser-helper.zip'),
  openKeys: () => req<OpenKey[]>(withP('/open-keys')),
  addOpenKey: (name: string) => req<{ key_id: string; token: string }>('/open-keys', jsonBody('POST', { product_id: curProduct, name })),
  stopOpenKey: (id: string) => req(`/open-keys/${encodeURIComponent(id)}/stop`, { method: 'POST' }),
  machines: () => req<Machine[]>('/machines'),
  addMachine: (name: string) => req<{ machine_id: string; token: string }>('/machines', jsonBody('POST', { name })),
  stopMachine: (id: string) => req(`/machines/${encodeURIComponent(id)}/stop`, { method: 'POST' }),
  // ---- 操作日志、通知（仅管理员） ----
  audit: (f: { who: string; group: string; since: string; until: string; page: number }) => {
    const q = new URLSearchParams({ page: String(f.page) });
    if (f.who) q.set('user_name', f.who);
    if (f.group) q.set('group', f.group);
    if (f.since) q.set('since', f.since);
    if (f.until) q.set('until', f.until);
    return req<AuditPage>(`/audit?${q}`);
  },
  notify: () => req<NotifyView>('/settings/notify'),
  saveNotify: (b: { webhook_url?: string; on?: Record<string, boolean> }) =>
    req<NotifyView>('/settings/notify', jsonBody('PUT', { webhook_url: b.webhook_url, on: b.on })),
  testNotify: () => req<{ ok: boolean }>('/settings/notify/test', { method: 'POST' }),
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
  settingsLlm: () => req<LlmSettings>('/settings/llm'),
  llmSpend: (month: string) => req<LlmSpend>(`/settings/llm/usage${month ? `?month=${month}` : ''}`),
  // ---- 抽检（ADR-002） ----
  inspection: () => req(withP('/inspection')),
  inspectionStats: () => req(withP('/inspection/stats')),
  // ---- 公司 / 账号 / API（「输入公司」面板） ----
  company: () => req<{ company_id: string; name: string } | null>('/settings/company'),
  setCompany: (name: string) =>
    req<{ company_id: string; name: string }>('/settings/company', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name }) }),
  users: () => req<any[]>('/settings/users'),
  userAdd: (b: { username: string; password: string; role: string; products: string[] }) =>
    req('/settings/users', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) }),
  userUpd: (id: string, b: { password?: string; role?: string; products?: string[] }) =>
    req(`/settings/users/${encodeURIComponent(id)}`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) }),
  userDel: (id: string) => req(`/settings/users/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  llmSave: (b: { base_url?: string; model?: string; api_key?: string; price_in: number | null; price_out: number | null; month_cap: number | null; backups: LlmBackupIn[] }) =>
    req<LlmSettings>('/settings/llm', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) }),
  llmProbe: () => req<LlmProbe>('/settings/llm/probe', { method: 'POST' }),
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