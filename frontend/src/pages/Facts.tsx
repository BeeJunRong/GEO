import { useEffect, useRef, useState } from 'react';
import { api } from '../api';

interface Fact { fact_id: string; entity: string; fact: string; fact_type: string; source_url: string; conflict_flag: boolean; confirmed?: boolean }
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
          {list.some((f) => f.confirmed === false) && (
            <div className="toolbar">
              <span className="muted">{list.filter((f) => f.confirmed === false).length} 条待确认——确认后才会进入打分（ACC）与问答</span>
              <button className="btn btn-primary" onClick={confirmAll}>全部确认</button>
            </div>
          )}
          <div className="toolbar">
            <input placeholder="实体（自动匹配品牌写法/别名）"
                   value={form.entity} onChange={(e) => setForm({ ...form, entity: e.target.value })} />
            <input placeholder="事实" style={{ minWidth: 200 }} value={form.fact} onChange={(e) => setForm({ ...form, fact: e.target.value })} />
            <select value={form.fact_type} onChange={(e) => setForm({ ...form, fact_type: e.target.value })}>
              {['spec', 'price', 'feature', 'claim'].map((t) => <option key={t}>{t}</option>)}
            </select>
            <input placeholder="来源URL" style={{ minWidth: 160 }} value={form.source_url} onChange={(e) => setForm({ ...form, source_url: e.target.value })} />
            <button className="btn btn-primary" onClick={submit}>录入</button>
          </div>
          {list.length === 0 ? <div className="empty">暂无事实</div> : (
            <div className="kb-pane kb-factlist">
            <table>
              <thead><tr><th>事实</th><th>类型</th><th>确认</th><th /></tr></thead>
              <tbody>{list.map((f) => (
                <tr key={f.fact_id}>
                  <td>{f.fact}</td><td>{f.fact_type}</td>
                  <td>{f.conflict_flag ? <span className="badge badge-gray">冲突</span>
                    : f.confirmed === false ? <span className="badge badge-gray">待确认</span>
                    : <span className="badge badge-blue">已确认</span>}</td>
                  <td>
                    {f.confirmed === false && <button className="btn" onClick={() => confirm(f.fact_id)}>确认</button>}{' '}
                    <button className="btn" onClick={() => delFact(f.fact_id)}>删除</button>
                  </td>
                </tr>))}
              </tbody>
            </table>
            </div>
          )}
        </div>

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