import { useEffect, useRef, useState } from 'react';
import { api, type Cause } from '../api';

interface Gap {
  report_id: string; question_id: string; question_text?: string; gap_type: string; severity: string;
  evidence: string; diagnose_number?: number; cause: Cause;
}
interface Round { diagnose_number: number | null; diagnose_run_id: string | null; gaps: number; created_at: string }

const GAP: Record<string, string> = { visibility: '品牌露出不够', fact_support: '数字没有依据', coverage: '知识库没有资料' };
const SEVERITY: Record<string, [string, string]> = {
  high: ['高', 'badge-red'], med: ['中', 'badge-amber'], low: ['低', 'badge-gray'],
};
const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));
const causeBadge = (c: Cause) => (
  <span className={`badge ${c.stage === 'unknown' ? 'badge-gray' : c.stage === 'external' ? 'badge-amber' : 'badge-red'}`}
        style={{ whiteSpace: 'normal' }}>{c.label}</span>
);

export default function Diagnose() {
  const [gaps, setGaps] = useState<Gap[] | null>(null);
  const [rounds, setRounds] = useState<Round[]>([]);
  const [round, setRound] = useState<number | undefined>(undefined); // undefined=最新轮
  const [err, setErr] = useState('');
  const [detail, setDetail] = useState<any | null>(null);
  const [ownUrl, setOwnUrl] = useState('');
  const [checking, setChecking] = useState(false);
  const [detailErr, setDetailErr] = useState('');

  const last = useRef('');
  const load = () => {
    api.gapRounds().then((rs) => setRounds(rs)).catch(() => {});
    api.gaps('formal', 'doubao', round).then((d) => {
      const s = JSON.stringify(d);
      if (s !== last.current) { last.current = s; setGaps(d); }
    }).catch((e) => setErr(errText(e)));
  };
  // 评测运行异步产出缺口：每 5s 自动刷新，新缺口实时出现
  useEffect(() => { load(); const t = setInterval(load, 5000); return () => clearInterval(t); }, [round]);

  const open = async (id: string) => {
    setErr(''); setDetailErr('');
    try { const d = await api.gapDetail(id); setDetail(d); setOwnUrl(d.own_url || ''); }
    catch (e) { setErr(errText(e)); }
  };
  const check = async () => {
    const id = detail.report_id;
    setDetailErr(''); setChecking(true);
    try {
      const cause = await api.checkCause(id, ownUrl);
      setDetail((d: any) => (d?.report_id === id ? { ...d, cause } : d)); // 查的过程中可能已经换了一条
      load();
    } catch (e) { setDetailErr(errText(e)); } finally { setChecking(false); }
  };

  const label = (r: Round) => r.diagnose_number != null ? `第 ${r.diagnose_number} 轮（${r.gaps} 个缺口）` : `更早的一轮（${r.gaps} 个缺口）`;
  const cause: Cause | undefined = detail?.cause;

  return (
    <div>
      <h1 className="page-title">缺口诊断</h1>
      <div className="page-sub">哪些问题大模型没有提到我们。点「查看」填上自己的页面，查一查为什么没被引用。</div>
      {err && <div className="error">{err}</div>}

      <div className="toolbar">
        <select aria-label="第几轮" value={round ?? ''} onChange={(e) => setRound(e.target.value === '' ? undefined : +e.target.value)}>
          <option value="">最新一轮</option>
          {rounds.map((r, i) => (
            <option key={r.diagnose_run_id || i} value={r.diagnose_number ?? ''}>{label(r)}</option>
          ))}
        </select>
        {gaps && <span className="muted">共 {gaps.length} 个缺口{gaps[0]?.diagnose_number != null && `，第 ${gaps[0].diagnose_number} 轮`}</span>}
      </div>

      {!gaps ? <div className="empty">{err ? '没有取到数据' : '正在读取…'}</div> : gaps.length === 0 ? <div className="empty">这一轮没有缺口</div> : (
        <table>
          <thead><tr><th>问题</th><th>缺口</th><th>严重程度</th><th>没被引用的原因</th><th>依据</th><th /></tr></thead>
          <tbody>{gaps.map((g) => (
            <tr key={g.report_id}>
              <td>{g.question_text || '（整套问题）'}</td>
              <td style={{ whiteSpace: 'nowrap' }}>{GAP[g.gap_type] || g.gap_type}</td>
              <td><span className={`badge ${SEVERITY[g.severity]?.[1] || 'badge-gray'}`}>{SEVERITY[g.severity]?.[0] || g.severity}</span></td>
              <td>{causeBadge(g.cause)}</td>
              <td className="muted">{g.cause.evidence[0]?.text || g.evidence}{g.cause.evidence.length > 1 && `（共 ${g.cause.evidence.length} 条）`}</td>
              <td><button className="btn" onClick={() => open(g.report_id)}>查看</button></td>
            </tr>))}
          </tbody>
        </table>
      )}

      {detail && cause && (
        <div className="modal-mask" onClick={() => setDetail(null)}>
          <div className="modal modal-wide" style={{ width: 860 }} onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">{detail.question?.text || '（问题已删除）'}</div>
            <div className="muted" style={{ fontSize: 13 }}>
              {GAP[detail.gap_type] || detail.gap_type}：{detail.evidence}
            </div>

            <h3>为什么没被引用</h3>
            <form className="toolbar" onSubmit={(e) => { e.preventDefault(); check(); }}>
              <input aria-label="自己的页面网址" placeholder="回答这个问题的自己的页面网址，https://…" style={{ flex: 1, minWidth: 260 }}
                     value={ownUrl} disabled={checking} onChange={(e) => setOwnUrl(e.target.value)} />
              <button className="btn btn-primary" disabled={checking || !ownUrl.trim()}>{checking ? '正在查，约一分钟…' : '查原因'}</button>
            </form>
            {detailErr && <div className="error">{detailErr}</div>}
            <div className="note-box">
              {causeBadge(cause)}
              <div style={{ marginTop: 6 }}><b>怎么办：</b>{cause.advice}</div>
            </div>
            {cause.evidence.map((e, i) => (
              <div key={i} className="note-box">
                {e.text}
                {e.own_quote && <div className="quote">我们的页面：{e.own_quote}</div>}
                {e.quote && <div className="quote">{e.own_quote || cause.reason === 'missing_info' ? '被引用的页面' : '原文'}：{e.quote}</div>}
                {e.url && <div><a href={e.url} target="_blank" rel="noreferrer">打开这个页面</a></div>}
              </div>
            ))}
            {cause.checked_at && <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>
              这是和这一轮被引用的页面对比得出的判断，不保证改了就会被引用。
            </div>}

            <h3>大模型的回答</h3>
            {detail.snapshot ? (
              <pre className="note-box" style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', margin: 0, fontFamily: 'inherit' }}>
                {detail.snapshot.raw_answer_full || '（空）'}
              </pre>
            ) : <div className="muted">没有对应的回答</div>}

            <h3>截图</h3>
            {detail.snapshot?.screenshot_url ? (
              <img src={api.gapShotUrl(detail.report_id)} alt="采集时的页面截图"
                   style={{ maxWidth: '100%', borderRadius: 8, border: '1px solid var(--hairline)' }} />
            ) : <div className="muted">这次采集没有截图</div>}
            <div style={{ marginTop: 14, textAlign: 'right' }}>
              <button className="btn" onClick={() => setDetail(null)}>关闭</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
