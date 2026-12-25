import { useState } from 'react';
import type { SiteMove, SourceChange } from '../api';
import { Detail } from '../pages/Answers';

/** 两轮引用的网站有什么变化。点一条能看到那条回答的原文。 */
export default function SourceMoves({ s, rounds }: { s: SourceChange; rounds: [number, number] }) {
  const [id, setId] = useState('');
  const did = s.kind === 'searched' ? '搜到' : '引用';
  const lists: [string, string, SiteMove[]][] = [
    ['新增', `第 ${rounds[0]} 轮没有${did}，第 ${rounds[1]} 轮有`, s.added], ['消失', `第 ${rounds[0]} 轮有${did}，第 ${rounds[1]} 轮没有`, s.gone],
    ['持续出现', '两轮都有', s.kept], ['拿不准', '另一轮有回答没拿到来源信息，不能说新增或消失', s.unsure]];
  const lost = s.base.asked - s.base.known + s.cur.asked - s.cur.known;
  if (id) return <Detail id={id} onClose={() => setId('')} />;
  return <>
    <p className="muted">{s.kind === 'searched' ? '这个平台只给出搜到的网页，不等于回答引用了。' : '这里是回答里引用的网页。'}
      {lost > 0 && `两轮共有 ${lost} 条回答没拿到来源信息。`}</p>
    <div className="moves">{lists.map(([name, hint, rows]) => <section key={name} className="note-box">
      <b>{name} <small className="muted">{rows.length} 个网站</small></b><div className="muted">{hint}</div>
      {rows.slice(0, 20).map((r) => <div key={r.site} className="move"><span>{r.site}</span>
        {([[rounds[0], r.base], [rounds[1], r.cur]] as const).map(([no, ids]) => ids.length > 0 &&
          <button key={no} className="btn" onClick={() => setId(ids[0])}>第 {no} 轮 {ids.length} 条</button>)}</div>)}
      {rows.length > 20 && <div className="muted">还有 {rows.length - 20} 个没有列出</div>}
    </section>)}</div>
  </>;
}
