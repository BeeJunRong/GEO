import { useEffect, useState } from 'react';
import { api, BY_HAND, PLATFORMS, type ImportRow, type ImportView } from '../api';
import { usePlatform } from '../usePlatform';

const REASONS = { none: '没有引用（回答里确实没有）', unknown: '没记下来（有没有不清楚）' };
const label = (id: string) => PLATFORMS.find(([k]) => k === id)![1];
const nowInBeijing = () => new Date(Date.now() + 8 * 3600e3).toISOString().slice(0, 16).replace('T', ' ');

/** 填一条，或者改表格里的一行。 */
function RowForm({ view, row, busy, onSave, onClose }:
  { view: ImportView; row: ImportRow; busy: boolean; onSave: (r: ImportRow) => void; onClose: () => void }) {
  const [r, setR] = useState(row);
  const set = (part: Partial<ImportRow>) => setR({ ...r, ...part });
  const known = view.questions.some((q) => q.question_id === row.question_id);
  return (
    <div className="modal-mask" onClick={onClose}>
      <div className="modal modal-wide" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">{known ? `${row.question} · 第 ${row.repeat} 次` : `第 ${row.line} 行`}</div>
        <div className="fact-edit">
          {row.problems.map((p) => <div className="error" key={p}>{p}</div>)}
          {(!known || row.repeat < 1 || row.repeat > view.repeats) && (
            <label>这是哪道题、第几次
              <span className="toolbar">
                <select value={r.question_id} onChange={(e) => set({ question_id: e.target.value })}>
                  <option value={row.question_id}>{known ? row.question : '请选择'}</option>
                  {view.questions.map((q) => <option key={q.question_id} value={q.question_id}>{q.text}</option>)}
                </select>
                <select value={r.repeat} onChange={(e) => set({ repeat: Number(e.target.value) })}>
                  {[...new Set([row.repeat, ...Array.from({ length: view.repeats }, (_, i) => i + 1)])].map((n) => <option key={n} value={n}>第 {n} 次</option>)}
                </select>
              </span>
            </label>
          )}
          <label>回答全文（照原文贴，不改写）
            <textarea rows={12} value={r.text} onChange={(e) => set({ text: e.target.value })} />
          </label>
          <label>引用的网址（一行一个，只收 http 和 https）
            <textarea rows={4} value={r.urls} onChange={(e) => set({ urls: e.target.value })} />
          </label>
          <label>没有网址时选原因
            <select value={r.no_urls in REASONS ? r.no_urls : ''} onChange={(e) => set({ no_urls: e.target.value as ImportRow['no_urls'] })}>
              <option value="">上面填了网址，不用选</option>
              {Object.entries(REASONS).map(([k, text]) => <option key={k} value={k}>{text}</option>)}
            </select>
          </label>
          <label>提问时间（北京时间，例如 2026-01-05 14:30）
            <span className="toolbar">
              <input value={r.asked_at} onChange={(e) => set({ asked_at: e.target.value })} />
              <button type="button" className="btn" onClick={() => set({ asked_at: nowInBeijing() })}>填现在</button>
            </span>
          </label>
          <label>提问人（账号名或内部编号）
            <input value={r.asked_by} maxLength={50} onChange={(e) => set({ asked_by: e.target.value })} />
          </label>
        </div>
        <div className="toolbar run-actions">
          <button className="btn btn-primary" disabled={busy || !r.text.trim()} onClick={() => onSave({ ...r, no_urls: r.no_urls in REASONS ? r.no_urls : '' })}>存下来</button>
          <button className="btn" onClick={onClose}>不改了</button>
        </div>
      </div>
    </div>
  );
}

