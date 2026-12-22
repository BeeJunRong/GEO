import { useEffect, useState } from 'react';
import { api } from '../api';

interface Sampled {
  snapshot_id: string; question: string; platform_label: string; brand_word: string; total_score: number;
  dimensions: Record<string, any>; acc_items: { category: string; claim: string; verdict: string }[];
  computed_at: string; answer_excerpt: string;
  manual_review?: { agree: boolean; note?: string; reviewed_at?: string; by?: string };
  stale: boolean; // 看过之后又重新打过分
}
interface Stats { platform_label: string; sampled: number; reviewed: number; agree: number; disagree: number; stale: number; agreement_rate: number | null }

const DIM_LABEL: Record<string, string> = {
  mention: '提及', rank_pr: '位次PR', recommend: '推荐度', acc: '事实准确',
};

export default function Inspection() {
  const [list, setList] = useState<Sampled[]>([]);
  const [stats, setStats] = useState<Stats[]>([]);
  const [err, setErr] = useState('');
  const [note, setNote] = useState<Record<string, string>>({});
  const [cat, setCat] = useState<Record<string, string>>({});

  const load = () => {
    api.inspection().then((r) => setList(r as Sampled[])).catch((e) => setErr(String(e)));
    api.inspectionStats().then((r) => setStats(r as Stats[])).catch(() => {});
  };
  useEffect(load, []);

  const review = async (id: string, agree: boolean) => {
    setErr('');
    try { await api.reviewSample(id, agree, note[id] || '', agree ? undefined : cat[id]); load(); } catch (e) { setErr(String(e)); }
  };

  return (
    <div>
      <h1 className="page-title">打分抽检</h1>
      <div className="page-sub">按 snapshot_id 稳定哈希抽 10%；人工核对受控 LLM 档位/抽取名单与原文一致性（机器分值不被回填覆盖）</div>
      {err && <div className="error">{err}</div>}

      {stats.map((s) => (
        <div key={s.platform_label} className="toolbar">
          <b>{s.platform_label}</b>
          <span className="badge badge-purple">抽样 {s.sampled}</span>
          <span className="badge badge-blue">已审 {s.reviewed}</span>
          <span className="badge badge-green">一致 {s.agree}</span>
          <span className="badge badge-gray">不一致 {s.disagree}</span>
          {s.stale > 0 && <span className="badge badge-amber">重新打过分，要再看 {s.stale}</span>}
          <span className="muted">一致率 {s.agreement_rate === null ? '还没有' : `${(s.agreement_rate * 100).toFixed(0)}%`}</span>
        </div>
      ))}

      {list.length === 0 ? <div className="empty">当前产品暂无抽检样本（sample_flag=true）</div> : list.map((s) => (
        <div key={s.snapshot_id} className="card" style={{ maxWidth: 900 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
            <strong>{s.question || s.snapshot_id}</strong>
            <span className="muted">{s.platform_label} · 总分 {s.total_score} · {s.computed_at}</span>
          </div>
          <div className="toolbar" style={{ marginTop: 6 }}>
            {Object.entries(s.dimensions).map(([k, d]) => (
              <span key={k} className="badge badge-gray">
                {DIM_LABEL[k] || k} {d.score}{d.category ? `（${d.category}）` : ''}{d.rank ? ` 位次${d.rank}` : ''}
              </span>
            ))}
          </div>
          {s.acc_items.length > 0 && (
            <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>
              事实点：{s.acc_items.map((f) => `[${f.verdict}] ${f.category}：${f.claim}`).join('；')}
            </div>
          )}
          <details style={{ marginTop: 6 }}>
            <summary className="muted" style={{ cursor: 'pointer' }}>回答摘录（对照原文核验）</summary>
            <div className="muted" style={{ whiteSpace: 'pre-wrap', fontSize: 12, marginTop: 4 }}>{s.answer_excerpt}</div>
          </details>
          <div className="toolbar" style={{ marginTop: 8 }}>
            <input placeholder="备注（可选）" style={{ minWidth: 220 }}
                   value={note[s.snapshot_id] || ''}
                   onChange={(e) => setNote({ ...note, [s.snapshot_id]: e.target.value })} />
            {/* 报表用抽检结果校正推荐率，不一致时必须知道正确的是哪一档 */}
            <select value={cat[s.snapshot_id] || ''} onChange={(e) => setCat({ ...cat, [s.snapshot_id]: e.target.value })}>
              <option value="">不一致时，选正确的推荐程度</option>
              <option value="first">首选</option><option value="recommend">一般推荐</option><option value="backup">备选</option>
              <option value="neutral">只是提到</option><option value="negative">负面</option><option value="not_mentioned">其实没提到</option>
            </select>
            <button className="btn btn-primary" onClick={() => review(s.snapshot_id, true)}>一致</button>
            <button className="btn" onClick={() => review(s.snapshot_id, false)}>不一致</button>
            {s.manual_review && (
              <span className={s.stale ? 'badge badge-amber' : s.manual_review.agree ? 'badge badge-green' : 'badge badge-gray'}>
                {s.stale ? '重新打过分，请再看一次。上次：' : '已审：'}{s.manual_review.agree ? '一致' : '不一致'}{s.manual_review.note ? `（${s.manual_review.note}）` : ''}{s.manual_review.by ? ` · ${s.manual_review.by}` : ''}
              </span>
            )}
          </div>
        </div>
      ))}
    </div>
  );
}
