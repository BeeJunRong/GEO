import { useEffect, useRef, useState } from 'react';
import { api, FACT_TYPE, fmtTime, getUser, type Agreement, type GoldAnswer, type GoldItem, type GoldProgress } from '../api';
import { selectedSpan, type Span } from '../span';

const RECOMMEND: Record<string, string> = { recommend: '推荐', mentioned_only: '只提到', negative: '负面' };
const VERDICT: Record<string, string> = { supported: '支持', contradicted: '矛盾', unverified: '查不到' };
const ERROR_TYPE: Record<string, string> = {
  factual: '事实错误：数值、成分等和事实库不符', outdated: '过时：以前对，现在变了',
  confusion: '张冠李戴：把别家的说成本品牌的', overclaim: '夸大功效',
  bad_comparison: '不当比较', fabricated: '编造：说了不存在的产品或数据',
};
const WHY: Record<string, string> = {
  skipped: '这题你之前跳过了，再看一次。',
  facts_ready: '事实库已经固定好了，请把这题连同事实说法重新标完。',
  facts_changed: '这题引用的事实改过了，请按现在的事实库重新标。',
  guideline_changed: '标注规则改过了，请按新规则重新标。',
};
const POINTS: [string, string][] = [
  ['mention', '提到品牌'], ['recommend', '推荐'], ['rank', '第几个出现'], ['fact_extract', '找出说法'], ['fact_verdict', '判断说法'],
];

/** 回答原文。选中文字会通过 onPick 交出去；已加的说法标成底色。方框里不能加任何别的文字。 */
function AnswerText({ text, claims, onPick }: { text: string; claims: Span[]; onPick?: (s: Span) => void }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!onPick) return;
    const onChange = () => { const s = box.current && selectedSpan(box.current); if (s) onPick(s); };
    document.addEventListener('selectionchange', onChange);
    return () => document.removeEventListener('selectionchange', onChange);
  }, [onPick]);
  const chars = Array.from(text);
  const cuts = [...new Set([0, chars.length, ...claims.flatMap((c) => [c.start, c.end])])].sort((a, b) => a - b);
  return (
    <div className="gold-answer" ref={box}>
      {cuts.slice(0, -1).map((a, i) => {
        const part = chars.slice(a, cuts[i + 1]).join('');
        return claims.some((c) => c.start <= a && cuts[i + 1] <= c.end) ? <mark key={a} translate="no">{part}</mark> : <span key={a} translate="no">{part}</span>;
      })}
    </div>
  );
}

function Choice<T extends string>({ name, value, options, onChange }: {
  name: string; value: T | ''; options: Record<string, string>; onChange: (v: T) => void;
}) {
  return (
    <span className="gold-choice">
      {Object.entries(options).map(([k, label]) => (
        <label key={k}><input type="radio" name={name} checked={value === k} onChange={() => onChange(k as T)} />{label}</label>
      ))}
    </span>
  );
}

interface Claim extends Span { verdict: string; error_type: string; fact_id: string; time_sensitive: boolean }

