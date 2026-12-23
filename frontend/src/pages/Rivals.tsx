import { useEffect, useState } from 'react';
import { api, questionText, type Rival, type RivalsData } from '../api';
import type { Focus, PageKey } from '../App';
import { Drawer, Meter, Seg, errText } from '../components/ui';

const list = (s: string) => s.split(/[,，、\s]+/).filter(Boolean);
const TOP = 15;

/** 改名单。写错的后端会说明是哪一条。 */
function Edit({ data, onClose, onSaved }: { data: RivalsData; onClose: () => void; onSaved: () => void }) {
  const row = (r: Rival) => ({ name: r.name, aliases: r.aliases.join('、'), domains: r.domains.join('、') });
  const [domains, setDomains] = useState(data.domains.join('、'));
  const [rows, setRows] = useState(data.rivals.length ? data.rivals.map(row) : [{ name: '', aliases: '', domains: '' }]);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const set = (i: number, part: Partial<(typeof rows)[number]>) => setRows(rows.map((r, j) => (j === i ? { ...r, ...part } : r)));
  const add = (name = '') => setRows([...rows.filter((r) => r.name || !name), { name, aliases: '', domains: '' }]);
  const save = async (e: React.FormEvent) => {
    e.preventDefault(); setBusy(true); setErr('');
    const rivals = rows.filter((r) => r.name.trim()).map((r) => ({ name: r.name, aliases: list(r.aliases), domains: list(r.domains) }));
    try { await api.saveRivals(list(domains), rivals); onSaved(); } catch (x) { setErr(errText(x)); setBusy(false); }
  };
  const more = data.suggestions.filter((s) => !rows.some((r) => [r.name, ...list(r.aliases)].includes(s.name)));
  return (
    <Drawer title="竞品名单" onClose={onClose}>
      <form onSubmit={save} className="riv-form">
        <label>我们的官网域名<input placeholder="例如 example.com，多个用、分隔" value={domains} onChange={(e) => setDomains(e.target.value)} /></label>
        <h3>竞品</h3>
        {rows.map((r, i) => <div key={i} className="riv-row">
          <input aria-label="名称" placeholder="名称" value={r.name} onChange={(e) => set(i, { name: e.target.value })} />
          <input aria-label="别的写法" placeholder="别的写法，如英文名" value={r.aliases} onChange={(e) => set(i, { aliases: e.target.value })} />
          <input aria-label="官网域名" placeholder="官网域名" value={r.domains} onChange={(e) => set(i, { domains: e.target.value })} />
          <button type="button" className="btn" aria-label={`去掉 ${r.name || '这一行'}`} onClick={() => setRows(rows.filter((_, j) => j !== i))}>去掉</button>
        </div>)}
        <button type="button" className="btn" onClick={() => add()}>加一家</button>
        {more.length > 0 && <>
          <h3>AI 回答里常出现的</h3>
          <p className="muted">点一下加进名单。有的可能是产品型号或我们自己的别名，加之前看一眼。</p>
          <div className="riv-more">{more.map((s) => <button type="button" key={s.name} className="btn" onClick={() => add(s.name)}>＋ {s.name} <small className="muted">{s.times} 次</small></button>)}</div>
        </>}
        <p className="muted">名单只用来数次数和认网站，不影响打分。</p>
        {err && <div className="error">{err}</div>}
        <button className="btn btn-primary" disabled={busy}>保存</button>
      </form>
    </Drawer>
  );
}

