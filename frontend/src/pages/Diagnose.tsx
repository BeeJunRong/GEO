import { useEffect, useRef, useState } from 'react';
import { api, fmtTime, getUser, PLATFORMS, questionText, type Cause } from '../api';
import type { Focus, PageKey } from '../App';
import Specials from '../components/Specials';
import { usePlatform } from '../usePlatform';

interface Gap {
  report_id: string; question_id: string; question_text?: string; gap_type: string; severity: string;
  evidence: string; diagnose_number?: number; cause: Cause;
}
interface Round { diagnose_number: number | null; diagnose_run_id: string | null; gaps: number; collect_round: number | null }

const GAP: Record<string, string> = { visibility: '品牌露出不够', fact_support: '数字没有依据', coverage: '知识库没有资料' };
const SEVERITY: Record<string, [string, string]> = {
  high: ['高', 'badge-red'], med: ['中', 'badge-amber'], low: ['低', 'badge-gray'],
};
const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));
const causeBadge = (c: Cause) => (
  <span className={`badge ${c.stage === 'unknown' ? 'badge-gray' : c.stage === 'external' ? 'badge-amber' : 'badge-red'}`}
        style={{ whiteSpace: 'normal' }}>{c.label}</span>
);

function Resident({ asked, judged, sites }: { asked: number; judged: boolean; sites: [host: string, times: number][] }) {
  return (
    <div className="note-box">
      <b>这道题固定引用的网站</b><span className="muted">（这一轮八成以上的回答都引用）</span>
      {!asked ? <div>这一轮没有拿到来源数据，看不出来。</div>
        : !judged ? <div>只有 {asked} 次回答带来源信息，少于 3 次，无法判断常驻来源。</div>
        : !sites.length ? <div>这道题没有固定引用的网站。</div>
        : sites.map(([host, times]) => <div key={host}>{host}，{asked} 次回答里引用了 {times} 次</div>)}
    </div>
  );
}

