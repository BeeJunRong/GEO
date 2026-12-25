import { useEffect, useRef, useState } from 'react';
import { api, LAYERS, type Question } from '../api';
import AddQuestions from '../components/AddQuestions';
import { Seg, errText } from '../components/ui';

type Pool = 'formal' | 'candidate';
const SOURCE: Record<string, string> = { ai: 'AI 出的', manual: '自己写的', template: '行业模板' };

/** 监测 › 问题：标准库是真的拿去问的，备选库等人挑。 */
export default function Questions({ role = 'admin' }: { role?: string }) {
  const [list, setList] = useState<Question[] | null>(null);
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');
  const [busy, setBusy] = useState(false);
  const [pool, setPool] = useState<Pool>('formal');
  const [layer, setLayer] = useState('');
  const [group, setGroup] = useState('');
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [adding, setAdding] = useState(false);
  const [newGroup, setNewGroup] = useState<string | null>(null);
  const asked = useRef(0);
  const canAdd = role === 'admin' || role === 'operator';
  const canDel = role === 'admin';

  const load = (which: Pool) => {
    const no = ++asked.current;
    api.questions(which).then((q) => { if (no === asked.current) setList(q); }).catch((e) => { if (no === asked.current) setErr(errText(e)); });
  };
  const show = (which: Pool) => { setPool(which); setSelected(new Set()); setNewGroup(null); setLayer(''); setGroup(''); setList(null); load(which); };
  useEffect(() => load('formal'), []);

  const all = list ?? [];
  const groups = [...new Set(all.map((q) => q.group).filter(Boolean) as string[])].sort();
  const rows = all.filter((q) => (!layer || (layer === '-' ? !q.intent_layer : q.intent_layer === layer)) && (!group || (group === '-' ? !q.group : q.group === group)));
  const ids = rows.filter((q) => selected.has(q.question_id)).map((q) => q.question_id);  // 只算现在看得到的，免得误删筛掉的
  const allChecked = rows.length > 0 && ids.length === rows.length;
  const toggle = (id: string) => setSelected((s) => { const n = new Set(s); if (!n.delete(id)) n.add(id); return n; });
  const act = async (fn: () => Promise<string>, next: Pool = pool) => {
    setBusy(true); setErr(''); setMsg('');
    try { const m = await fn(); show(next); setMsg(m); } catch (e) { setErr(errText(e)); }
    setBusy(false);
  };
  const changeLayer = async (q: Question, to: string) => {
    setErr('');
    try { const r = await api.setLayer(q.question_id, to); setList((l) => l!.map((x) => (x.question_id === q.question_id ? { ...x, intent_layer: r.intent_layer } : x))); }
    catch (e) { setErr(errText(e)); }
  };
  // 带品牌名的只能是 G，不带的不能是 G；现在标的不对，也要显示出来，才知道要改
  const choices = (q: Question) => Object.keys(LAYERS).filter((k) => k === q.intent_layer || (k === 'G') === q.contains_brand_word);

  return (
    <div>
      <h1 className="page-title">拿哪些问题去问 AI？</h1>
      <div className="page-sub">标准库里的是真的会去问的。新加的先进备选库，挑过再加入标准库。</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok">{msg}</div>}
      <div className="toolbar">
        <Seg label="哪个库" value={pool} onChange={(p) => { setMsg(''); show(p); }} options={[['formal', '标准库'], ['candidate', '备选库']]} />
        <select aria-label="哪一类" value={layer} onChange={(e) => setLayer(e.target.value)}>
          <option value="">全部类型</option>{Object.entries(LAYERS).map(([k, name]) => <option key={k} value={k}>{name}</option>)}
          {all.some((q) => !q.intent_layer) && <option value="-">待分类</option>}</select>
        {groups.length > 0 && <select aria-label="哪一组" value={group} onChange={(e) => setGroup(e.target.value)}>
          <option value="">全部分组</option>{groups.map((g) => <option key={g}>{g}</option>)}<option value="-">没有分组</option></select>}
        <span className="muted">{rows.length} 题</span>
        {canAdd && <button className="btn btn-primary" onClick={() => setAdding(true)}>加问题</button>}
      </div>
      {canAdd && ids.length > 0 && <div className="toolbar picked">
        <b>选了 {ids.length} 题</b>
        {[true, false].map(fixed => <button key={String(fixed)} className="btn" disabled={busy}
          onClick={() => act(async () => `已更新 ${(await api.fixQuestions(ids, fixed)).updated} 道题，对照题始终参与每周采集`)}>{fixed ? '设为固定题' : '取消固定'}</button>)}
        {pool === 'candidate' && <button className="btn btn-primary" disabled={busy} onClick={() => act(async () => `已加入标准库 ${(await api.confirmQuestions(ids, 'candidate')).confirmed} 题`, 'formal')}>加入标准库</button>}
        {newGroup === null ? <button className="btn" onClick={() => setNewGroup(group === '-' ? '' : group)}>归到一组</button>
          : <form className="toolbar" onSubmit={(e) => { e.preventDefault(); act(async () => `${(await api.groupQuestions(ids, newGroup)).grouped} 题${newGroup.trim() ? `归到了「${newGroup.trim()}」` : '取消了分组'}`); }}>
            <input autoFocus list="q-groups" maxLength={20} aria-label="分组的名字" placeholder="分组名字，空着是取消分组" value={newGroup} onChange={(e) => setNewGroup(e.target.value)} />
            <datalist id="q-groups">{groups.map((g) => <option key={g} value={g} />)}</datalist><button className="btn" disabled={busy}>好</button></form>}
        {canDel && <button className="btn" disabled={busy} onClick={() => { if (window.confirm(`删除选中的 ${ids.length} 题？可以在回收站找回。`)) act(async () => `已删除 ${(await api.delQuestions(ids)).marked} 题`); }}>删除</button>}
      </div>}
      {!list ? !err && <div className="empty">正在读取…</div> : !rows.length ? <div className="empty">{all.length ? '这样筛选没有问题' : pool === 'formal' ? '标准库还是空的' : '备选库是空的'}{!all.length && canAdd && '，点「加问题」，可以从行业模板开始'}</div> : (
        <table>
          <thead><tr>
            {canAdd && <th style={{ width: 30 }}><input type="checkbox" aria-label="全选" checked={allChecked} onChange={() => setSelected(allChecked ? new Set() : new Set(rows.map((q) => q.question_id)))} /></th>}
            <th>问题</th><th>类型</th><th>分组</th><th>怎么来的</th></tr></thead>
          <tbody>{rows.map((q) => (
            <tr key={q.question_id} title={q.question_id}>
              {canAdd && <td><input type="checkbox" aria-label={q.text} checked={selected.has(q.question_id)} onChange={() => toggle(q.question_id)} /></td>}
              <td>{q.text} <small className="muted">{q.strategy === 'scenario' ? '场景' : q.strategy === 'structured' ? '结构化' : '自然'} · {q.is_control && !q.contains_brand_word ? '对照' : q.is_fixed ? '固定' : '动态'}</small>{q.contains_brand_word && <span className="badge badge-gray" style={{ marginLeft: 8 }}>带品牌名</span>}
                {q.review_note && <div className="late">{q.review_note}</div>}</td>
              <td>{canAdd ? <select aria-label="类型" value={q.intent_layer || ''} onChange={(e) => changeLayer(q, e.target.value)}>
                {!q.intent_layer && <option value="">待分类</option>}{choices(q).map((k) => <option key={k} value={k}>{LAYERS[k]}</option>)}</select>
                : q.intent_layer ? LAYERS[q.intent_layer] ?? '' : '待分类'}</td>
              <td className="muted">{q.group || ''}</td>
              <td className="muted">{SOURCE[q.source ?? ''] ?? ''}</td>
            </tr>))}</tbody>
        </table>)}
      {adding && <AddQuestions onClose={() => setAdding(false)} onAdded={(m) => { setMsg(m); show('candidate'); }} />}
    </div>
  );
}
