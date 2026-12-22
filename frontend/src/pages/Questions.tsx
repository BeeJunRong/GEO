import { useEffect, useState } from 'react';
import { api } from '../api';

interface Q {
  question_id: string; text: string; intent_layer: string;
  contains_brand_word: boolean; source?: string;
}

export default function Questions({ role = 'admin', product = '' }: { role?: string; product?: string }) {
  const [list, setList] = useState<Q[]>([]);
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');
  const [busy, setBusy] = useState(false);
  const [version, setVersion] = useState('formal');
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [gen, setGen] = useState({ brand: '', competitor: '', count: 10 });
  const [genRes, setGenRes] = useState<any>(null);
  const [batchText, setBatchText] = useState('');
  const [prodName, setProdName] = useState('');

  const canAdd = role === 'admin' || role === 'operator';
  const canDel = role === 'admin';

  const load = () => { api.questions(version).then((r) => setList(r as Q[])).catch((e) => setErr(String(e))); };
  useEffect(() => { setSelected(new Set()); load(); }, [version]);
  useEffect(() => {
    api.products().then((ps) => {
      const p = (ps as any[]).find((x) => x.product_id === product);
      setProdName(p?.name || '');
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
    setBusy(true); setErr('');
    try { setGenRes(await api.genQuestions({ brand: gen.brand.trim() || undefined, competitor: gen.competitor || undefined, count: gen.count })); setVersion('candidate'); }
    catch (e) { setErr(String(e)); } finally { setBusy(false); }
  };
  const doBatch = async () => {
    setBusy(true); setErr('');
    try {
      const items = batchText.split('\n').map((s) => s.trim()).filter(Boolean);
      await api.batchAddQuestions('candidate', items);
      setBatchText(''); setVersion('candidate');
    } catch (e) { setErr(String(e)); } finally { setBusy(false); }
  };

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

      <h2 style={{ fontSize: 15 }}>AI 生成基准问句（进备选库）</h2>
      <div className="toolbar">
        <input placeholder={prodName ? `品牌写法（自动匹配；留空=「${prodName}」）` : '品牌写法（自动匹配真实产品）'}
               value={gen.brand} onChange={(e) => setGen({ ...gen, brand: e.target.value })} />
        <input placeholder="竞品(可选)" value={gen.competitor} onChange={(e) => setGen({ ...gen, competitor: e.target.value })} />
        <input type="number" placeholder="数量" style={{ width: 80 }} value={gen.count} onChange={(e) => setGen({ ...gen, count: +e.target.value })} />
        <button className="btn btn-primary" disabled={busy} onClick={doGen}>{busy ? '生成中…' : 'AI 生成'}</button>
      </div>
      <div className="muted" style={{ margin: '-4px 0 10px', fontSize: 12 }}>
        输入任意品牌写法（含别名）会自动匹配库中真实产品并按其产品生成；匹配不到会提示先创建产品。
      </div>
      {genRes && (
        <div className="card" style={{ maxWidth: 640 }}>
          {genRes.matched_product?.name ? <>已匹配真实产品：<b>{genRes.matched_product.name}</b>
            <span className="muted">（{genRes.matched_product.product_id}）</span><br /></> : null}
          生成到备选库：added={genRes.added} skipped={genRes.skipped} 品牌词比={genRes.brand_ratio}
          {genRes.warnings?.length ? <div className="muted">警告：{genRes.warnings.join('；')}</div> : null}
        </div>
      )}

      <h2 style={{ fontSize: 15 }}>批量导入（进备选库）</h2>
      <div className="toolbar">
        <textarea placeholder="每行一题" style={{ minWidth: 320, minHeight: 60 }} value={batchText} onChange={(e) => setBatchText(e.target.value)} />
        <button className="btn" disabled={busy} onClick={doBatch}>加入备选库</button>
      </div>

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
              <td>{q.intent_layer}</td>
              <td>{q.contains_brand_word ? '是' : '否'}</td>
              <td className="muted">{q.source}</td>
            </tr>))}
          </tbody>
        </table>
      )}
    </div>
  );
}
