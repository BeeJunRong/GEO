import { useEffect, useRef, useState } from 'react';
import { api, fmtTime, isWeb, questionText, type AnswerDetail, type AnswerPage, type AnswerRow, type AnswerShow } from '../api';
import type { Focus } from '../App';
import { Drawer, Seg, errText } from '../components/ui';

const CATEGORY: Record<string, [string, string]> = {
  first: ['首选推荐', 'badge-green'], recommend: ['推荐', 'badge-green'], backup: ['当备选', 'badge-blue'],
  neutral: ['只是提到', 'badge-gray'], negative: ['说我们不好', 'badge-red'],
};
export const CITED: Record<AnswerRow['citation_state'], string> = { cited: '有引用', none: '无引用', unsupported: '渠道不提供正文引用', missing: '未取得引用信息' };
const SHOW: [AnswerShow, string][] = [['all', '全部'], ['hit', '提到我们'], ['miss', '没提到'], ['bad', '说我们不好'], ['wrong', '说错了']];
const VERDICT: Record<string, [string, string]> = {
  supported: ['说得对', 'badge-green'], contradicted: ['说错了', 'badge-red'], unverified: ['查不到依据', 'badge-gray'],
};

function Tags({ a }: { a: AnswerRow }) {
  const cat = a.category ? CATEGORY[a.category] : null;
  return <>
    {!a.hit ? <span className="badge badge-gray">没提到我们</span> : cat ? <span className={`badge ${cat[1]}`}>{cat[0]}</span> : <span className="badge badge-blue">提到我们</span>}
    <span className="badge badge-gray">{{searched: '已搜索', not_searched: '未搜索', unknown: '搜索状态未知'}[a.search_state]}</span>
    <span className="badge badge-gray">{CITED[a.citation_state]}</span>
    {a.rank && <span className="badge badge-blue">第 {a.rank} 个说到</span>}
    {a.wrong > 0 && <span className="badge badge-red">说错 {a.wrong} 处</span>}
    {!a.scored && <span className="badge badge-amber">还没打分</span>}
    {a.branded && <span className="badge badge-gray">题目带品牌名</span>}
  </>;
}

/** 把要标的位置套上颜色。后端给的位置不重叠，按先后排好了；位置按字符算，和 Python 一致。 */
function Marked({ text, marks }: { text: string; marks: AnswerDetail['marks'] }) {
  const chars = Array.from(text);
  const cut = (a: number, b?: number) => chars.slice(a, b).join('');
  return <div className="ans-text" translate="no">
    {marks.map((m, i) => <span key={m.start} translate="no">{cut(i ? marks[i - 1].end : 0, m.start)}<mark translate="no" className={m.kind} title={m.name || undefined}>{cut(m.start, m.end)}</mark></span>)}
    {cut(marks.length ? marks[marks.length - 1].end : 0)}
  </div>;
}

