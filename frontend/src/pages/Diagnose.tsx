import { useEffect, useRef, useState } from 'react';
import { api } from '../api';

interface Gap { report_id: string; question_id: string; question_text?: string; gap_type: string; severity: string; evidence: string; diagnose_number?: number }
interface Round { diagnose_number: number | null; diagnose_run_id: string | null; gaps: number; created_at: string }

export default function Diagnose() {
  const [gaps, setGaps] = useState<Gap[]>([]);
  const [rounds, setRounds] = useState<Round[]>([]);
  const [round, setRound] = useState<number | 'legacy' | undefined>(undefined); // undefined=最新轮，legacy=历史无编号轮
  const [err, setErr] = useState('');
  const [detail, setDetail] = useState<any | null>(null);
  const [shotUrl, setShotUrl] = useState('');
  const [loadingDetail, setLoadingDetail] = useState(false);

  const last = useRef('');
  const load = () => {
    const { version, platform } = api.getRunContext();
    api.gapRounds(version, platform).then((rs) => setRounds(rs)).catch(() => {});
    api.gaps(version, platform, round).then((d) => {
      const s = JSON.stringify(d);
      if (s !== last.current) { last.current = s; setGaps(d); }
    }).catch((e) => setErr(String(e)));
  };
  // 评测运行异步产出缺口：每 5s 自动刷新，新缺口实时出现
  useEffect(() => { load(); const t = setInterval(load, 5000); return () => clearInterval(t); }, [round]);

  const close = () => {
    if (shotUrl) URL.revokeObjectURL(shotUrl);
    setShotUrl('');
    setDetail(null);
  };
  const open = async (id: string) => {
    setErr(''); setLoadingDetail(true);
    if (shotUrl) URL.revokeObjectURL(shotUrl);
    setShotUrl(''); setDetail(null);
    try {
      const data = await api.gapDetail(id);
      setDetail(data);
      if (data.snapshot?.screenshot_url) setShotUrl(await api.gapShotBlob(id));
    } catch (e) { setErr(String(e)); } finally { setLoadingDetail(false); }
  };

  const label = (r: Round) => r.diagnose_number != null ? `第 ${r.diagnose_number} 轮（${r.gaps} 缺口）` : `历史轮（${r.gaps} 缺口）`;

  return (
    <div>
      <h1 className="page-title">缺口诊断</h1>
      {err && <div className="error">{err}</div>}

      <div className="toolbar">
        <select value={round ?? ''} onChange={(e) => {
        const value = e.target.value;
        setRound(value === '' ? undefined : value === 'legacy' ? 'legacy' : +value);
      }}>
          <option value="">最新轮</option>
          {rounds.map((r, i) => (
            <option key={r.diagnose_run_id || i} value={r.diagnose_number ?? 'legacy'}>{label(r)}</option>
          ))}
        </select>
        <span className="badge badge-purple">缺口 {gaps.length}</span>
        {gaps[0]?.diagnose_number != null && <span className="muted">当前：第 {gaps[0].diagnose_number} 轮</span>}
      </div>

      {gaps.length === 0 ? <div className="empty">暂无缺口</div> : (
        <table>
          <thead><tr><th>report_id</th><th>问句</th><th>类型</th><th>严重度</th><th>证据</th><th /></tr></thead>
          <tbody>{gaps.map((g) => (
            <tr key={g.report_id}>
              <td><code>{g.report_id}</code></td>
              <td>{g.question_text || g.question_id}</td>
              <td>{g.gap_type}</td>
              <td>{g.severity}</td>
              <td className="muted">{g.evidence}</td>
              <td><button className="btn" disabled={loadingDetail} onClick={() => open(g.report_id)}>查看</button></td>
            </tr>))}
          </tbody>
        </table>
      )}

      {detail && (
        <div className="modal-mask" onClick={close}>
          <div className="modal" style={{ maxWidth: 860, maxHeight: '86vh', overflow: 'auto' }} onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">
              诊断详情 · {detail.gap_type}（{detail.severity}）
              {detail.diagnose_number != null ? ` · 第 ${detail.diagnose_number} 轮` : ''}
            </div>
            <div style={{ marginBottom: 10 }}>
              <div className="section-label" style={{ padding: '2px 0' }}>完整问题</div>
              <div style={{ fontSize: 14 }}>{detail.question?.text || '（问句已删除）'}</div>
              <div className="muted" style={{ fontSize: 12 }}>
                {detail.question?.question_id}{detail.question?.intent_layer ? ` · 意图层 ${detail.question.intent_layer}` : ''}
              </div>
            </div>
            <div style={{ marginBottom: 10 }}>
              <div className="section-label" style={{ padding: '2px 0' }}>大模型回复（全文）</div>
              {detail.snapshot ? (
                <pre style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word', background: 'rgba(0,0,0,.04)', padding: 10, borderRadius: 8, fontSize: 13, margin: 0, fontFamily: 'inherit' }}>
                  {detail.snapshot.raw_answer_full || '（空）'}
                </pre>
              ) : <div className="muted">（快照不存在）</div>}
            </div>
            {detail.snapshot && (
              <div className="muted" style={{ fontSize: 12, margin: '6px 0' }}>
                采集轮次 {detail.snapshot.collect_round} · {detail.snapshot.platform} ·
                提及={String(detail.snapshot.mentions_brand)} · 位次={detail.snapshot.brand_rank ?? '-'} ·
                推荐档={detail.snapshot.recommend ?? '-'}{detail.snapshot.recommend_method ? `（${detail.snapshot.recommend_method}）` : ''}
              </div>
            )}
            <div>
              <div className="section-label" style={{ padding: '2px 0' }}>截图</div>
              {detail.snapshot?.screenshot_url ? (
                shotUrl ? <img src={shotUrl} alt="采集截图"
                     style={{ maxWidth: '100%', borderRadius: 8, border: '1px solid rgba(0,0,0,.12)' }} />
                  : <div className="muted">截图加载中…</div>
              ) : <div className="muted">（该快照无截图——旧采集未截图；新版采集每题自动截图）</div>}
            </div>
            <div className="muted" style={{ marginTop: 10, fontSize: 12 }}>证据：{detail.evidence}</div>
            <div style={{ marginTop: 12, textAlign: 'right' }}>
              <button className="btn" onClick={close}>关闭</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
