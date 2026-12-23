import { useEffect, useRef, useState } from 'react';
import { api, getUser, type EvidenceImport, type EvidenceRow, type FormRow } from '../api';

const STATE: Record<EvidenceRow['state'], [string, string]> = {
  todo: ['待客户补', 'badge-gray'], wait: ['待确认', 'badge-amber'], ready: ['可以重写', 'badge-green'],
};
const FOUND: Record<string, string> = { checklist: '资料清单里没有', draft: '写稿时发现', patch: '改页面时发现', acc: '打分时发现' };
const RESULT: Record<FormRow['state'], [string, string]> = {
  new: ['会导入', 'badge-green'], dup: ['已经有了', 'badge-gray'], empty: ['没有填', 'badge-gray'],
  unknown: ['编号不认识', 'badge-red'], bad: ['不能导入', 'badge-red'],
};
const TOP = 20;
const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** 缺证据清单：导出给客户填，先预览再导入，确认后重写。refresh 变了就重新读，onRewrite 在排好队以后调用。 */
export default function Evidence({ refresh, onRewrite }: { refresh: number; onRewrite: () => void }) {
  const role = getUser()?.role || '';
  const canFill = ['admin', 'operator', 'fact_reviewer'].includes(role);
  const canRewrite = ['admin', 'editor'].includes(role);
  const canDelete = role !== 'editor';
  const [rows, setRows] = useState<EvidenceRow[]>([]);
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');
  const [busy, setBusy] = useState(false);
  const [all, setAll] = useState(false);
  const [preview, setPreview] = useState<{ file: File; res: EvidenceImport } | null>(null);
  const picker = useRef<HTMLInputElement>(null);

  const load = () => api.evidence().then((r) => setRows(r.rows));
  useEffect(() => { load().catch((e) => setErr(errText(e))); }, [refresh]);

  const act = async (fn: () => Promise<unknown>) => {
    setErr(''); setMsg(''); setBusy(true);
    try { await fn(); } catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  };
  const pick = (file?: File) => {
    if (picker.current) picker.current.value = ''; // 改好同一个文件再选一次也要能触发
    if (file) act(async () => setPreview({ file, res: await api.importEvidence(file, false) }));
  };
  const confirm = () => act(async () => {
    const r = await api.importEvidence(preview!.file, true);
    setPreview(null);
    setMsg(r.added ? `导入了 ${r.added} 条，现在是「待确认」。审核员在「品牌资料 › 知识库」确认后才能用。` : '没有新的内容要导入。');
    await load();
  });
  const rewrite = (keys: string[]) => act(async () => {
    const r = await api.rewriteEvidence(keys);
    setMsg([r.queued ? `${r.queued} 篇已经排队重写，进度看「优化 › 稿件」。` : '没有排队重写。',
      ...r.skipped.map((s) => `${s.question ? `「${s.question}」` : ''}${s.why}`)].join('\n'));
    onRewrite();
  });
  const ready = rows.filter((r) => r.state === 'ready').map((r) => r.key);
  const n = preview?.res.counts.new || 0;

  return <>
    <h2>要客户补的</h2>
    <div className="muted" style={{ marginBottom: 12 }}>写稿、改页面和打分时发现缺的资料，影响问题多的排在前面。导出表格给客户填，填好再导回来，确认后重写对应的稿。</div>
    {err && <div className="error">{err}</div>}
    {msg && <div className="card draft-text" style={{ marginBottom: 14 }}>{msg}</div>}
    <div className="toolbar">
      <button className="btn" disabled={busy || !rows.some((r) => r.state === 'todo')} onClick={() => act(api.exportEvidence)}>导出表格</button>
      {canFill && <>
        <input ref={picker} type="file" accept=".xlsx" hidden aria-label="填好的表格" onChange={(e) => pick(e.target.files?.[0])} />
        <button className="btn" disabled={busy} onClick={() => picker.current?.click()}>导入填好的表格</button>
      </>}
      {canRewrite && ready.length > 0 && <button className="btn btn-primary" disabled={busy} onClick={() => rewrite(ready)}>重写对应的稿（{ready.length} 项）</button>}
    </div>
    {rows.length === 0 ? <div className="empty">没有要补的资料</div> : (
      <div className="table-scroll"><table><thead><tr><th>缺什么</th><th>为什么要</th><th>影响的问题</th><th>到哪一步</th><th /></tr></thead>
        <tbody>{rows.slice(0, all ? undefined : TOP).map((r) => (
          <tr key={r.key}>
            <td>{r.need}<div className="muted">{FOUND[r.source || 'draft']}</div></td>
            <td className="muted">{r.why}</td>
            <td>{!r.count ? <span className="muted">—</span> : <details><summary>{r.count} 个</summary>{r.questions.map((q, i) => <div key={i} className="muted">{q.text || '找不到原来的问题'}</div>)}</details>}</td>
            <td><span className={`badge ${STATE[r.state][1]}`}>{STATE[r.state][0]}</span></td>
            <td><div className="row-acts" style={{ justifyContent: 'flex-end' }}>
              {canRewrite && r.state === 'ready' && <button className="btn" disabled={busy} onClick={() => rewrite([r.key])}>重写</button>}
              {canDelete && <button className="btn" disabled={busy} onClick={() => act(async () => { for (const id of r.pending_ids) await api.delPending(id); await load(); })}>删除</button>}
            </div></td>
          </tr>))}
        </tbody></table></div>
    )}
    {rows.length > TOP && !all && <button className="btn" style={{ marginTop: 10 }} onClick={() => setAll(true)}>显示全部 {rows.length} 项</button>}

    {preview && (
      <div className="modal-mask"><div className="modal modal-wide">
        <div className="modal-head">导入前先看一遍：{preview.file.name}</div>
        {err && <div className="error">{err}</div>}
        <div className="muted">导入后都是「待确认」，审核员确认前不会用来写稿、打分和问答。</div>
        <div className="table-scroll" style={{ marginTop: 12 }}><table><thead><tr><th>第几行</th><th>缺的资料</th><th>会存成的事实</th><th>出处</th><th>怎么处理</th></tr></thead>
          <tbody>{preview.res.rows.map((r, i) => (
            <tr key={i}><td>{r.line}</td><td>{r.need || r.key}</td><td>{r.fact}</td><td className="muted">{r.source}</td>
              <td><span className={`badge ${RESULT[r.state][1]}`}>{RESULT[r.state][0]}</span>{r.why && <div className="muted">{r.why}</div>}</td></tr>))}
          </tbody></table></div>
        <div className="toolbar" style={{ margin: '14px 0 0', justifyContent: 'flex-end' }}>
          <button className="btn" disabled={busy} onClick={() => setPreview(null)}>不导入</button>
          <button className="btn btn-primary" disabled={busy || !n} onClick={confirm}>{n ? `导入 ${n} 条` : '没有能导入的'}</button>
        </div>
      </div></div>
    )}
  </>;
}