/** 一题的标注单。final 表示看过别人的答案、商量后再定。 */
function Sheet({ item, final, onDone }: { item: GoldItem; final?: boolean; onDone: (msg: string) => void }) {
  const [mentioned, setMentioned] = useState<'yes' | 'no' | ''>('');
  const [recommend, setRecommend] = useState('');
  const [rank, setRank] = useState('');
  const [onlyOne, setOnlyOne] = useState(false);
  const [claims, setClaims] = useState<Claim[]>([]);
  const [noClaims, setNoClaims] = useState(false);
  const [note, setNote] = useState('');
  const [picked, setPicked] = useState<Span | null>(null);
  const [filter, setFilter] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');

  const facts = item.facts;
  const yes = mentioned === 'yes';
  const markClaims = yes && facts !== null;
  const setClaim = (i: number, c: Partial<Claim>) => setClaims((cs) => cs.map((x, j) => (j === i ? { ...x, ...c } : x)));
  const addClaim = () => {
    if (!picked) return;
    setClaims((cs) => [...cs, { ...picked, verdict: '', error_type: '', fact_id: '', time_sensitive: false }]);
    setNoClaims(false); setPicked(null); window.getSelection()?.removeAllRanges();
  };

  const missing: string[] = [];
  if (!mentioned) missing.push('有没有提到品牌');
  if (yes) {
    if (!recommend) missing.push('推荐情况');
    if (!onlyOne && !/^[1-9]\d*$/.test(rank)) missing.push('第几个出现');
  }
  if (markClaims) {
    if (!claims.length && !noClaims) missing.push('事实说法（没有就勾上“没有”）');
    claims.forEach((c, i) => {
      if (!c.verdict) missing.push(`说法 ${i + 1} 的判断`);
      else if (c.verdict !== 'unverified' && !c.fact_id) missing.push(`说法 ${i + 1} 的依据`);
      if (c.verdict === 'contradicted' && !c.error_type) missing.push(`说法 ${i + 1} 错在哪里`);
    });
  }

  const send = async (skipped: boolean) => {
    const answer: GoldAnswer | null = skipped ? null : {
      mentioned: yes, recommend: yes ? recommend : null, rank: yes && !onlyOne ? Number(rank) : null,
      facts: !yes ? [] : facts === null ? null : claims.map((c) => ({
        ...c, fact_id: c.verdict === 'unverified' ? null : c.fact_id, error_type: c.verdict === 'contradicted' ? c.error_type : null,
      })),
    };
    setBusy(true); setErr('');
    try { await api.goldSave({ item_id: item.item_id, answer, skipped, note }); onDone(skipped ? '已跳过，最后会再出现' : '已保存'); }
    catch (e) { setErr((e as Error).message); setBusy(false); }
  };

  const shown = (facts || []).filter((f) => f.fact.includes(filter.trim()));
  const m = item.brand_match;
  return (
    <>
      <div className="gold-split">
        <div className="card">
          <div className="gold-q">问题：{item.question}</div>
          <div className="muted gold-tip">
            品牌：{item.brand}。这些写法都算提到：{[...m.names, ...m.aliases].join('、')}
            {m.exclude.length > 0 && <>；这些不算：{m.exclude.join('、')}</>}
          </div>
          <AnswerText text={item.answer} claims={yes ? claims : []} onPick={setPicked} />
          {facts && (
            <details className="gold-facts">
              <summary>事实库（{facts.length} 条）</summary>
              <input placeholder="输入几个字查找" value={filter} onChange={(e) => setFilter(e.target.value)} />
              <ul>{shown.map((f) => (
                <li key={f.fact_id}>{f.fact} <span className="muted">{FACT_TYPE[f.fact_type] || f.fact_type}{f.product_list_complete && '，完整的产品清单'}</span></li>
              ))}</ul>
              {!shown.length && <div className="muted">没有找到</div>}
            </details>
          )}
        </div>

        <div className="card gold-form">
          <div className="gold-field"><b>提到品牌了吗？</b>
            <Choice name="mentioned" value={mentioned} options={{ yes: '是', no: '否' }} onChange={setMentioned} /></div>
          {yes && (
            <>
              <div className="gold-field"><b>推荐了吗？</b>
                <Choice name="recommend" value={recommend} options={RECOMMEND} onChange={setRecommend} /></div>
              <div className="gold-field"><b>在所有品牌里第几个出现？</b>
                <span className="gold-choice">
                  <input className="gold-rank" type="number" min={1} aria-label="第几个出现" value={onlyOne ? '' : rank} disabled={onlyOne}
                         onChange={(e) => setRank(e.target.value)} />
                  <label><input type="checkbox" checked={onlyOne} onChange={(e) => setOnlyOne(e.target.checked)} />只提到这一个品牌</label>
                </span></div>
            </>
          )}
          {yes && facts === null && <div className="muted">事实库还没有固定版本，先标上面三项。固定之后，这题会再出现一次。</div>}
          {markClaims && (
            <div className="gold-field"><b>关于这个品牌的事实说法</b>
              <div className="muted gold-tip">在左边的回答里选中一段文字，再点下面的按钮。每条只含一个意思。</div>
              <div className="gold-picked">
                {picked && <span>选中了“{picked.span}”</span>}
                <button className="btn" disabled={!picked} onClick={addClaim}>加为一条说法</button>
              </div>
              {!claims.length && (
                <label className="gold-choice"><input type="checkbox" checked={noClaims} onChange={(e) => setNoClaims(e.target.checked)} />没有关于这个品牌的事实说法</label>
              )}
              {claims.map((c, i) => (
                <div key={i} className="gold-claim">
                  <div className="gold-claim-head"><span>{i + 1}. “{c.span}”</span>
                    <button className="src-toggle" onClick={() => setClaims((cs) => cs.filter((_, j) => j !== i))}>删掉</button></div>
                  <Choice name={`verdict-${i}`} value={c.verdict} options={VERDICT} onChange={(v) => setClaim(i, { verdict: v })} />
                  {(c.verdict === 'supported' || c.verdict === 'contradicted') && (
                    <select aria-label={`说法 ${i + 1} 的依据`} value={c.fact_id} onChange={(e) => setClaim(i, { fact_id: e.target.value })}>
                      <option value="">依据：选一条事实</option>
                      {facts!.map((f) => <option key={f.fact_id} value={f.fact_id}>{f.fact}</option>)}
                    </select>
                  )}
                  {c.verdict === 'contradicted' && (
                    <select aria-label={`说法 ${i + 1} 错在哪里`} value={c.error_type} onChange={(e) => setClaim(i, { error_type: e.target.value })}>
                      <option value="">错在哪里</option>
                      {Object.entries(ERROR_TYPE).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
                    </select>
                  )}
                  <label className="gold-choice"><input type="checkbox" checked={c.time_sensitive}
                    onChange={(e) => setClaim(i, { time_sensitive: e.target.checked })} />会过期的内容（价格、促销、库存）</label>
                </div>
              ))}
            </div>
          )}
          <div className="gold-field"><b>备注</b>
            <input className="gold-note" placeholder={final ? '商量的结果和理由' : '说不清的地方写在这里（可以不写）'} value={note} onChange={(e) => setNote(e.target.value)} /></div>
        </div>
      </div>
      {err && <div className="error">{err}</div>}
      <div className="gold-actions">
        {!final && <button className="btn" disabled={busy} onClick={() => send(true)}>拿不准，先跳过</button>}
        <span className="muted">{missing.length > 0 && `还差：${missing.join('、')}`}</span>
        <button className="btn btn-primary" disabled={busy || missing.length > 0} onClick={() => send(false)}>
          {final ? '保存商量后的答案' : '保存，下一条'}</button>
      </div>
    </>
  );
}

function Guide() {
  return (
    <details className="card gold-guide">
      <summary>怎么标</summary>
      <ul>
        <li><b>推荐：</b>说它好、放进推荐名单、作为首选或备选，都选“推荐”；只是说到，选“只提到”；说不好、劝人别买，选“负面”。</li>
        <li><b>第几个出现：</b>回答里出现的品牌按先后数，看本品牌排第几。</li>
        <li><b>事实说法：</b>能查证对错的话才标，例如成分、容量、年份、价格。观点、客套话、和本品牌无关的科普不标。</li>
        <li><b>支持：</b>事实库里有一致的内容。<b>矛盾：</b>事实库里有明确相反的内容。<b>查不到：</b>事实库没写，或者拿不准。</li>
        <li><b>说了不存在的产品：</b>事实库里有标明“完整的产品清单”时才标矛盾，否则标查不到。</li>
        <li><b>价格、促销、库存：</b>照样判断，再勾上“会过期的内容”，这类不计入主要分数。</li>
      </ul>
    </details>
  );
}

function AnswerView({ answer, facts }: { answer: GoldAnswer; facts: GoldItem['facts'] }) {
  if (!answer.mentioned) return <div>没提到品牌</div>;
  return (
    <div>
      <div>提到品牌 · {RECOMMEND[answer.recommend || '']} · {answer.rank ? `第 ${answer.rank} 个出现` : '只提到这一个品牌'}</div>
      {answer.facts === null && <div className="muted">事实说法还没标</div>}
      {answer.facts?.map((c, i) => (
        <div key={i} className="gold-claim">
          “{c.span}” → {VERDICT[c.verdict]}{c.time_sensitive && '（会过期）'}
          {c.error_type && <div className="muted">{ERROR_TYPE[c.error_type]}</div>}
          {c.fact_id && <div className="muted">依据：{facts?.find((f) => f.fact_id === c.fact_id)?.fact || '这条事实已不在现在的事实库里'}</div>}
        </div>
      ))}
    </div>
  );
}

const KIND: Record<string, string> = { repeat: '隔几天重标', final: '看过详情后定的', redo: '规则或事实改了，再标一次' };

function Detail({ id, onBack }: { id: string; onBack: () => void }) {
  const [data, setData] = useState<any>(null);
  const [redo, setRedo] = useState(false);
  const [err, setErr] = useState('');
  const load = (confirm = false) => { api.goldOpen(id, confirm).then(setData).catch((e) => setErr(e.message)); };
  useEffect(load, [id]);

  if (err) return <><div className="error">{err}</div><button className="btn" onClick={onBack}>返回</button></>;
  if (!data) return null;
  if (data.need_confirm) {
    return (
      <div className="card">
        <p>这题留着上线前考试用。看了详情，同一个问题的 {data.same_question} 道题以后就只能用来练习，需要补新题。</p>
        <button className="btn" onClick={onBack}>不看了</button>{' '}
        <button className="btn btn-primary" onClick={() => load(true)}>确定要看</button>
      </div>
    );
  }
  const item: GoldItem = data.item;
  if (redo) return <Sheet item={item} final onDone={() => { setRedo(false); load(); }} />;
  return (
    <>
      <div className="toolbar">
        <button className="btn" onClick={onBack}>返回</button>
        <button className="btn btn-primary" onClick={() => setRedo(true)}>重新定答案</button>
        {data.moved > 0 && <span className="muted">同一个问题的 {data.moved} 道题已转为练习用</span>}
      </div>
      <div className="gold-split">
        <div className="card">
          <div className="gold-q">问题：{item.question}</div>
          <AnswerText text={item.answer} claims={[]} />
        </div>
        <div>{data.labels.map((x: any) => (
          <div key={`${x.labeler.name}-${x.seq}`} className="card gold-label">
            <b>{x.labeler.type === 'ai' ? 'AI 标注' : '人工标注'}：{x.labeler.name}</b>{' '}
            <span className="muted">第 {x.seq} 次 · {fmtTime(x.at)}{KIND[x.kind] && ` · ${KIND[x.kind]}`}</span>
            {x.skipped ? <div className="muted">跳过了</div> : <AnswerView answer={x.answer} facts={item.facts} />}
            {x.note && <div className="muted">备注：{x.note}</div>}
          </div>
        ))}</div>
      </div>
    </>
  );
}

function ItemList() {
  const [rows, setRows] = useState<Awaited<ReturnType<typeof api.goldItems>>>([]);
  const [open, setOpen] = useState('');
  const [err, setErr] = useState('');
  useEffect(() => { if (!open) api.goldItems().then(setRows).catch((e) => setErr(e.message)); }, [open]);
  if (open) return <Detail id={open} onBack={() => setOpen('')} />;
  const isAdmin = getUser()?.role === 'admin';
  return (
    <>
      {err && <div className="error">{err}</div>}
      <p className="muted">自己标完的题才能看详情，免得受别人的答案影响。{isAdmin && '管理员可以直接看，但看过的题不会再给你标。'}</p>
      {rows.length === 0 ? <div className="empty">还没有题目。请管理员用导入工具放题进来。</div> : (
        <table>
          <thead><tr><th>问题</th><th>我的进度</th><th>提醒</th><th /></tr></thead>
          <tbody>{rows.map((r) => (
            <tr key={r.item_id}>
              <td>{r.question}</td>
              <td>{r.labelled ? '已标' : '没标'}</td>
              <td>
                {r.outdated && <span className="badge badge-amber" title="引用的事实改过，或者不再使用了">需要重看</span>}{' '}
                {r.differs && <span className="badge badge-amber" title="几个人标的答案不一样，请商量后重新定答案">人工答案不一致</span>}{' '}
                {r.needs_human && <span className="badge badge-amber" title="两个 AI 的答案不一样，还没有人标完">AI 不一致，等人来定</span>}
              </td>
              <td>{r.can_open && <button className="btn" onClick={() => setOpen(r.item_id)}>看详情</button>}</td>
            </tr>
          ))}</tbody>
        </table>
      )}
    </>
  );
}

function AgreementTab() {
  const [rows, setRows] = useState<Agreement[] | null>(null);
  const [err, setErr] = useState('');
  useEffect(() => { api.goldAgreement().then(setRows).catch((e) => setErr(e.message)); }, []);
  if (err) return <div className="error">{err}</div>;
  if (!rows) return null;
  const who = (x: { type: string; name: string }) => `${x.type === 'ai' ? 'AI ' : ''}${x.name}`;
  const low = rows.some((r) => r.kind === 'repeat' && POINTS.some(([k]) => r[k].rate !== null && r[k].rate < 0.8));
  return (
    <>
      <p className="muted">一致率是两次答案相同的比例。κ 去掉了碰巧相同的部分：1 是完全一致，0 和瞎猜差不多。看过别人答案后再定的不算在内。</p>
      {low && <div className="error">同一个人前后两次有超过两成不一样。请先把标注规则写清楚，再按新规则重标。这批标注现在拿去考试会被拦下，写了理由才能考。</div>}
      {rows.length === 0 ? <div className="empty">没有数据。要有人隔 7 天重标，或者有两个人（或两个模型）标过同一题，才能比。</div> : (
        <table>
          <thead><tr><th>谁和谁比</th><th>比了几题</th>{POINTS.map(([k, label]) => <th key={k}>{label}</th>)}</tr></thead>
          <tbody>{rows.map((r, i) => (
            <tr key={i}>
              <td>{r.kind === 'repeat' ? `${who(r.a)} 前后两次` : `${who(r.a)} 和 ${who(r.b)}`}</td>
              <td>{r.n}</td>
              {POINTS.map(([k]) => (
                <td key={k}>{r[k].rate === null ? <span className="muted">没有数据</span> : (
                  <>{(r[k].rate * 100).toFixed(0)}% <span className="muted">（{r[k].agree}/{r[k].n}）</span>
                    {r[k].kappa !== null && <div className="muted">κ {r[k].kappa.toFixed(2)}</div>}</>
                )}</td>
              ))}
            </tr>
          ))}</tbody>
        </table>
      )}
    </>
  );
}

function LabelTab({ progress, reload }: { progress: GoldProgress; reload: () => void }) {
  const [mode, setMode] = useState<'new' | 'repeat'>('new');
  const [cur, setCur] = useState<{ item: GoldItem | null; why: string | null } | null>(null);
  const [turn, setTurn] = useState(0);  // 每取一题加一，让标注单清空
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  const top = useRef<HTMLDivElement>(null);
  const load = () => {
    setErr('');
    api.goldNext(mode).then((r) => { setCur(r); setTurn((n) => n + 1); }).catch((e) => setErr(e.message));
  };
  useEffect(load, [mode]);
  const done = (text: string) => { setMsg(text); reload(); load(); top.current?.scrollIntoView(); };

  const empty = mode === 'repeat'
    ? (!progress.repeat_left ? '没有要重标的题。'
      : `现在还不能重标：标完满 7 天才行${progress.repeat_from ? `，最早 ${fmtTime(progress.repeat_from)}` : '，请先标新题'}。`)
    : progress.total ? '都标完了。' : '还没有题目。请管理员用导入工具放题进来。';
  return (
    <>
      <div className="toolbar" ref={top}>
        <button className={mode === 'new' ? 'btn btn-primary' : 'btn'} onClick={() => setMode('new')}>标新题</button>
        <button className={mode === 'repeat' ? 'btn btn-primary' : 'btn'} onClick={() => setMode('repeat')}
                title="隔 7 天再标一遍其中 20 题，看自己前后是否一致。有两个人各标一遍时可以不做">重标（现在可标 {progress.repeat_ready}）</button>
        {msg && <span className="muted">{msg}</span>}
      </div>
      {err && <div className="error">{err}</div>}
      {cur?.why && WHY[cur.why] && <div className="card gold-why">{WHY[cur.why]}</div>}
      {cur && (cur.item ? <Sheet key={turn} item={cur.item} onDone={done} /> : <div className="empty">{empty}</div>)}
    </>
  );
}

export default function GoldSet() {
  const [tab, setTab] = useState<'label' | 'items' | 'agreement'>('label');
  const [progress, setProgress] = useState<GoldProgress | null>(null);
  const [err, setErr] = useState('');
  const load = () => { api.goldProgress().then(setProgress).catch((e) => setErr(e.message)); };
  useEffect(load, [tab]);

  return (
    <div>
      <h1 className="page-title">正确答案标好了吗？</h1>
      <div className="page-sub">人工标出每条回答的正确答案，用来检查系统判断得准不准</div>
      {err && <div className="error">{err}</div>}
      {progress && (
        <div className="toolbar">
          <span className="badge badge-blue">待标 {progress.todo}</span>
          <span className="badge badge-green">已标 {progress.done}</span>
          <span className="badge badge-gray">待重标 {progress.repeat_left}</span>
          {progress.outdated > 0 && <span className="badge badge-amber" title="答案引用的事实改过，或者不再使用了。先在知识库存一个新的固定版本，这些题就会回到待标">需要重看 {progress.outdated}</span>}
          {!!progress.needs_human && <span className="badge badge-amber" title="两个 AI 的答案不一样，要人来定">AI 不一致，等人来定 {progress.needs_human}</span>}
          <span className="muted">共 {progress.total} 题；现在的答案：人工 {progress.by_human} 题{progress.by_ai !== null && `，AI ${progress.by_ai} 题`}</span>
        </div>
      )}
      <div className="toolbar gold-tabs">
        {([['label', '标注'], ['items', '题目清单'], ['agreement', '一致性']] as const).map(([k, label]) => (
          <button key={k} className={tab === k ? 'btn btn-primary' : 'btn'} onClick={() => setTab(k)}>{label}</button>
        ))}
      </div>
      {tab === 'label' && progress && <><Guide /><LabelTab progress={progress} reload={load} /></>}
      {tab === 'items' && <ItemList />}
      {tab === 'agreement' && <AgreementTab />}
    </div>
  );
}