/** 由人在网页上问完，把回答录进来：下载表格填好传回，或者一条条粘贴。确认后和自动采集走同一条路。 */
export default function ManualImport({ onDone }: { onDone: () => Promise<unknown> }) {
  const [shared, share] = usePlatform();
  const [platform, setPlatform] = useState(BY_HAND.includes(shared) ? shared : BY_HAND[0]);
  const [repeats, setRepeats] = useState(5);
  const [open, setOpen] = useState(false);
  const [view, setView] = useState<ImportView | null>(null);
  const [row, setRow] = useState<ImportRow | null>(null);
  const [who, setWho] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');

  const doing = async (fn: () => Promise<unknown>) => {
    setBusy(true); setErr(''); setMsg('');
    try { await fn(); } catch (e) { setErr(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };
  const show = (v: ImportView) => { setView(v); setRepeats(v.repeats); };
  const load = (p: string, n: number) => doing(async () => { setView(null); show(await api.importDraft(p, n)); });
  useEffect(() => { if (open) load(platform, repeats); }, [open, platform]);

  const pick = (p: string) => { setPlatform(p); share(p); };
  const changeRepeats = (n: number) => (view?.rows.length
    ? doing(async () => show(await api.importSave(platform, n, [], []))) : load(platform, n));
  const upload = (file?: File) => {
    if (!file || (view?.rows.length && !window.confirm(`页面上已经填了 ${view.rows.length} 条，用这个文件换掉吗？`))) return;
    doing(async () => show(await api.importFile(platform, file)));
  };
  const save = (r: ImportRow) => doing(async () => {
    show(await api.importSave(platform, repeats, [{
      key: r.key, question_id: r.question_id, repeat: r.repeat, text: r.text, urls: r.urls, no_urls: r.no_urls, asked_at: r.asked_at, asked_by: r.asked_by,
    }], []));
    setWho(r.asked_by); setRow(null);
  });
  const drop = (r: ImportRow) => {
    if (window.confirm('去掉这一行？')) doing(async () => show(await api.importSave(platform, repeats, [], [r.key!])));
  };
  const confirm = () => {
    const lack = view!.missing.length;
    if (!window.confirm(lack ? `还缺 ${lack} 条，会按没采到处理，之后不能再补进这一轮。现在就导入吗？` : `导入这 ${view!.filled} 条回答，作为新的一轮？`)) return;
    doing(async () => {
      const job = await api.importConfirm(view!.job_id!, view!.rev);
      setMsg(`已经排队，这是${job.platform_label}的第 ${job.collect_round} 轮。存好以后接着打分、诊断、出报表`);
      setView(await api.importDraft(platform, repeats));
      await onDone();
    });
  };

  const bad = view?.rows.filter((r) => r.problems.length) ?? [];
  const at = (qid: string, n: number) => view!.rows.find((r) => r.question_id === qid && r.repeat === n);
  const blank = (question_id: string, question: string, repeat: number): ImportRow =>
    ({ key: null, line: null, question_id, question, repeat, text: '', urls: '', no_urls: '', asked_at: '', asked_by: who, problems: [] });
  return (
    <details className="card" style={{ marginBottom: 18 }} onToggle={(e) => { if (e.target === e.currentTarget) setOpen(e.currentTarget.open); }}>
      <summary style={{ cursor: 'pointer' }}>手动导入：没有接口密钥、豆包没人登录时，人在网页上问完，把回答录进来</summary>
      <p className="muted">
        每个问题都新开一个对话再问。填好表格传回来，或者在下面一条条粘贴，两种可以混着用。没确认之前不会入库，填了一半会留 7 天。
      </p>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok">{msg}</div>}
      <div className="toolbar">
        <select value={platform} disabled={busy} onChange={(e) => pick(e.target.value)}>
          {BY_HAND.map((p) => <option key={p} value={p}>{label(p)}</option>)}
        </select>
        <select value={repeats} disabled={busy} onChange={(e) => changeRepeats(Number(e.target.value))}>
          {Array.from({ length: 10 }, (_, i) => i + 1).map((n) => <option key={n} value={n}>每题问 {n} 次</option>)}
        </select>
        <button className="btn" disabled={busy} onClick={() => doing(() => api.importTemplate(platform, repeats, `手动导入-${label(platform)}-每题${repeats}次.xlsx`))}>下载表格</button>
        <label className="btn">上传填好的表格
          <input type="file" accept=".xlsx,.csv,.txt" hidden disabled={busy}
                 onChange={(e) => { upload(e.target.files?.[0]); e.target.value = ''; }} />
        </label>
      </div>
      {view && !view.questions.length && <div className="empty">标准库里还没有问题，请先到「题库」确认问题</div>}
      {view && view.questions.length > 0 && (
        <>
          <p>应该有 {view.total} 条，填好 {view.filled} 条，缺 {view.missing.length} 条{view.problems > 0 && <b>，{view.problems} 行有问题，改好才能导入</b>}</p>
          {view.notes.map((n) => <div className="muted" key={n}>· {n}</div>)}
          {bad.length > 0 && (
            <div className="table-scroll"><table>
              <thead><tr><th>行</th><th>题目</th><th>问题</th><th>操作</th></tr></thead>
              <tbody>{bad.map((r) => (
                <tr key={r.key}>
                  <td>{r.line ? `第 ${r.line} 行` : '页面上填的'}</td>
                  <td>{r.question || '（没有题目）'}{r.repeat > 0 && ` · 第 ${r.repeat} 次`}</td>
                  <td>{r.problems.map((p) => <div key={p}>{p}</div>)}</td>
                  <td><div className="row-acts">
                    <button className="btn" disabled={busy} onClick={() => setRow(r)}>改</button>
                    <button className="btn" disabled={busy} onClick={() => drop(r)}>去掉</button>
                  </div></td>
                </tr>))}
              </tbody>
            </table></div>
          )}
          <div className="table-scroll" style={{ maxHeight: 420, overflow: 'auto' }}><table>
            <thead><tr><th>题目</th><th>点开填写或修改</th></tr></thead>
            <tbody>{view.questions.map((q) => (
              <tr key={q.question_id}>
                <td>{q.text}</td>
                <td><div className="row-acts">
                  {Array.from({ length: view.repeats }, (_, i) => i + 1).map((n) => {
                    const r = at(q.question_id, n);
                    const [state, badge] = !r ? ['缺', 'badge-gray'] : r.problems.length ? ['有问题', 'badge-amber'] : ['已填', 'badge-green'];
                    return <button key={n} className="btn" disabled={busy} onClick={() => setRow(r ?? blank(q.question_id, q.text, n))}>
                      第 {n} 次 <span className={`badge ${badge}`}>{state}</span></button>;
                  })}
                </div></td>
              </tr>))}
            </tbody>
          </table></div>
          <div className="toolbar run-actions">
            <button className="btn btn-primary" disabled={busy || !view.filled || view.problems > 0} onClick={confirm}>确认导入</button>
            <span className="muted">导入后是新的一轮，不会写进以前的轮次</span>
          </div>
        </>
      )}
      {row && <RowForm view={view!} row={row} busy={busy} onSave={save} onClose={() => setRow(null)} />}
    </details>
  );
}