/** 选题页里「查没被引用的原因」：一家 AI 一次诊断。 */
export default function Diagnose({ focus, onNavigate }: { focus: Focus | null; onNavigate: (page: PageKey, focus?: Focus) => void }) {
  const [gaps, setGaps] = useState<Gap[] | null>(null);
  const [rounds, setRounds] = useState<Round[]>([]);
  const [round, setRound] = useState<number | undefined>(undefined); // undefined=最新一次，0=早期没记第几次的
  const [platform, setPlatform] = usePlatform(focus?.platform);
  const [err, setErr] = useState('');
  const [detail, setDetail] = useState<any | null>(null);
  const [shotUrl, setShotUrl] = useState('');
  const [ownUrl, setOwnUrl] = useState('');
  const [checking, setChecking] = useState(false);
  const [detailErr, setDetailErr] = useState('');
  const [right, setRight] = useState<string | null>(null); // 判为不对时选的正确原因；null 是还没点「不对」

  const last = useRef('');
  const shown = useRef('');
  shown.current = `${platform} ${round}`;
  const load = () => {
    const asked = shown.current;
    const live = () => shown.current === asked; // 换了平台或轮次，之前的结果就不要了
    api.gapRounds('formal', platform).then((rs) => { if (live()) setRounds(rs); }).catch(() => {});
    api.gaps('formal', platform, round).then((d) => {
      if (!live()) return;
      const s = JSON.stringify(d);
      if (s !== last.current) { last.current = s; setGaps(d); }
    }).catch((e) => setErr(errText(e)));
  };
  // 评测运行异步产出缺口：每 5s 自动刷新，新缺口实时出现
  useEffect(() => { load(); const t = setInterval(load, 5000); return () => clearInterval(t); }, [platform, round]);
  useEffect(() => () => {
    if (shotUrl.startsWith('blob:')) URL.revokeObjectURL(shotUrl);
  }, [shotUrl]);

  const closeDetail = () => {
    if (shotUrl.startsWith('blob:')) URL.revokeObjectURL(shotUrl);
    setDetail(null); setShotUrl('');
  };
  const open = async (id: string) => {
    closeDetail(); setErr(''); setDetailErr(''); setRight(null);
    try {
      const d = await api.gapDetail(id); setDetail(d); setOwnUrl(d.own_url || '');
      if (d.snapshot?.screenshot_url) {
        try { setShotUrl(await api.gapShotBlob(id)); } catch { setShotUrl(''); }
      }
    } catch (e) { setErr(errText(e)); }
  };
  const check = async () => {
    const id = detail.report_id;
    setDetailErr(''); setChecking(true); setRight(null);
    try {
      await api.checkCause(id, ownUrl);
      const now = await api.gapDetail(id);
      setDetail((d: any) => (d?.report_id === id ? now : d)); // 查的过程中可能已经换了一条
      load();
    } catch (e) { setDetailErr(errText(e)); } finally { setChecking(false); }
  };

  const judge = async (ok: boolean, reason?: string) => {
    const id = detail.report_id;
    setDetailErr('');
    try {
      const cause = await api.reviewCause(id, detail.cause.reason, ok, reason);
      setDetail((d: any) => (d?.report_id === id ? { ...d, cause } : d));
      setRight(null); load();
    } catch (e) { setDetailErr(errText(e)); }
  };

  const name = (r: Round) => r.diagnose_number == null ? '更早的诊断'
    : `第 ${r.diagnose_number} 次诊断${r.collect_round ? `，采集第 ${r.collect_round} 轮` : ''}`;
  const now = rounds.find((r) => round === undefined || (r.diagnose_number ?? 0) === round);
  const cause: Cause | undefined = detail?.cause;
  const review = cause?.review;
  const judged = (gaps || []).flatMap((g) => g.cause.review || []);
  const canJudge = ['admin', 'operator'].includes(getUser()?.role || '');
  const canWrite = ['admin', 'editor'].includes(getUser()?.role || '');
  const [fixing, setFixing] = useState('');
  const [msg, setMsg] = useState('');
  const canPlan = ['admin', 'operator', 'editor'].includes(getUser()?.role || '');
  const make = async (kind: 'fact' | 'write') => {
    setDetailErr(''); setMsg('');
    try {
      const t = await api.addTask({ title: `${kind === 'write' ? '写稿' : '补资料'}：${detail.question.text}`.slice(0, 200), kind, question_id: detail.question_id, gap_id: detail.report_id });
      closeDetail(); setMsg(t.reused ? '这个问题已经有没做完的任务，没有重复建，依据记在那一条上，到「首页 › 任务」看' : '任务建好了，到「首页 › 任务」看');
    } catch (e) { setDetailErr(errText(e)); }
  };
  const patch = async (id: string) => {
    setErr(''); setFixing(id);
    try {
      const r = await api.patchContent(id);
      if (r.draft_id && r.status === 'approved') { onNavigate('content', { draft_id: r.draft_id }); return; }
      setErr(`没有改成：${r.message || r.reasons.join('；')}`);
    } catch (e) { setErr(errText(e)); }
    setFixing('');
  };

  return (
    <div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok">{msg}</div>}
      <Specials onNavigate={onNavigate} />

      <div className="toolbar" style={{ marginTop: 16 }}>
        <select aria-label="AI 平台" value={platform} onChange={(e) => { setPlatform(e.target.value); setRound(undefined); setGaps(null); last.current = ''; }}>
          {PLATFORMS.map(([k, label]) => <option key={k} value={k}>{label}</option>)}
        </select>
        <select aria-label="第几次诊断" value={round ?? ''} onChange={(e) => setRound(e.target.value === '' ? undefined : +e.target.value)}>
          <option value="">最新一次</option>
          {rounds.map((r, i) => (
            <option key={r.diagnose_run_id || i} value={r.diagnose_number ?? 0}>{name(r)}（{r.gaps} 个缺口）</option>
          ))}
        </select>
        {gaps && <span className="muted">共 {gaps.length} 个缺口{now && `，${name(now)}`}。原因已抽查 {judged.length} 条，对 {judged.filter((r) => r.ok).length} 条</span>}
      </div>

      {!gaps ? <div className="empty">{err ? '没有取到数据' : '正在读取…'}</div> : gaps.length === 0 ? <div className="empty">{rounds.length ? '这次诊断没有发现缺口' : '这个平台还没有诊断过'}</div> : (
        <table>
          <thead><tr><th>问题</th><th>缺口</th><th>严重程度</th><th>没被引用的原因</th><th>依据</th><th /></tr></thead>
          <tbody>{gaps.map((g) => (
            <tr key={g.report_id} className={g.question_id === focus?.question_id ? 'row-focus' : undefined}>
              <td>{questionText(g.question_id, g.question_text)}</td>
              <td style={{ whiteSpace: 'nowrap' }}>{GAP[g.gap_type] || g.gap_type}</td>
              <td><span className={`badge ${SEVERITY[g.severity]?.[1] || 'badge-gray'}`}>{SEVERITY[g.severity]?.[0] || g.severity}</span></td>
              <td>{causeBadge(g.cause)}{g.cause.review && <div className="muted" style={{ fontSize: 12 }}>抽查：{g.cause.review.ok ? '对' : '不对'}</div>}</td>
              <td className="muted">{g.cause.evidence[0]?.text || g.evidence}{g.cause.evidence.length > 1 && `（共 ${g.cause.evidence.length} 条）`}</td>
              <td><div className="row-acts" style={{ justifyContent: 'flex-end' }}>
                {canWrite && g.cause.patchable && g.question_text && <button className="btn btn-primary" disabled={!!fixing} onClick={() => patch(g.report_id)}>{fixing === g.report_id ? '正在改…' : '只改这一段'}</button>}
                <button className="btn" onClick={() => open(g.report_id)}>查看</button></div></td>
            </tr>))}
          </tbody>
        </table>
      )}

      {detail && cause && (
        <div className="modal-mask" onClick={closeDetail}>
          <div className="modal modal-wide" style={{ width: 860 }} onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">{questionText(detail.question_id, detail.question?.text)}</div>
            <div className="muted" style={{ fontSize: 13 }}>
              {GAP[detail.gap_type] || detail.gap_type}：{detail.evidence}
            </div>
            {detail.question?.text && <button className="btn" style={{ marginTop: 10 }} onClick={() => onNavigate('where', { question_id: detail.question_id })}>看这个问题去哪发</button>}
            {canWrite && detail.question?.text && <button className="btn" style={{ margin: '10px 0 0 8px' }} onClick={() => onNavigate('content', { question_id: detail.question_id })}>写一篇新的</button>}
            {canPlan && detail.question?.text && <><button className="btn" style={{ margin: '10px 0 0 8px' }} onClick={() => make('fact')}>建补资料任务</button>
              <button className="btn" style={{ margin: '10px 0 0 8px' }} onClick={() => make('write')}>建写稿任务</button></>}

            <h3>为什么没被引用</h3>
            {canJudge && <form className="toolbar" onSubmit={(e) => { e.preventDefault(); check(); }}>
              <input aria-label="自己的页面网址" placeholder="回答这个问题的自己的页面网址，https://…" style={{ flex: 1, minWidth: 260 }}
                     value={ownUrl} disabled={checking} onChange={(e) => setOwnUrl(e.target.value)} />
              <button className="btn btn-primary" disabled={checking || !ownUrl.trim()}>{checking ? '正在查，最长四分多钟…' : '查原因'}</button>
            </form>}
            {detailErr && <div className="error">{detailErr}</div>}
            <div className="note-box">
              {causeBadge(cause)}
              <div style={{ marginTop: 6 }}><b>怎么办：</b>{cause.advice}</div>
            </div>
            {detail.resident && <Resident {...detail.resident} />}
            {cause.stage !== 'unknown' && (canJudge || review) && (
              <div className="note-box">
                <b>抽查：</b>{!review ? '这条原因判得对不对，还没有人看过。'
                  : `${review.by} ${fmtTime(review.at)} 判为${review.ok ? '对' : `不对，${review.label ? `应该是「${review.label}」` : '说不清应该是哪一种'}`}。`}
                {canJudge && (
                  <div style={{ marginTop: 6 }}>
                    <button className="btn" onClick={() => judge(true)}>判得对</button>{' '}
                    <button className="btn" onClick={() => setRight('')}>判得不对</button>
                    {right !== null && <>{' '}
                      <select aria-label="正确的原因" value={right} onChange={(e) => setRight(e.target.value)}>
                        <option value="">说不清应该是哪一种</option>
                        {Object.entries(detail.reasons as Record<string, string>).filter(([k]) => k !== cause.reason)
                          .map(([k, label]) => <option key={k} value={k}>{label}</option>)}
                      </select>{' '}
                      <button className="btn btn-primary" onClick={() => judge(false, right)}>保存</button>
                    </>}
                  </div>
                )}
              </div>
            )}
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
              <pre className="note-box" translate={detail.snapshot.raw_answer_full ? 'no' : 'yes'} style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', margin: 0, fontFamily: 'inherit' }}>
                {detail.snapshot.raw_answer_full || '（空）'}
              </pre>
            ) : <div className="muted">没有对应的回答</div>}

            <h3>截图</h3>
            {detail.snapshot?.screenshot_url ? (
              shotUrl ? <img src={shotUrl} alt="采集时的页面截图"
                   style={{ maxWidth: '100%', borderRadius: 8, border: '1px solid var(--hairline)' }} />
                : <div className="muted">截图加载中…</div>
            ) : <div className="muted">这次采集没有截图</div>}
            <div style={{ marginTop: 14, textAlign: 'right' }}>
              <button className="btn" onClick={closeDetail}>关闭</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
