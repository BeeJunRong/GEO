// npm run i18n：列出页面上有、对照表里还没有的中文，和表里已经用不着的。--check 有缺的就算不通过，并试几句翻得对不对（CI 用）。
// 加 --write 把缺的写进 src/i18n/todo.json（值留空，翻好了并进 en.json）。
import fs from 'node:fs';
import path from 'node:path';
import ts from 'typescript';

const SRC = path.join(import.meta.dirname, '..', 'src');
const HAN = /[\u3400-\u9fff]/;
const files = (d) => fs.readdirSync(d, { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? (e.name === 'i18n' ? [] : files(path.join(d, e.name))) : /\.tsx?$/.test(e.name) ? [path.join(d, e.name)] : []));

/** 和编译时一样：换行两边的空白不要，几行并成一行。 */
const jsxText = (raw) => {
  const lines = raw.split(/\r?\n/);
  return lines.map((l, i) => { let x = l; if (i > 0) x = x.replace(/^[ \t]+/, ''); if (i < lines.length - 1) x = x.replace(/[ \t]+$/, ''); return x; }).filter(Boolean).join(' ');
};

const found = new Map();
const add = (zh, file) => { if (HAN.test(zh) && !found.has(zh)) found.set(zh, path.basename(file)); };
for (const file of files(SRC)) {
  const sf = ts.createSourceFile(file, fs.readFileSync(file, 'utf8'), ts.ScriptTarget.Latest, true, file.endsWith('x') ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  const visit = (n) => {
    if (ts.isJsxElement(n) || ts.isJsxFragment(n)) {
      let zh = ''; let i = 0;
      for (const c of n.children) {
        if (ts.isJsxText(c)) zh += jsxText(c.text);
        else if (ts.isJsxExpression(c)) { if (c.expression) zh += ts.isStringLiteralLike(c.expression) ? c.expression.text : `{${i++}}`; } else zh += `{${i++}}`;
      }
      add(zh, file);
    } else if (ts.isTemplateExpression(n)) {
      add(n.head.text + n.templateSpans.map((s, i) => `{${i}}${s.literal.text}`).join(''), file);
    } else if (ts.isStringLiteralLike(n)) add(n.text, file);
    ts.forEachChild(n, visit);
  };
  visit(sf);
}
const en = JSON.parse(fs.readFileSync(path.join(SRC, 'i18n', 'en.json'), 'utf8'));
const lack = [...found].filter(([zh]) => !(zh in en));
for (const [zh, file] of lack.slice(0, 200)) console.log(`${file}\t${zh}`);
console.log(`页面上 ${found.size} 句，缺 ${lack.length} 句`);
if (process.argv.includes('--write')) fs.writeFileSync(path.join(SRC, 'i18n', 'todo.json'), JSON.stringify(Object.fromEntries(lack.map(([zh]) => [zh, ''])), null, 1));

if (process.argv.includes('--check')) {
  const js = ts.transpileModule(fs.readFileSync(path.join(SRC, 'i18n', 'index.ts'), 'utf8'), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
  const m = { exports: {} };
  new Function('exports', 'module', 'localStorage', js)(m.exports, m, { getItem: () => 'en' });
  const { load, tr, trChildren } = m.exports;
  load({ '共 {0} 条': '{0} in total', '问题': 'Questions', '题': 'item', '第 {0} 轮': 'Round {0}', '第 {0} 轮 · {1}': 'Round {0} · {1}', '没有保存：{0}': 'Not saved: {0}', '标题不能为空': 'the title is empty', '标题': 'Title', '标题{0}': 'Title{0}',
    '{0} 和 {1}': '{1} and {0}', '首页': 'Home', '任务': 'Tasks', '{0} 天': '{0} days', '条': '', '改{0}': 'Edit {0}', '没有。': 'No.', '用时 {0} · 费用 {1}': 'Time {0} · cost {1}' });
  const el = { type: 'b' };
  const same = (got, want) => { if (JSON.stringify(got) !== JSON.stringify(want)) { console.error('翻得不对：', got, '应该是', want); process.exitCode = 1; } };
  same(tr('问题'), 'Questions');
  same(tr(' 问题 '), ' Questions ');
  same(tr('第 3 轮'), 'Round 3');
  same(tr('没有保存：标题不能为空'), 'Not saved: the title is empty');  // 填进去的也要翻
  same(tr('首页 › 任务'), 'Home › Tasks');
  same(tr('没见过的一句'), '没见过的一句');                                // 没有的照样显示，不能空着
  same(tr('杯子 天'), '杯子 天');                                          // 固定的字少，填的又是不认识的中文，不猜
  same(tr('杯子 天', true), '杯子 days');                                  // 悬停提示里认得多少换多少
  same(tr('问题 5，任务 6'), 'Questions 5, Tasks 6');
  same(tr('问题，杯子'), '问题，杯子');
  same(trChildren(['第 ', 2, ' ', '轮']), ['Round ', 2, '']);
  same(trChildren(['没有保存：', '标题']), ['Not saved: ', 'Title', '']);
  same(tr('A，B'), 'A，B'.replace('，', ', '));
  same(trChildren(['共 ', 5, ' 条']), ['', 5, ' in total']);
  same(trChildren([el, ' 和 ', '问题']), ['', 'Questions', ' and ', el, '']); // 顺序可以换，标签还是那个标签
  same(trChildren(['用时 ', 2, ' ', '· 费用 ', 3]), ['Time ', 2, ' · cost ', 3, '']);
  same(trChildren(['改', '没见过']), ['Edit ', '没见过', '']);
  same(trChildren(['没有。', '问题']), ['No.', ' Questions']);
  same(trChildren(['没见过', el]), ['没见过', el]);
  // 选项没写 value 时，选中的值得是原来的中文，不能跟着变成英文
  const run = ts.transpileModule(fs.readFileSync(path.join(SRC, 'i18n', 'jsx-runtime.ts'), 'utf8'), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
  const r = { exports: {} };
  const seen = (type, props) => ({ type, props });
  new Function('exports', 'module', 'require', run)(r.exports, r, (x) => (x === './index' ? m.exports : { jsx: seen, jsxs: seen }));
  same(r.exports.jsx('option', { children: '任务' }).props, { children: 'Tasks', value: '任务' });
  same(r.exports.jsx('option', { value: '', children: '任务' }).props, { value: '', children: 'Tasks' });
  same(r.exports.jsx('p', { translate: 'no', children: '任务' }).props, { translate: 'no', children: '任务' });
  if (lack.length) { console.error('有句子没有英文：npm run i18n 看是哪些，补进 src/i18n/en.json'); process.exitCode = 1; }
}
