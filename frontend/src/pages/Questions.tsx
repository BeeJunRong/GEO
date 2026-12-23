import { useEffect, useState } from 'react';
import { api, LAYERS, type GenQuestions, type Question } from '../api';

// 出题结果：要几题、加了几题、少几题，没进题库的每一题写明原因
function GenResult({ res }: { res: GenQuestions }) {
  return (
    <div className="card" style={{ maxWidth: 760, marginBottom: 18 }}>
      {res.matched_product?.name ? <div>已匹配真实产品：<b>{res.matched_product.name}</b>
        <span className="muted">（{res.matched_product.product_id}）</span></div> : null}
      <div>要 {res.asked} 题，加进备选库 <b>{res.added}</b> 题{res.missing > 0 ? <>，<b>少 {res.missing} 题</b></> : null}。带品牌名的占 {Math.round(res.brand_ratio * 100)}%。</div>
      {res.missing > 0 && <div className="muted">已经让模型补过一次，还是不够。可以把目标客户和场景写具体一点再出一次，或者自己加。</div>}
      {res.not_given > 0 && <div className="muted">模型少给了 {res.not_given} 题（两次合计）。</div>}
      {res.warnings.map((w) => <div className="muted" key={w}>{w}</div>)}
      {res.rejected.length > 0 && (
        <details open={res.missing > 0} style={{ marginTop: 8 }}>
          <summary>{res.rejected.length} 题不合格，没有进题库</summary>
          <table style={{ marginTop: 8 }}>
            <thead><tr><th>题目</th><th>原因</th></tr></thead>
            <tbody>{res.rejected.map((r, i) => <tr key={i}><td>{r.text}</td><td>{r.reason}</td></tr>)}</tbody>
          </table>
        </details>
      )}
    </div>
  );
}

