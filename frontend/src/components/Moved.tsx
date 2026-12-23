import { useState } from 'react';
import { MENU, PAGE_LABEL, tabsOf, type PageKey } from '../App';

// 换菜单后的头几周，在首页告诉老用户原来的页面去哪了。过了日子或点了知道了就不再出现。
const UNTIL = '2027-01-20';
const KEY = 'geo-menu-moved';
const OLD: [string, PageKey][] = [
  ['问句集', 'questions'], ['评测运行', 'runs'], ['报表', 'reports'], ['矛盾复核', 'verify'], ['打分抽检', 'inspection'], ['评测集', 'goldset'], ['考试成绩', 'goldruns'],
  ['缺口诊断', 'diagnose'], ['去哪发', 'where'], ['内容生成', 'content'], ['发布', 'publish'], ['评论', 'replies'], ['官网部署', 'deploy'], ['复测对比', 'retest'], ['知识库', 'facts'],
];

export default function Moved({ role, onNavigate }: { role: string; onNavigate: (p: PageKey) => void }) {
  const [gone, setGone] = useState(() => localStorage.getItem(KEY) === '1' || new Date().toISOString().slice(0, 10) > UNTIL);
  if (gone || role === 'client') return null;
  const rows = OLD.flatMap(([was, page]) => {
    const menu = MENU.find((m) => tabsOf(m, role).includes(page));
    return menu ? [[was, page, `${menu.label} › ${PAGE_LABEL[page]}`] as const] : [];
  });
  return (
    <section className="dash-card moved">
      <header><div><h2>菜单换过了，原来的页面都还在</h2><p className="muted">点一下就能过去</p></div>
        <button className="btn" onClick={() => { localStorage.setItem(KEY, '1'); setGone(true); }}>知道了</button></header>
      <ul>{rows.map(([was, page, now]) => <li key={page}><button onClick={() => onNavigate(page)}><span className="muted">{was}</span> → {now}</button></li>)}</ul>
    </section>
  );
}
