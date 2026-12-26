import { useRef, useState } from 'react';
import { api, type AssistantReply } from '../api';
import { MENU, PAGE_LABEL, type PageKey } from '../App';
import { fill, tr } from '../i18n';
import { Drawer, errText } from './ui';

const TRY = ['最近一轮提到我们多少次？', '还有几篇稿没审？', '哪些旧文章的资料过期了？', '今天该做什么？'];
interface Turn { q: string; a?: AssistantReply; err?: string }

const path = (page: PageKey) => `${tr(MENU.find((m) => m.pages.includes(page))!.label)} › ${tr(PAGE_LABEL[page])}`;

function Answer({ a, go }: { a: AssistantReply; go: (p: PageKey) => void }) {
  const Go = ({ page }: { page: PageKey }) => <button className="link" onClick={() => go(page)}>去「{path(page)}」</button>;
  const nothing = !a.found.length && !a.how.length;
  return <>
    {a.only_looks && <p>我只能查，不能替你审核、发布、修改或删除。{a.how.length > 0 && '要做的话在这里：'}</p>}
    {a.how.map((h) => <p key={h.page}>{tr(h.text)} <Go page={h.page} /></p>)}
    {a.said && <p translate="no" className="draft-text">{a.said}</p>}
    {a.found.map((f) => (
      <div key={f.key} className="ask-found"><div className="ask-from"><b>{f.label}</b><Go page={f.page} /></div>
        <ul>{f.lines.map((l, i) => <li key={i}>{fill(tr(l.text), l.args.map((x) => tr(x)))}</li>)}</ul></div>))}
    {a.hidden.length > 0 && <p>你的账号看不了：{a.hidden.map((x) => tr(x)).join('、')}。</p>}
    {nothing && !a.hidden.length && !a.only_looks && <p>没听懂要查什么。能查的有：{a.can.map((x) => tr(x)).join('、')}。</p>}
  </>;
}

/** 右上角的「问一问」。只查数据，不替人做事；问过的不保存，关掉就没了。docs/32 §2。 */
export default function Assistant({ go }: { go: (p: PageKey) => void }) {
  const [open, setOpen] = useState(false);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  const ask = async (q: string) => {
    if (!q.trim() || busy) return;
    setText(''); setBusy(true); setTurns((t) => [...t, { q }]);
    const put = (more: Partial<Turn>) => setTurns((t) => [...t.slice(0, -1), { q, ...more }]);
    try { put({ a: await api.askAssistant(q.trim()) }); } catch (e) { put({ err: errText(e) }); }
    setBusy(false);
    setTimeout(() => end.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }), 50);
  };
  return <>
    <button className="snav-ask" onClick={() => setOpen(true)}>问一问</button>
    {open && <Drawer title="问一问" onClose={() => setOpen(false)}>
      <p className="muted">用一句话问这个品牌的数据，或者问某件事在哪里做。只能查，不能改。</p>
      {!turns.length && <div className="ask-try">{TRY.map((q) => <button key={q} className="btn" onClick={() => ask(tr(q))}>{q}</button>)}</div>}
      <div className="ask-log" aria-live="polite">{turns.map((t, i) => (
        <div key={i}><div className="ask-q" translate="no">{t.q}</div>
          <div className="ask-a">{t.err ? <div className="error">{t.err}</div> : t.a ? <Answer a={t.a} go={(p) => { setOpen(false); go(p); }} /> : <span className="muted">正在查…</span>}</div></div>))}
        <div ref={end} /></div>
      <form className="ask-form" onSubmit={(e) => { e.preventDefault(); ask(text); }}>
        <input autoFocus maxLength={300} aria-label="想问什么" placeholder="例如：竞品被提到多少次？" value={text} onChange={(e) => setText(e.target.value)} />
        <button className="btn btn-primary" disabled={busy || !text.trim()}>问</button></form>
    </Drawer>}
  </>;
}