export function Detail({ id, onClose }: { id: string; onClose: () => void }) {
  const [d, setD] = useState<AnswerDetail | null>(null);
  const [err, setErr] = useState('');
  useEffect(() => { api.answer(id).then(setD).catch((e) => setErr(errText(e))); }, [id]);
  if (!d) return <Drawer title="回答" onClose={onClose}>{err ? <div className="error">{err}</div> : <div className="muted">正在读取…</div>}</Drawer>;
  return (
    <Drawer title={questionText(d.question_id, d.question)} onClose={onClose}>
      <p className="muted">{d.platform_label}，第 {d.round} 轮第 {d.repeat_idx} 次{d.collected_at && `，${fmtTime(d.collected_at)}`}{d.manual && '，人工录入'}</p>
      <div className="ans-tags"><Tags a={d} /></div>
      <Marked text={d.text} marks={d.marks} />
      <div className="ans-key muted"><mark className="own">我们</mark><mark className="rival">竞品</mark><mark className="wrong">说错的</mark></div>
      {d.score && <>
        <h3>这条的分是怎么来的</h3>
        <table><thead><tr><th>看什么</th><th>得分</th><th>占多少</th><th>依据</th></tr></thead><tbody>
          {d.score.parts.map((p) => <tr key={p.key}><td>{p.label}</td>
            <td>{p.score == null ? '没算' : Math.round(p.score * 100)}</td><td>{!p.weight ? '—' : `${Math.round(p.weight * 100)}%`}</td>
            <td className="muted">{p.score != null && p.weight === 0 ? '这类问题不拿它算分。' : ''}{p.why || (p.key === 'acc' ? '没有能核对的说法，这一项不算' : '没有测到，这一项不算')}</td></tr>)}
          <tr><td><b>合计</b></td><td><b>{d.score.total == null ? '没算' : Math.round(d.score.total * 100)}</b></td><td /><td className="muted">{d.score.total == null ? '这类问题最看重的那一项没有测到，不出分。' : '没算的项去掉，剩下的按比例重新分配。'}规则版本 {d.score.rule_version}</td></tr>
        </tbody></table>
      </>}
      {d.claims.length > 0 && <>
        <h3>说到我们的话，对不对</h3>
        <ul className="ans-claims">{d.claims.map((c, i) => <li key={i}><span className={`badge ${VERDICT[c.verdict]?.[1] ?? 'badge-gray'}`}>{VERDICT[c.verdict]?.[0] ?? '不算'}</span>
          <div>{c.claim}{c.basis && <div className="muted">依据：{c.basis}</div>}</div></li>)}</ul>
      </>}
      <h3>来源</h3>
      {d.sources == null ? <p className="muted">这条没有拿到来源信息，不等于没有引用。</p> : !d.urls.length ? <p className="muted">没有来源。</p>
        : <ol className="ans-urls">{d.urls.map((u) => <li key={u.url}>
          {isWeb(u.url) ? <a href={u.url} target="_blank" rel="noopener noreferrer">{u.site || u.url}</a> : u.url}
          {u.owner && <span className={`badge ${u.owner.kind === 'rival' ? 'badge-amber' : 'badge-green'}`}>{u.owner.name}</span>}</li>)}</ol>}
    </Drawer>
  );
}

