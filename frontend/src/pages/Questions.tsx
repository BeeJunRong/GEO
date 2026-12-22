import { useEffect, useState } from 'react';
import { api } from '../api';

interface Q { question_id: string; text: string; intent_layer: string; contains_brand_word: boolean; is_time_sensitive: boolean; tier?: string; status?: string; source?: string; frozen: boolean }

export default function Questions() {
  const [list, setList] = useState<Q[]>([]);
  const [err, setErr] = useState('');
  const [seeding, setSeeding] = useState(false);
  const [busy, setBusy] = useState(false);
  const [version, setVersion] = useState('formal');
  const [gen, setGen] = useState({ brand: '华为手机', competitor: '', count: 10 });
  const [genRes, setGenRes] = useState<any>(null);
  const [batchText, setBatchText] = useState('');
  const [msg, setMsg] = useState('');

  const load = () => { api.questions(version).then((r) => setList(r as Q[])).catch((e) => setErr(String(e))); };
  useEffect(load, [version]);

  const seed = async () => {
    setSeeding(true); setErr(''); setMsg('');
    try {
      const r = await api.seedQuestions();
      setMsg(`基线题集 v1（华为手机试点）：共 ${r.total} 题，新增 ${r.inserted}、更新 ${r.updated}（归属产品 ${r.product_id}；当前产品请用「AI 生成/批量加入 → 入库」）`);
    } catch (e) { setErr(String(e)); } finally { setSeeding(false); }
  };
  const del = async (qid: string) => { setErr(''); try { await api.delQuestion(qid); load(); } catch (e) { setErr(String(e)); } };
  const doGen = async () => {
    setBusy(true); setErr('');
    try { setGenRes(await api.genQuestions({ brand: gen.brand, competitor: gen.competitor || undefined, count: gen.count })); setVersion('candidate'); }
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
  const confirmAll = async () => {
    setBusy(true); setErr(''); setMsg('');
    try {
      const r = await api.confirmQuestions(undefined, 'candidate');
      setMsg(r.confirmed > 0 ? `已入库 ${r.confirmed} 题：候选题草稿 → formal 正式库（frozen 冻结）`
                             : '没有待入库的候选题草稿（当前产品 candidate 池为空或已是 formal）');
      setVersion('formal');
      load();
    } catch (e) { setErr(String(e)); } finally { setBusy(false); }
  };
  const confirmOne = async (id: string) => {
    setErr(''); setMsg('');
    try { await api.confirmQuestions([id]); setMsg('已入库 1 题（frozen 冻结）'); load(); } catch (e) { setErr(String(e)); }
  };

  const drafts = list.filter((q) => q.status === 'draft').length;

  return (
    <div>
      <h1 className="page-title">问句集</h1>
      <div className="page-sub">两版制：candidate 候选题确认后并入 formal 正式题库 · AI 生成/批量加入只进候选池</div>
      {err && <div className="error">{err}</div>}

      <div className="toolbar">
        <select value={version} onChange={(e) => setVersion(e.target.value)}>
          <option value="formal">formal（正式题库）</option>
          <option value="candidate">candidate（候选题）</option>
        </select>
        <button className="btn btn-primary" disabled={busy} onClick={confirmAll}
                title="把当前产品的 candidate 草稿全部并入 formal 正式库（frozen 冻结）">
          入库候选题 → 正式库（{drafts}）
        </button>
        <button className="btn" disabled={seeding} onClick={seed}
                title="导入内置 v1.yaml 基线题集（华为手机试点集，属产品 p-huawei-phone）">
          {seeding ? '导入中…' : '导入基线题集 v1（华为试点）'}
        </button>
        <span className="badge badge-purple">{version}</span>
        <span className="muted">共 {list.length} 题</span>
      </div>
      {msg && <div className="ok">{msg}</div>}

      <h2 style={{ fontSize: 15 }}>AI 生成基准问句</h2>
      <div className="toolbar">
        <input placeholder="品牌" value={gen.brand} onChange={(e) => setGen({ ...gen, brand: e.target.value })} />
        <input placeholder="竞品(可选)" value={gen.competitor} onChange={(e) => setGen({ ...gen, competitor: e.target.value })} />
        <input type="number" placeholder="数量" style={{ width: 80 }} value={gen.count} onChange={(e) => setGen({ ...gen, count: +e.target.value })} />
        <button className="btn btn-primary" disabled={busy} onClick={doGen}>{busy ? '生成中…' : 'AI 生成'}</button>
      </div>
      {genRes && (
        <div className="card" style={{ maxWidth: 640 }}>
          生成到 {genRes.version}：added={genRes.added} skipped={genRes.skipped} 品牌词比={genRes.brand_ratio}
          {genRes.warnings?.length ? <div className="muted">警告：{genRes.warnings.join('；')}</div> : null}
        </div>
      )}

      <h2 style={{ fontSize: 15 }}>批量加入</h2>
      <div className="toolbar">
        <textarea placeholder="每行一题" style={{ minWidth: 320, minHeight: 60 }} value={batchText} onChange={(e) => setBatchText(e.target.value)} />
        <button className="btn" disabled={busy} onClick={doBatch}>加入候选题</button>
      </div>

      {list.length === 0 ? <div className="empty">暂无问句</div> : (
        <table>
          <thead><tr><th>ID</th><th>问句</th><th>意图层</th><th>品牌</th><th>状态</th><th>来源</th><th>操作</th></tr></thead>
          <tbody>{list.map((q) => (
            <tr key={q.question_id}>
              <td><code>{q.question_id}</code></td>
              <td>{q.text}</td>
              <td>{q.intent_layer}</td>
              <td>{q.contains_brand_word ? '是' : '否'}</td>
              <td>{q.status === 'frozen' || q.frozen ? <span className="badge badge-blue">frozen</span> : <span className="badge badge-gray">draft</span>}</td>
              <td className="muted">{q.source}</td>
              <td>
                {q.status === 'draft' && <button className="btn" onClick={() => confirmOne(q.question_id)}>确认</button>}{' '}
                <button className="btn" onClick={() => del(q.question_id)}>删除</button>
              </td>
            </tr>))}
          </tbody>
        </table>
      )}
    </div>
  );
}