import { useEffect, useRef, useState } from 'react';
import { api, FACT_TYPE, fmtTime, getUser } from '../api';
import FactVersions from '../components/FactVersions';

interface Fact {
  fact_id: string; entity: string; fact: string; fact_type: string; source_url: string; conflict_flag: boolean; confirmed?: boolean;
  reviewed?: { by: string; at: string; kind: string; decision: string }; products?: string[]; product_list_complete?: boolean;
}
interface Doc { doc_id: string; filename: string; filetype: string; status: string }
interface Src { filename?: string; locator: string; excerpt: string }
interface Msg { role: 'user' | 'assistant'; text: string; sources?: Src[]; srcCollapsed?: boolean; srcOpen?: number | null }

export default function Facts({ product = '' }: { product?: string }) {
  const [list, setList] = useState<Fact[]>([]);
  const [docs, setDocs] = useState<Doc[]>([]);
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');
  const [form, setForm] = useState({ entity: '', fact: '', fact_type: 'spec', source_url: '' });
  const fileRef = useRef<HTMLInputElement>(null);
  const [edit, setEdit] = useState<(Fact & { productText: string }) | null>(null);
  const [editErr, setEditErr] = useState('');
  const [history, setHistory] = useState<any[] | null>(null);
  const canReview = ['admin', 'fact_reviewer'].includes(getUser()?.role || '');

  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const endRef = useRef<HTMLDivElement>(null);

  const load = () => {
    api.facts().then(setList).catch((e) => setErr(String(e)));
    api.documents().then(setDocs).catch(() => {});
  };
  useEffect(load, []);
  useEffect(() => {
    api.products().then((ps) => {
      const p = (ps as any[]).find((x) => x.product_id === product);
      const nm = p?.name || '';
      if (nm) setForm((f) => (f.entity ? f : { ...f, entity: nm }));  // 自动预填当前品牌，可改写
    }).catch(() => {});
  }, [product]);
  useEffect(() => { endRef.current?.scrollIntoView({ behavior: 'smooth' }); }, [msgs]);

  const submit = async () => {
    setErr('');
    try { await api.addFact(form); setForm({ ...form, fact: '', source_url: '' }); load(); }
    catch (e) { setErr(String(e)); }
  };
  const onImport = async (f: File) => {
    setErr(''); setMsg('');
    try {
      const r = await api.importFact(f);
      setMsg(`导入 ${f.name}：chunks=${r.chunks} 候选事实=${r.candidate_facts}${r.reused ? '（重复，跳过）' : ''}`);
      load();
    } catch (e) { setErr(String(e)); }
  };
  const confirm = async (id: string) => {
    setErr('');
    try { await api.confirmFact(id); load(); } catch (e) { setErr(String(e)); }
  };
  const confirmAll = async () => {
    setErr('');
    try { const r = await api.confirmFactsAll(); setMsg(`已确认 ${r.confirmed} 条事实（进入打分与问答）`); load(); }
    catch (e) { setErr(String(e)); }
  };
  const delDoc = async (id: string) => { setErr(''); try { await api.delDocument(id); load(); } catch (e) { setErr(String(e)); } };
  const delFact = async (id: string) => { setErr(''); try { await api.delFact(id); load(); } catch (e) { setErr(String(e)); } };
  const keep = async (id: string) => { setErr(''); try { await api.keepFact(id); load(); } catch (e) { setErr(String(e)); } };
  const showHistory = async (id: string) => { setErr(''); try { setHistory(await api.factHistory(id)); } catch (e) { setErr(String(e)); } };
  const openEdit = (f: Fact) => { setEditErr(''); setEdit({ ...f, productText: (f.products || []).join('、') }); };
  const saveEdit = async () => {
    if (!edit) return;
    try {
      const r = await api.editFact(edit.fact_id, {
        fact: edit.fact, fact_type: edit.fact_type, source_url: edit.source_url,
        products: edit.productText.split(/[、,，]/), product_list_complete: !!edit.product_list_complete,
      });
      setMsg(r.labels_to_review ? `已保存。评测集里有 ${r.labels_to_review} 题的答案引用了改过的事实，需要重看；存一个新的固定版本后，它们会回到待标。` : '已保存');
      setEdit(null); load();
    } catch (e) { setEditErr((e as Error).message); }
  };
  const send = async () => {
    const q = input.trim();
    if (!q || busy) return;
    setInput(''); setErr('');
    const ai = msgs.length; // 用户消息索引；助手回复在 ai+1
    setMsgs((m) => [...m, { role: 'user', text: q }, { role: 'assistant', text: '', srcCollapsed: true }]);
    setBusy(true);
    try {
      await api.askStream(q,
        (t) => setMsgs((m) => { const c = [...m]; c[ai + 1] = { ...c[ai + 1], text: c[ai + 1].text + t }; return c; }),
        (s) => setMsgs((m) => { const c = [...m]; c[ai + 1] = { ...c[ai + 1], sources: s }; return c; }),
      );
    } catch (e) { setErr(String(e)); }
    finally { setBusy(false); }
  };
  const toggleSrc = (i: number) => setMsgs((m) => { const c = [...m]; c[i] = { ...c[i], srcCollapsed: !c[i].srcCollapsed }; return c; });
  const toggleDetail = (i: number, j: number) => setMsgs((m) => { const c = [...m]; c[i] = { ...c[i], srcOpen: c[i].srcOpen === j ? null : j }; return c; });

  return (
    <div className="kb-page">
      <h1 className="page-title">知识库</h1>
      <div className="page-sub">左：导入资料 / 查看事实；右：问答对话框（验证导入 · 带回溯）</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="card">{msg}</div>}

      <div className="kb-split">
        {/* 左：导入 + 文档 + 事实 */}
        <div className="kb-left">
          <h2>导入资料</h2>
          <div className="toolbar">
            <input ref={fileRef} type="file" accept=".pdf,.docx,.doc,.xlsx,.xls"
                   onChange={(e) => { const f = e.target.files?.[0]; if (f) onImport(f); e.target.value = ''; }} />
          </div>
          <h2>已导入文档</h2>
          {docs.length === 0 ? <div className="empty">暂无文档</div> : (
            <div className="kb-pane kb-docs">
              <table><thead><tr><th>文件名</th><th>类型</th><th>状态</th><th>操作</th></tr></thead>
                <tbody>{docs.map((d) => (
                  <tr key={d.doc_id}><td>{d.filename}</td><td>{d.filetype}</td><td>{d.status}</td>
                    <td><button className="btn" onClick={() => delDoc(d.doc_id)}>删除</button></td></tr>))}
                </tbody></table>
            </div>
          )}
          <h2>事实条目</h2>
          <FactVersions canSave={canReview} onMsg={setMsg}
                        unreviewed={list.filter((f) => f.confirmed !== false && !f.reviewed).length} />
          {list.some((f) => f.confirmed === false) && (
            <div className="toolbar">
              <span className="muted">{list.filter((f) => f.confirmed === false).length} 条待确认——确认后才会进入打分（ACC）与问答</span>
              <button className="btn btn-primary" onClick={confirmAll}>全部确认</button>
            </div>
          )}
          <div className="toolbar kb-form">
            <input placeholder="实体"
                   value={form.entity} onChange={(e) => setForm({ ...form, entity: e.target.value })} />
            <input placeholder="事实" value={form.fact} onChange={(e) => setForm({ ...form, fact: e.target.value })} />
            <select value={form.fact_type} onChange={(e) => setForm({ ...form, fact_type: e.target.value })}>
              {Object.entries(FACT_TYPE).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
            </select>
            <input placeholder="来源URL" value={form.source_url} onChange={(e) => setForm({ ...form, source_url: e.target.value })} />
            <button className="btn btn-primary" onClick={submit}>录入</button>
          </div>
          {list.length === 0 ? <div className="empty">暂无事实</div> : (
            <div className="kb-pane kb-factlist">
            <table>
              <thead><tr><th>事实</th><th>类型</th><th>状态</th><th /></tr></thead>
              <tbody>{list.map((f) => (
                <tr key={f.fact_id}>
                  <td className="fact-text" title={f.fact}>{f.fact}{f.product_list_complete && <span className="muted">（完整的产品清单）</span>}</td>
                  <td>{FACT_TYPE[f.fact_type] || f.fact_type}</td>
                  <td>{f.conflict_flag ? <span className="badge badge-gray">冲突</span>
                    : f.confirmed === false ? <span className="badge badge-gray">待确认</span>
                    : <span className="badge badge-blue">已确认</span>}
                    {f.reviewed && <div><span className="badge badge-green" title={`${f.reviewed.by}，${fmtTime(f.reviewed.at)}`}>
                      {f.reviewed.kind === 'ai' ? 'AI 已审' : '已审'}{f.reviewed.decision === 'edited' && '，改过'}</span></div>}</td>
                  <td className="fact-ops">
                    {f.confirmed === false && <button className="btn" onClick={() => confirm(f.fact_id)}>确认</button>}
                    {canReview && !f.reviewed && <button className="btn" title="内容没有问题，留着用" onClick={() => keep(f.fact_id)}>已审，保留</button>}
                    {canReview && <button className="btn" onClick={() => openEdit(f)}>修改</button>}
                    <button className="btn" onClick={() => delFact(f.fact_id)}>删除</button>
                    {f.reviewed?.decision === 'edited' && <button className="src-toggle" onClick={() => showHistory(f.fact_id)}>改之前的内容</button>}
                  </td>
                </tr>))}
              </tbody>
            </table>
            </div>
          )}
        </div>

        {edit && (
          <div className="modal-mask" onClick={() => setEdit(null)}>
            <div className="modal" onClick={(e) => e.stopPropagation()}>
              <div className="modal-head">修改事实</div>
              {editErr && <div className="error">{editErr}</div>}
              <div className="fact-edit">
                <label>内容<textarea rows={4} value={edit.fact} onChange={(e) => setEdit({ ...edit, fact: e.target.value })} /></label>
                <label>类型<select value={edit.fact_type} onChange={(e) => setEdit({ ...edit, fact_type: e.target.value })}>
                  {Object.entries(FACT_TYPE).map(([k, label]) => <option key={k} value={k}>{label}</option>)}</select></label>
                <label>来源<input value={edit.source_url} onChange={(e) => setEdit({ ...edit, source_url: e.target.value })} /></label>
                <label>提到的产品（用顿号隔开，没有就不写）<input value={edit.productText} onChange={(e) => setEdit({ ...edit, productText: e.target.value })} /></label>
                <span className="gold-choice"><label><input type="checkbox" checked={!!edit.product_list_complete}
                  onChange={(e) => setEdit({ ...edit, product_list_complete: e.target.checked })} />这是完整的产品清单，不在里面的产品就是不存在</label></span>
                <div className="muted">改之前的内容会留着。改完算作已审。</div>
              </div>
              <div style={{ marginTop: 16, textAlign: 'right' }}>
                <button className="btn" onClick={() => setEdit(null)}>取消</button>{' '}
                <button className="btn btn-primary" onClick={saveEdit}>保存</button>
              </div>
            </div>
          </div>
        )}
        {history && (
          <div className="modal-mask" onClick={() => setHistory(null)}>
            <div className="modal" onClick={(e) => e.stopPropagation()}>
              <div className="modal-head">改之前的内容</div>
              <div className="fact-list">{history.map((h) => (
                <div key={h.history_id} className="gold-claim"><span>{h.fact.fact}</span>
                  <span className="muted">{fmtTime(h.at)} 由 {h.by} 改掉；来源：{h.fact.source_url}</span></div>
              ))}</div>
              <div style={{ marginTop: 16, textAlign: 'right' }}><button className="btn" onClick={() => setHistory(null)}>关闭</button></div>
            </div>
          </div>
        )}

        {/* 右：DSH 风格聊天对话框 */}
        <div className="kb-right">
          <div className="kb-chat-head">知识库问答（验证导入 · 带回溯）</div>
          <div className="kb-chat-msgs">
            {msgs.length === 0 && <div className="empty">提问以验证文档是否导入；回答附来源回溯</div>}
            {msgs.map((m, i) => (
              <div key={i} className={`kb-msg ${m.role}`}>
                {m.text}
                {m.sources && m.sources.length > 0 && (
                  <div className="kb-src">
                    <button className="src-toggle" onClick={() => toggleSrc(i)}>
                      {m.srcCollapsed ? `▸ 查看来源（${m.sources.length}）` : '▾ 隐藏来源'}
                    </button>
                    {!m.srcCollapsed && m.sources.map((s, j) => (
                      <div key={j} className="src-row" onClick={() => toggleDetail(i, j)}>
                        <span className="src-id">[{j + 1}] {s.filename} · {s.locator}</span>
                        {m.srcOpen === j && <div className="src-excerpt">{s.excerpt}</div>}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ))}
            <div ref={endRef} />
          </div>
          <div className="kb-chat-input">
            <input placeholder="输入问题，验证文档导入…" value={input}
                   onChange={(e) => setInput(e.target.value)}
                   onKeyDown={(e) => { if (e.key === 'Enter') send(); }} />
            <button className="btn btn-primary" disabled={busy} onClick={send}>{busy ? '…' : '发送'}</button>
          </div>
        </div>
      </div>
    </div>
  );
}