/** 分析 › 竞品：同样的问题，AI 提到我们几次、提到他们几次。 */
export default function Rivals({ role, onNavigate }: { role: string; onNavigate: (page: PageKey, focus?: Focus) => void }) {
  const [data, setData] = useState<RivalsData | null>(null);
  const [platform, setPlatform] = useState('');
  const [editing, setEditing] = useState(false);
  const [all, setAll] = useState(false);
  const [err, setErr] = useState('');
  const canEdit = role === 'admin' || role === 'operator';
  const load = () => { api.rivals().then(setData).catch((e) => setErr(errText(e))); };
  useEffect(load, []);
  const head = <>
    <h1 className="page-title">同样的问题，AI 选了谁？</h1>
    <div className="page-sub">直接在 AI 的原话里数名字。没提到我们的回答，也能看出来提到了谁。</div>
    {err && <div className="error">{err}</div>}
  </>;
  if (!data) return <div>{head}{!err && <div className="empty">正在读取…</div>}</div>;
  const modal = editing && <Edit data={data} onClose={() => setEditing(false)} onSaved={() => { setEditing(false); load(); }} />;
  const edit = canEdit && <button className="btn btn-primary" onClick={() => setEditing(true)}>{data.rivals.length ? '改名单' : '填竞品名单'}</button>;
  if (!data.rivals.length) return <div>{head}<div className="empty">还没有竞品名单。{data.suggestions.length > 0 && `AI 回答里常出现 ${data.suggestions.slice(0, 5).map((s) => s.name).join('、')}。`}{!canEdit && '请运营或管理员来填。'}<div style={{ marginTop: 14 }}>{edit}</div></div>{modal}</div>;

  const now = data.platforms.find((p) => p.platform === platform) ?? data.platforms[0];
  const brands = [['', data.brand] as const, ...data.rivals.map((r) => [r.name, r.name] as const)];
  const rank = now ? [...brands].sort((a, b) => (now.hits[b[0]] ?? 0) - (now.hits[a[0]] ?? 0)) : [];
  const lose = data.questions.filter((q) => data.rivals.some((r) => (q.hits[r.name] ?? 0) > (q.hits[''] ?? 0)));
  return (
    <div>
      {head}
      <div className="toolbar left">
        {data.platforms.length > 1 && now && <Seg label="哪家 AI" value={now.platform} onChange={setPlatform} options={data.platforms.map((p) => [p.platform, p.label])} />}
        <span style={{ marginLeft: 'auto' }}>{edit}</span>
      </div>
      {!now ? <div className="empty">还没有采完的一轮，先到「监测 › 采集」问一轮。</div> : <>
        <section className="dash-card">
          <header><div><h2>谁被提到得多</h2><p className="muted">{now.label}第 {now.round} 轮，题目没写品牌名的 {now.asked} 条回答</p></div></header>
          <table className="riv-table"><thead><tr><th>品牌</th><th>提到它的回答</th><th>名单里第一个说到它</th></tr></thead><tbody>
            {rank.map(([key, name]) => <tr key={name} className={key ? '' : 'me'}><td>{name}{!key && <span className="badge badge-blue">我们</span>}</td>
              <td><Meter rate={{ k: now.hits[key] ?? 0, n: now.asked }} color={key ? 'var(--muted)' : 'var(--accent)'} /></td>
              <td>{now.first[key] ?? 0} 条</td></tr>)}
          </tbody></table>
        </section>
        <section className="dash-card">
          <header><div><h2>输在哪些问题上</h2><p className="muted">各家 AI 最近一轮合起来，竞品被提到得比我们多的问题</p></div></header>
          {!lose.length ? <div className="muted">没有。这些问题里，没有哪家竞品比我们多。</div> : <div className="table-scroll"><table>
            <thead><tr><th>问题</th><th>回答</th>{brands.map(([, name]) => <th key={name}>{name}</th>)}<th /></tr></thead>
            <tbody>{lose.slice(0, all ? undefined : TOP).map((q) => <tr key={q.question_id}><td>{questionText(q.question_id, q.text)}</td><td>{q.asked}</td>
              {brands.map(([key, name]) => <td key={name}>{(q.hits[key] ?? 0) > (q.hits[''] ?? 0) ? <b>{q.hits[key]}</b> : q.hits[key] ?? 0}</td>)}
              <td><button className="btn" onClick={() => onNavigate('answers', { question_id: q.question_id })}>看原话</button></td></tr>)}</tbody></table></div>}
          {lose.length > TOP && <button className="btn" style={{ marginTop: 12 }} onClick={() => setAll(!all)}>{all ? '收起' : `显示全部 ${lose.length} 个`}</button>}
        </section>
      </>}
      {modal}
    </div>
  );
}
