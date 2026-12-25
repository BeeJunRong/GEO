// 仪表盘的算术：只用已入库的报表，不发请求。
import type { ReportRun } from '../api';

export interface Point { round: number; k: number; n: number }
export interface Series { platform: string; label: string; color: string; points: Point[] }

const COLORS = ['var(--c1)', 'var(--c2)', 'var(--c3)', 'var(--c4)', 'var(--c5)', 'var(--c6)', 'var(--c7)', 'var(--c8)'];
const ORDER = ['doubao', 'deepseek', 'qwen', 'wenxin', 'ernie', 'yuanbao', 'hunyuan', 'kimi'];
const rank = (p: string) => { const i = ORDER.findIndex((x) => p.startsWith(x)); return i < 0 ? ORDER.length : i; };

/** 一家 AI 一种颜色，每一页都一样。 */
const FIXED = ['doubao', 'deepseek_api', 'qwen_api', 'deepseek_web', 'qwen_web', 'wenxin_web', 'yuanbao_web', 'kimi_web'];
const SAME: Record<string, string> = { doubao_api: 'doubao', kimi_api: 'kimi_web', hunyuan_api: 'yuanbao_web', ernie_api: 'wenxin_web' };  // 只有八种颜色，同一家公司的接口和网页用同一种，靠名字区分
export const colorOf = (platform: string) => COLORS[Math.max(0, FIXED.indexOf(SAME[platform] ?? platform))];

const MONTH = 35 * 86400e3;  // 每周一轮重点、每月一轮全量：重点轮停了超过一个月，就改看全量
const scopeOf = (r: ReportRun) => r.scope || 'standard';
const usable = (reports: ReportRun[]) => reports.filter((r) => (r.question_set_version || 'formal') === 'formal' && r.summary?.n && r.collect_round != null);

/** 首页看哪种范围的轮次，所有平台用同一种，合起来算才有意义。最近还在问重点题就看重点题；随机抽几题的每次题都不同，没有别的才用。 */
function homeScope(reports: ReportRun[]): string {
  const at = new Map<string, number>();  // 每一轮第一次出报表的时间：旧的一轮重新出报表，不算新的一轮
  const seen = new Map<string, number>();
  for (const r of reports) {
    const key = `${r.platform}:${r.collect_round}`, time = Date.parse(r.created_at.replace(' ', 'T'));
    seen.set(key, Math.min(seen.get(key) ?? Infinity, time));
  }
  for (const r of reports) {
    const scope = scopeOf(r) === 'manual' ? 'standard' : scopeOf(r);
    at.set(scope, Math.max(at.get(scope) ?? -Infinity, seen.get(`${r.platform}:${r.collect_round}`)!));
  }
  if (at.size > 1) at.delete('quick');
  const latest = Math.max(...at.values());
  if ((at.get('priority') ?? -Infinity) >= latest - MONTH) return 'priority';
  return [...at.keys()].find((k) => at.get(k) === latest) ?? 'standard';
}

/** 首页的数看的是什么题，哪几家因为没有这种轮次没算进来。看全部题、一家都没落下时不用说。 */
export function homeNote(reports: ReportRun[]): string {
  const all = usable(reports);
  if (!all.length) return '';
  const scope = homeScope(all), shown = new Set(seriesOf(reports).map((s) => s.platform));
  const left = [...new Map(all.filter((r) => !shown.has(r.platform)).map((r) => [r.platform, r.platform_label])).values()];
  const what = scope === 'priority' ? '这里只看重点题。' : scope === 'quick' ? '这里只有随机抽几题的结果，每次题不同，不比高低。' : scope === 'no_brand' ? '这里只看不含品牌名的题。' : '';
  return what + (left.length ? `${left.join('、')}没有问过同样范围的题，没有算进来。` : '');
}

/** 每个平台每一轮取最新的一份正式题报表，只留问题范围一样的几轮。人工录入的可能只填了几道，这个平台有自动采的就不用它。颜色跟着平台走，不跟着名次走。 */
export function seriesOf(reports: ReportRun[]): Series[] {
  const all = usable(reports), scope = homeScope(all);
  const auto = new Set(all.filter((r) => scopeOf(r) !== 'manual').map((r) => r.platform));
  const newest = all
    .filter((r) => (scopeOf(r) === 'manual' ? scope === 'standard' && !auto.has(r.platform) : scopeOf(r) === scope))
    .sort((a, b) => b.created_at.localeCompare(a.created_at));
  const by = new Map<string, { label: string; rounds: Map<number, Point> }>();
  for (const r of newest) {
    const s = by.get(r.platform) ?? { label: r.platform_label, rounds: new Map<number, Point>() };
    const round = r.collect_round as number;
    if (!s.rounds.has(round)) s.rounds.set(round, { round, k: r.summary!.k, n: r.summary!.n });
    by.set(r.platform, s);
  }
  return [...by.keys()].sort((a, b) => rank(a) - rank(b) || a.localeCompare(b)).map((platform) => ({
    platform, label: by.get(platform)!.label, color: colorOf(platform),
    points: [...by.get(platform)!.rounds.values()].sort((a, b) => a.round - b.round).slice(scope === 'quick' ? -1 : 0),
  }));
}

const company = (label: string) => label.replace(/（.*）/, '');

/** 图里用的平台短名。有网页和 API 两条通道的，后接上的那条带上「网页」或「API」，免得重名。 */
export const short = (label: string) => company(label.replace(/^(DeepSeek|通义千问)（网页）$/, '$1 网页').replace(/^(豆包|Kimi|文心一言)（官方 API）$/, '$1 API'));

/** 有几家：同一家的网页和 API 算一家。 */
export const companies = (series: Series[]) => new Set(series.map((s) => company(s.label))).size;

export const first = (s: Series) => s.points[0];
export const last = (s: Series) => s.points[s.points.length - 1];
export const whole = (p: { k: number; n: number }) => Math.floor((200 * p.k + p.n) / (2 * p.n));  // 和 api.ts 的 percent 同样取整

/** 95% 的可能范围（Wilson），返回百分数。 */
export function range({ k, n }: { k: number; n: number }): [number, number] {
  const z = 1.96, p = k / n, d = 1 + (z * z) / n;
  const c = (p + (z * z) / (2 * n)) / d, h = (z * Math.sqrt((p * (1 - p)) / n + (z * z) / (4 * n * n))) / d;
  return [(c - h) * 100, (c + h) * 100];
}

/** 两头的可能范围不重叠才算变了：1 变高，-1 变低，0 没有测出变化。 */
export function moved(s: Series): -1 | 0 | 1 {
  if (s.points.length < 2) return 0;
  const a = range(first(s)), b = range(last(s));
  return b[0] > a[1] ? 1 : b[1] < a[0] ? -1 : 0;
}

/** 综合得分：各平台提到次数相加，除以回答总数。只看大趋势，比高低看每家自己的数。 */
export function combined(series: Series[], pick: (s: Series) => Point) {
  const k = series.reduce((sum, s) => sum + pick(s).k, 0);
  const n = series.reduce((sum, s) => sum + pick(s).n, 0);
  return n ? { k, n } : null;
}