export default function Questions({ role = 'admin', product = '' }: { role?: string; product?: string }) {
  const [list, setList] = useState<Question[]>([]);
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');
  const [busy, setBusy] = useState(false);
  const [version, setVersion] = useState('formal');
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [gen, setGen] = useState({ brand: '', competitor: '', audience: '', scene: '', count: 10 });
  const [genRes, setGenRes] = useState<GenQuestions | null>(null);
  const [batchText, setBatchText] = useState('');
  const [batchMsg, setBatchMsg] = useState('');

  const canAdd = role === 'admin' || role === 'operator';
  const canDel = role === 'admin';

  const load = (v = version) => { api.questions(v).then(setList).catch((e) => setErr(String(e))); };
  useEffect(() => { setSelected(new Set()); load(); }, [version]);
  useEffect(() => {
    api.products().then((ps) => {
      const p = (ps as any[]).find((x) => x.product_id === product);
      const nm = p?.name || '';
      if (nm) setGen((g) => (g.brand ? g : { ...g, brand: nm }));  // 自动预填当前品牌，可改写
    }).catch(() => {});
  }, [product]);

  const toggle = (id: string) => setSelected((s) => {
    const n = new Set(s);
    if (n.has(id)) n.delete(id); else n.add(id);
    return n;
  });
  const allChecked = list.length > 0 && list.every((q) => selected.has(q.question_id));
  const toggleAll = () => setSelected(allChecked ? new Set() : new Set(list.map((q) => q.question_id)));

  const addSelected = async () => {
    setBusy(true); setErr(''); setMsg('');
    try {
      const r = await api.confirmQuestions([...selected], 'candidate');
      setMsg(`已加入标准库 ${r.confirmed} 题`);
      setSelected(new Set());
      setVersion('formal');
      load();
    } catch (e) { setErr(String(e)); } finally { setBusy(false); }
  };
  const delSelected = async () => {
    setBusy(true); setErr(''); setMsg('');
    try {
      const r = await api.delQuestions([...selected]);
      setMsg(`已删除 ${r.marked} 题`);
      setSelected(new Set());
      load();
    } catch (e) { setErr(String(e)); } finally { setBusy(false); }
  };

  const doGen = async () => {
    setBusy(true); setErr(''); setMsg(''); setGenRes(null);
    try {
      setGenRes(await api.genQuestions({ brand: gen.brand.trim() || undefined, competitor: gen.competitor || undefined,
        audience: gen.audience || undefined, scene: gen.scene || undefined, count: gen.count }));
      setVersion('candidate'); load('candidate');
    } catch (e) { setErr(String(e)); } finally { setBusy(false); }
  };
  const doBatch = async () => {
    setBusy(true); setErr(''); setMsg(''); setBatchMsg('');
    try {
      const items = batchText.split('\n').map((s) => s.trim()).filter(Boolean);
      const r = await api.batchAddQuestions('candidate', items);
      setBatchMsg(`加了 ${r.added} 题${r.skipped ? `，${r.skipped} 题重复没有加` : ''}${r.unsorted ? `。有 ${r.unsorted} 题规则分不出是哪一层，标了「待分类」，请在表里选` : ''}`);
      setBatchText(''); setVersion('candidate'); load('candidate');
    } catch (e) { setErr(String(e)); } finally { setBusy(false); }
  };
  const changeLayer = async (q: Question, layer: string) => {
    setErr(''); setMsg('');
    try {
      const r = await api.setLayer(q.question_id, layer);
      setList((l) => l.map((x) => (x.question_id === q.question_id ? { ...x, intent_layer: r.intent_layer } : x)));
    } catch (e) { setErr(String(e)); }
  };
  // 带品牌名的只能是 G，不带的不能是 G；现在标的不对，也要显示出来，才知道要改
  const choices = (q: Question) => Object.keys(LAYERS).filter((k) => k === q.intent_layer || (k === 'G') === q.contains_brand_word);

  const sel = selected.size;

  return (
    <div>
      <h1 className="page-title">问句集</h1>
      <div className="page-sub">标准库=评测基线 · 备选库=AI 生成/批量导入的候选题，可批量选择加入标准库或批量删除</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok">{msg}</div>}

      <div className="toolbar">
        <select value={version} onChange={(e) => setVersion(e.target.value)}>
          <option value="formal">标准库</option>
          <option value="candidate">备选库</option>
        </select>
        {version === 'candidate' && canAdd && (
          <button className="btn btn-primary" disabled={busy || sel === 0} onClick={addSelected}>
            加入标准库（{sel}）
          </button>
        )}
        {canDel && (
          <button className="btn" disabled={busy || sel === 0} onClick={delSelected}>
            删除（{sel}）
          </button>
        )}
        <span className="badge badge-purple">{version === 'formal' ? '标准库' : '备选库'}</span>
        <span className="muted">共 {list.length} 题</span>
      </div>

      <h2>AI 生成基准问句（进备选库）</h2>
      <div className="toolbar">
        <input placeholder="品牌写法（自动匹配真实产品）"
               value={gen.brand} onChange={(e) => setGen({ ...gen, brand: e.target.value })} />
        <input placeholder="竞品(可选，几个用顿号隔开)" value={gen.competitor} onChange={(e) => setGen({ ...gen, competitor: e.target.value })} />
        <input placeholder="目标客户(可选)" value={gen.audience} onChange={(e) => setGen({ ...gen, audience: e.target.value })} />
        <input placeholder="使用场景(可选)" value={gen.scene} onChange={(e) => setGen({ ...gen, scene: e.target.value })} />
        <input type="number" min={1} max={30} placeholder="数量" style={{ width: 80 }} value={gen.count} onChange={(e) => setGen({ ...gen, count: +e.target.value })} />
        <button className="btn btn-primary" disabled={busy} onClick={doGen}>{busy ? '生成中…' : 'AI 生成'}</button>
      </div>
      <div className="muted" style={{ margin: '-4px 0 10px', fontSize: 12 }}>
        输入任意品牌写法（含别名）会自动匹配库中真实产品并按其产品生成；匹配不到会提示先创建产品。
        要先填好品类，在顶部品牌名旁边的 ✎ 里填。目标客户写「养宠物的上班族」，使用场景写「小户型、铺了地毯」这样，题目会更具体；填了竞品，写到它的题不会进备选库，几个竞品用顿号隔开。每题都由程序检查，不合格的不进备选库。@@PAGE@@
      </div>
      {genRes && <GenResult res={genRes} />}

      <h2>批量导入（进备选库）</h2>
      <div className="toolbar">
        <textarea placeholder="每行一题" style={{ minWidth: 320, minHeight: 60 }} value={batchText} onChange={(e) => setBatchText(e.target.value)} />
        <button className="btn" disabled={busy} onClick={doBatch}>加入备选库</button>
      </div>
      {batchMsg && <div className="ok">{batchMsg}</div>}

      {list.length === 0 ? <div className="empty">暂无问句</div> : (
        <table>
          <thead>
            <tr>
              <th style={{ width: 30 }}><input type="checkbox" checked={allChecked} onChange={toggleAll} /></th>
              <th>ID</th><th>问句</th><th>意图层</th><th>品牌</th><th>来源</th>
            </tr>
          </thead>
          <tbody>{list.map((q) => (
            <tr key={q.question_id}>
              <td><input type="checkbox" checked={selected.has(q.question_id)} onChange={() => toggle(q.question_id)} /></td>
              <td><code>{q.question_id}</code></td>
              <td>{q.text}</td>
              <td>{canAdd ? (
                <select aria-label="意图层" value={q.intent_layer || ''} onChange={(e) => changeLayer(q, e.target.value)}>
                  {!q.intent_layer && <option value="">待分类</option>}
                  {choices(q).map((k) => <option key={k} value={k}>{k} {LAYERS[k]}</option>)}
                </select>
              ) : q.intent_layer ? `${q.intent_layer} ${LAYERS[q.intent_layer] || ''}` : '待分类'}</td>
              <td>{q.contains_brand_word ? '是' : '否'}</td>
              <td className="muted">{q.source}</td>
            </tr>))}
          </tbody>
        </table>
      )}
    </div>
  );
}
