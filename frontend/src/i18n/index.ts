// 界面语言。页面照旧用中文写，换成英文时在渲染那一步查对照表（en.json）：中文原句是键，{0}、{1} 是填进去的内容。
// 表里没有的照原样显示中文。写新页面不用改写法，加了新的句子跑一次 npm run i18n 看缺哪些。docs/32 §3。
export type Lang = 'zh' | 'en';
const KEY = 'geo-lang';
export const lang: Lang = localStorage.getItem(KEY) === 'en' ? 'en' : 'zh';

/** 换语言要刷新：很多字在打开页面时就定下来了。 */
export function setLang(to: Lang) { localStorage.setItem(KEY, to); location.reload(); }

const HAN = /[\u3400-\u9fff]/;
const HOLE = /\{(\d+)\}/g;
const MARKS: Record<string, string> = { '，': ', ', '。': '. ', '：': ': ', '；': '; ', '、': ', ', '（': ' (', '）': ')', '？': '? ', '！': '! ', '「': '“', '」': '”', '　': ' ' };
const LONGEST = 400;  // 再长的多半是文章和回答，不去翻

interface Pattern { zh: string; re: RegExp; order: number[]; piece: string; weight: number; loose: boolean }
let words = new Map<string, string>();
let pieces = new Set<string>();      // 句子里固定的那几段，用来认出哪些是填进去的
let patterns: Pattern[] = [];
const seen = new Map<string, string>();

const holesOf = (s: string) => [...s.matchAll(HOLE)].map((m) => Number(m[1]));
const escape = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

export function load(table: Record<string, string>) {
  words = new Map(Object.entries(table));
  for (const [zh, en] of Object.entries(table)) if (zh !== zh.trim() && !words.has(zh.trim())) words.set(zh.trim(), en.trim());
  pieces = new Set(); patterns = []; seen.clear();
  for (const zh of words.keys()) {
    const order = holesOf(zh);
    if (!order.length) continue;
    const parts = zh.split(/\{\d+\}/);
    for (const p of parts) if (p) pieces.add(p);
    const han = parts.join('').replace(/[^\u3400-\u9fff]/g, '').length;
    if (!han) continue;
    patterns.push({ zh, order, weight: parts.join('').length, loose: han < 4, piece: [...parts].sort((a, b) => b.length - a.length)[0], re: new RegExp(`^${parts.map(escape).join('([\\s\\S]*?)')}$`) });
  }
  patterns.sort((a, b) => b.weight - a.weight);  // 固定的字越多，越不会认错
}

const marks = (s: string) => (HAN.test(s) ? s : s.replace(/[，。：；、（）？！「」　]/g, (c) => MARKS[c]).replace(/ {2,}/g, ' '));
export const fill = (text: string, args: string[]) => text.replace(HOLE, (_, n) => args[Number(n)] ?? '');

/** 几样东西连在一起的，比如「首页 › 任务」「豆包 64%，通义千问 20%」，从大到小一层层拆开看。 */
const SPLITS = [/( › | \/ |、|；|，|：|。|\n)/, /( )(?![^（]*）)/, /(（|）)/];

/** any 为 true 时，认得几段换几段（悬停提示、读屏用的说明）；不然要全都认得才换，免得改动别人写的字。 */
function look(s: string, any: boolean): string {
  const same = words.get(s);
  if (same !== undefined) return same;
  for (const p of patterns) {
    if (!s.includes(p.piece)) continue;
    const m = p.re.exec(s);
    if (!m || (p.loose && m.slice(1).some((x) => /[，；。]/.test(x)))) continue;
    if (p.loose && !any && m.slice(1).some((x) => HAN.test(x) && HAN.test(tr(x)))) continue;  // 固定的字太少，填的又是没见过的中文，多半不是这一句
    const args: string[] = [];
    p.order.forEach((n, i) => { args[n] = tr(m[i + 1], any); });
    return fill(words.get(p.zh)!, args);
  }
  for (const by of SPLITS) {
    const parts = s.split(by);
    if (parts.length < 2) continue;
    const out = parts.map((x) => (x.length > 1 || words.has(x) ? tr(x, any) : x)).join('');
    if (any ? out !== s : !HAN.test(out)) return out;
  }
  return s;
}

/** 一句话换成现在的语言。前后的空格留着。 */
export function tr(text: string, any = false): string {
  if (lang === 'zh' || !text || text.length > LONGEST) return text;
  if (!HAN.test(text)) return marks(text);
  const id = (any ? '+' : '-') + text;
  const old = seen.get(id);
  if (old !== undefined) return old;
  const exact = words.get(text);
  const [, before, core, after] = /^(\s*)([\s\S]*?)(\s*)$/.exec(text)!;
  const out = marks(exact ?? before + look(core, any) + after);
  if (seen.size > 5000) seen.clear();
  seen.set(id, out);
  return out;
}

/** 一串子节点：固定的字拼成句子去查，别的当成填进去的内容，按译文的顺序放回去。查不到就一段一段换。 */
export function trChildren(kids: unknown[]): unknown[] {
  if (!kids.some((k) => typeof k === 'string' && HAN.test(k))) return kids.map((k) => (typeof k === 'string' ? marks(k) : k));
  // 填进去的字碰巧和某句里固定的字一样时，第一遍会认错，第二遍把单独成句的都当成填进去的
  for (const whole of [false, true]) {
    let zh = '';
    const args: unknown[] = [];
    for (let i = 0; i < kids.length;) {
      // 挨着的几段字可能是一句话拆开写的，拼得最长的那种先试
      let to = i;
      while (to < kids.length && typeof kids[to] === 'string') to++;
      while (to > i && (!pieces.has(kids.slice(i, to).join('')) || (whole && words.has(kids.slice(i, to).join(''))))) to--;
      if (to > i) { zh += kids.slice(i, to).join(''); i = to; continue; }
      const k = kids[i++];
      zh += `{${args.length}}`;
      args.push(typeof k === 'string' ? tr(k) : k);
    }
    const en = words.get(zh);
    if (en !== undefined) return en.split(/(\{\d+\})/).map((x) => { const m = /^\{(\d+)\}$/.exec(x); return m ? args[Number(m[1])] : x; });
  }
  // 中文一句挨一句不用空格，英文要
  let zh = '';
  return kids.map((k) => {
    if (typeof k !== 'string') { zh = ''; return k; }
    const gap = /[。，；：？！]$/.test(zh) ? ' ' : '';
    zh = k || zh;
    const en = tr(k);
    return gap && /^\w/.test(en) ? gap + en : en;
  });
}
