import { useEffect, useState } from 'react';
import { api, fmtTime, type FourWeeks, type Plan, type PlanKind } from '../api';
import { errText } from './ui';

const WEEK = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
const TEXT: Record<PlanKind, { title: string; empty: string; note: string }> = {
  collect: { title: '定时采集', empty: '没有定时，都要人来点。平台接好以后才能加。', note: '周计划包含固定题和对照题。同一平台安排了月度全量采集时，当周跳过重点题采集，问完接着打分、出报表。次数和费用的上限照样管用；没有填价格的，费用算不出来，也会照问。' },
  report: { title: '定时出报告', empty: '没有定时，都要人来点', note: '到点出好上一期的草稿，并在通知群里说一声。管理员审核通过后，客户才看得到。' },
  write: { title: '定时写稿', empty: '没有定时，都要人来点', note: '到点从上面的表里挑最该写、还没动手的问题，排队写成草稿，仍然要两个人审过才能发。攒了 20 篇没审完就先停，审完再接着写。' },
};

type Choice = { id: string; label: string };

function Add({ kind, platforms, formats, onDone, onClose }: { kind: PlanKind; platforms: Choice[]; formats: Choice[]; onDone: () => void; onClose: () => void }) {
  const [f, setF] = useState({ every: 'week', at_day: 0, hour: kind === 'collect' ? 3 : 8, platform: platforms[0]?.id ?? '', scope: 'priority', repeats: 3, format: formats[0]?.id ?? '', count: 1 });
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const go = async (e: React.FormEvent) => {
    e.preventDefault(); setErr(''); setBusy(true);
    try { await api.addPlan({ ...f, kind }); onDone(); } catch (x) { setErr(errText(x)); setBusy(false); }
  };
  return (
    <form className="toolbar plan-form" onSubmit={go}>
      {kind === 'collect' && <>
        <select aria-label="问哪个 AI" value={f.platform} onChange={(e) => setF({ ...f, platform: e.target.value })}>{platforms.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}</select>
        <select aria-label="问哪些问题" value={f.scope} onChange={(e) => setF({ ...f, scope: e.target.value })}>
          <option value="priority">重点题（固定和对照）</option><option value="standard">全部问题</option><option value="no_brand">不含品牌名的问题</option><option value="quick">每类随机抽 2 题</option></select>
        <span className="muted">每题问 3 次</span>
      </>}
      {kind === 'write' && <>
        <select aria-label="写哪种稿" value={f.format} onChange={(e) => setF({ ...f, format: e.target.value })}>{formats.map((x) => <option key={x.id} value={x.id}>{x.label}</option>)}</select>
        <select aria-label="每次几篇" value={f.count} onChange={(e) => setF({ ...f, count: Number(e.target.value) })}>{[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>每次 {n} 篇</option>)}</select>
      </>}
      <select aria-label="多久一次" value={f.every} onChange={(e) => setF({ ...f, every: e.target.value, scope: e.target.value === 'week' ? 'priority' : 'standard', at_day: e.target.value === 'month' ? 1 : 0 })}>
        <option value="day">{kind === 'report' ? '每天，日报' : '每天'}</option><option value="week">{kind === 'report' ? '每周，周报' : '每周'}</option><option value="month">{kind === 'report' ? '每月，月报' : '每月'}</option></select>
      {f.every !== 'day' && <select aria-label="哪一天" value={f.at_day} onChange={(e) => setF({ ...f, at_day: Number(e.target.value) })}>
        {f.every === 'week' ? WEEK.map((d, i) => <option key={d} value={i}>{d}</option>) : Array.from({ length: 28 }, (_, i) => <option key={i} value={i + 1}>{i + 1} 号</option>)}</select>}
      <select aria-label="几点" value={f.hour} onChange={(e) => setF({ ...f, hour: Number(e.target.value) })}>{Array.from({ length: 24 }, (_, i) => <option key={i} value={i}>{i} 点</option>)}</select>
      <button className="btn btn-primary" disabled={busy}>加上</button>
      <button type="button" className="btn" onClick={onClose}>取消</button>
      {err && <div className="error">{err}</div>}
    </form>
  );
}

/** 按打开的计划算，四周大约要问多少次。 */
function Budget({ f }: { f: FourWeeks }) {
  if (!f.platforms.length) return null;
  return <details className="fold" open><summary>四周大约要问 {f.four_weeks} 次：普通的 3 周每周 {f.priority_week} 次，有全量的那周 {f.full_week} 次</summary>
    <div className="table-scroll"><table><thead><tr><th>渠道</th><th>普通一周</th><th>有全量的一周</th><th>四周合计</th></tr></thead><tbody>
      {f.platforms.map((p) => <tr key={p.platform}><td>{p.label}</td><td>{p.priority_week}</td><td>{p.full_week}</td><td>{p.four_weeks}</td></tr>)}</tbody></table></div>
    {f.warnings.map((w) => <div key={w} className="warn">{w}</div>)}</details>;
}

/** 定时计划：到点自己做，不用人来点。采集、日周月报、选题三页各放一块。 */
export default function Plans({ kind, platforms = [], formats = [] }: { kind: PlanKind; platforms?: Choice[]; formats?: Choice[] }) {
  const [v, setV] = useState<{ worker_alive: boolean; plans: Plan[] } | null>(null);
  const [weeks, setWeeks] = useState<FourWeeks | null>(null);
  const [adding, setAdding] = useState(false);
  const [err, setErr] = useState('');
  const load = () => { api.plans(kind).then(setV).catch((e) => setErr(errText(e))); if (kind === 'collect') api.fourWeeks().then(setWeeks).catch(() => setWeeks(null)); };
  useEffect(load, [kind]);
  const act = async (fn: () => Promise<unknown>) => { setErr(''); try { await fn(); load(); } catch (e) { setErr(errText(e)); } };
  const t = TEXT[kind];
  if (!v) return err ? <div className="error">{err}</div> : null;
  return (
    <section className="dash-card plans">
      <header><div><h2>{t.title}</h2><p className="muted">{v.plans.length ? t.note : t.empty}</p></div>
        {!adding && (kind !== 'collect' || platforms.length > 0) && <button className="btn" onClick={() => setAdding(true)}>加一个定时</button>}</header>
      {err && <div className="error">{err}</div>}
      {!v.worker_alive && v.plans.some((p) => p.on) && <div className="error">执行进程没有在运行，到点了也不会做。请联系管理员启动。</div>}
      <ul>{v.plans.map((p) => (
        <li key={p.schedule_id}>
          <label className="plan-on"><input type="checkbox" checked={p.on} onChange={(e) => act(() => api.switchPlan(p.schedule_id, e.target.checked))} /><strong>{p.when}</strong></label>
          <span>{p.title}{p.scope === 'priority' ? ' · 重点题' : p.scope === 'standard' ? ' · 全量' : ''}{p.repeats ? `，每题问 ${p.repeats} 次` : ''}</span>
          <small className={p.last && !p.last.ok ? 'plan-bad' : 'muted'}>{p.last ? `${fmtTime(p.last.at)} ${p.last.text}` : p.on ? `下次 ${fmtTime(p.next_at!)}` : '已关掉'}</small>
          <button className="btn" onClick={() => { if (window.confirm(`删掉这个定时（${p.when}，${p.title}）？`)) act(() => api.delPlan(p.schedule_id)); }}>删除</button>
        </li>))}</ul>
      {weeks && <Budget f={weeks} />}
      {adding && <Add kind={kind} platforms={platforms} formats={formats} onClose={() => setAdding(false)} onDone={() => { setAdding(false); load(); }} />}
    </section>
  );
}