/** 监测 › 回答：一条一条看 AI 的原话。 */
export default function Answers({ focus }: { focus: Focus | null }) {
  const [want, setWant] = useState({ platform: focus?.platform ?? '', round: focus?.round ?? 0, question_id: focus?.question_id ?? '', show: focus?.show ?? 'all' as AnswerShow, text: '', page: 1, matrix: true });
  const [typed, setTyped] = useState('');
  const [data, setData] = useState<AnswerPage | null>(null);
  const [err, setErr] = useState('');
  const [open, setOpen] = useState<string | null>(null);
  const asked = useRef(0);
  const [loading, setLoading] = useState(true);
  const set = (part: Partial<typeof want>) => setWant({ ...want, page: 1, ...part });
  useEffect(() => {
    const no = ++asked.current;  // 连着点几下时，只认最后一次的结果
    setLoading(true);
    setErr('');
    api.answers(want).then((d) => { if (no === asked.current) setData(d); }).catch((e) => { if (no === asked.current) setErr(errText(e)); }).finally(() => { if (no === asked.current) setLoading(false); });
  }, [want]);

  const head = <>
    <h1 className="page-title">AI 是怎么回答的？</h1>
    <div className="page-sub">一条一条看原话。点开能看到哪里提到我们、哪里说错了、引用了谁、分是怎么来的。</div>
    {err && <div className="error">{err}</div>}
  </>;
  if (!data) return <div>{head}{!err && <div className="empty">正在读取…</div>}</div>;
  if (!data.platform) return <div>{head}<div className="empty">还没有回答，先到「监测 › 采集」问一轮。</div></div>;
  const rounds = data.platforms.find((p) => p.platform === data.platform)!.rounds;
  return (
    <div>
      {head}
      {focus?.round && want.round === focus.round && !loading && (data.round !== focus.round || data.platform !== focus.platform) &&
        <p role="status">原平台或轮次已不可用，当前显示的是筛选栏中的回答。</p>}
      <form className="toolbar" onSubmit={(e) => { e.preventDefault(); set({ text: typed.trim() }); }}>
        <select aria-label="哪家 AI" value={data.platform} onChange={(e) => set({ platform: e.target.value, round: 0 })}>
          {data.platforms.map((p) => <option key={p.platform} value={p.platform}>{p.label}</option>)}</select>
        <select aria-label="第几轮" value={data.round ?? 0} onChange={(e) => set({ round: Number(e.target.value) })}>
          {rounds.map((r) => <option key={r} value={r}>第 {r} 轮</option>)}</select>
        <select aria-label="哪个问题" value={want.question_id} onChange={(e) => set({ question_id: e.target.value })} className="grow">
          <option value="">全部问题</option>
          {data.questions.map((q) => <option key={q.question_id} value={q.question_id}>{questionText(q.question_id, q.text)}</option>)}</select>
        <input type="search" placeholder="在回答里找字" value={typed} onChange={(e) => { setTyped(e.target.value); if (!e.target.value) set({ text: '' }); }} />
        <button className="btn">找</button>
      </form>
      <div className="matrix-tools">
        <Seg label="浏览方式" value={want.matrix ? 'matrix' : 'list'} options={[[ 'matrix', '采样矩阵' ], [ 'list', '原文列表' ]]} onChange={(v) => set({ matrix: v === 'matrix' })} />
        <button className="btn" onClick={() => { setTyped(''); set({ show: 'all', text: '', question_id: '' }); }}>清除筛选</button>
      </div>
      {loading ? <div className="empty" role="status">正在读取…</div> : err ? <button className="btn" onClick={() => setWant({ ...want })}>重新加载</button> : <>
      <Seg label="只看哪些" value={want.show} onChange={(show) => set({ show })} options={SHOW.map(([k, name]) => [k, <>{name} <small>{data.counts[k]}</small></>])} />
      {!data.items.length && <div className="empty">没有符合的回答</div>}
      {want.matrix ? <SampleMatrix items={data.items} open={setOpen} /> : <ul className="ans-list">
        {data.items.map((a) => (
          <li key={a.snapshot_id}><button className="card" onClick={() => setOpen(a.snapshot_id)}>
            <strong>{questionText(a.question_id, a.question)}</strong>
            <span>{a.snippet}</span>
            <span className="ans-tags"><Tags a={a} />
              {a.rivals.length > 0 && <small className="muted">还提到 {a.rivals.join('、')}</small>}
              <small className="muted">第 {a.repeat_idx} 次{a.sources ? `，${a.sources} 个来源` : ''}</small></span>
          </button></li>
        ))}
      </ul>}
      {data.pages > 1 && <div className="toolbar" style={{ justifyContent: 'center' }}>
        <button className="btn" disabled={data.page < 2} onClick={() => set({ page: data.page - 1 })}>上一页</button>
        <span className="muted">{data.page} / {data.pages}</span>
        <button className="btn" disabled={data.page >= data.pages} onClick={() => set({ page: data.page + 1 })}>下一页</button>
      </div>}
      </>}
      {open && <Detail id={open} onClose={() => setOpen(null)} />}
    </div>
  );
}

function SampleMatrix({ items, open }: { items: AnswerRow[]; open: (id: string) => void }) {
  const grouped = new Map<string, AnswerRow[]>();
  for (const item of items) {
    const group = grouped.get(item.question_id) ?? [];
    group.push(item);
    grouped.set(item.question_id, group);
  }
  if (!items.length) return null;
  return <section className="card samples">
    <h2>同一道题，每次回答都一样吗？</h2>
    <p className="muted">仅显示本轮符合筛选的回答。序号沿用原始采样次序，未列出不代表未提及。点开核对原文和引用。</p>
    {Array.from(grouped, ([id, rows]) => {
      const hits = rows.filter(a => a.hit).length;
      const mixed = hits > 0 && hits < rows.length;
      return <div className="sample-row" key={id}>
        <div><strong>{questionText(id, rows[0].question)}</strong>
          <div className="muted">提及 {hits}/{rows.length}{rows[0].branded && ' · 带品牌名'}{mixed && ' · 提及结果不一致'}</div>
        </div>
        <div className="sample-cells">{rows.map(a => {
          const label = a.wrong ? '有误' : a.hit ? '提到' : '未提';
          return <button key={a.snapshot_id} className={'sample-cell ' + (a.wrong ? 'issue' : a.hit ? 'yes' : '')}
            aria-label={questionText(id, a.question) + ' 第' + a.repeat_idx + '次 ' + label + ' ' + CITED[a.citation_state]}
            title={CITED[a.citation_state] + ' · ' + a.snippet} onClick={() => open(a.snapshot_id)}>
            第{a.repeat_idx}次 · {label}{a.citation_state === 'cited' && ' ↗'}
          </button>;
        })}</div>
      </div>;
    })}
  </section>;
}
