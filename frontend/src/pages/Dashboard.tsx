import { useEffect, useState } from 'react';
import { api, type ReportRun } from '../api';
import type { PageKey } from '../App';

type SelectedReport = { run: ReportRun; summary: any };

function scoreText(value: any, loading: boolean): string {
  if (loading) return '…';
  return typeof value === 'number' ? value.toFixed(4) : '—';
}

function rateText(rate: any): string {
  if (!rate || rate.n === 0 || rate.rate == null) return '无数据';
  const ci = rate.ci ? ` [${(rate.ci[0] * 100).toFixed(1)}%–${(rate.ci[1] * 100).toFixed(1)}%]` : '';
  return `${rate.k}/${rate.n} = ${(rate.rate * 100).toFixed(1)}%${ci}`;
}

function deltaText(delta: number | null, loading: boolean): string {
  if (delta == null) return loading ? '…' : '—';
  const arrow = delta > 0 ? '↑ +' : delta < 0 ? '↓ ' : '→ ';
  return `${arrow}${delta.toFixed(4)}`;
}

function sameScope(a: ReportRun, b: ReportRun): boolean {
  return a.question_set_version === b.question_set_version
    && a.platform === b.platform
    && (a.collect_path || 'c_web') === (b.collect_path || 'c_web');
}

// Only compare different rounds within the same version/platform/channel scope.
function latestComparable(reports: ReportRun[]): ReportRun[] {
  const sorted = [...reports].sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')));
  const current = sorted[0];
  if (!current) return [];
  const currentRound = typeof current.collect_round === 'number' ? current.collect_round : 0;
  const previous = sorted.find((report) => {
    const round = typeof report.collect_round === 'number' ? report.collect_round : 0;
    return sameScope(report, current) && round !== currentRound;
  });
  return previous ? [current, previous] : [current];
}

export default function Dashboard({ onNavigate, role = 'admin' }: {
  onNavigate: (p: PageKey) => void; role?: string;
}) {
  const [mongo, setMongo] = useState<boolean | null>(null);
  const [qCount, setQCount] = useState<number | null>(null);
  const [rCount, setRCount] = useState<number | null>(null);
  const [selected, setSelected] = useState<SelectedReport[]>([]);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');
  const canReadQuestions = role !== 'client';

  useEffect(() => {
    let cancelled = false;
    (async () => {
      setLoading(true); setErr('');
      const requests: Promise<any>[] = [api.health(), api.reports(), canReadQuestions ? api.questions() : Promise.resolve(null)];
      const [health, reports, questions] = await Promise.allSettled(requests);
      if (cancelled) return;
      const failures: string[] = [];

      if (health.status === 'fulfilled') setMongo(health.value.mongo);
      else { setMongo(null); failures.push('健康检查'); }

      if (questions.status === 'fulfilled' && questions.value) setQCount(questions.value.length);
      else if (canReadQuestions) { setQCount(null); failures.push('问句列表'); }

      if (reports.status === 'fulfilled') {
        const reportList = reports.value as ReportRun[];
        setRCount(reportList.length);
        const chosen = latestComparable(reportList);
        const summaries = await Promise.all(chosen.map((run) => api.reportSummary(run.run_id).catch(() => null)));
        if (cancelled) return;
        setSelected(chosen.map((run, index) => ({ run, summary: summaries[index] })));
        if (summaries.some((summary) => summary === null)) failures.push('报表概要');
      } else {
        setRCount(null); setSelected([]); failures.push('报表列表');
      }
      if (failures.length) setErr(`部分数据加载失败：${failures.join('、')}`);
      setLoading(false);
    })().catch((e) => {
      if (!cancelled) { setErr(String(e)); setLoading(false); }
    });
    return () => { cancelled = true; };
  }, [canReadQuestions]);

  const current = selected[0] || null;
  const previous = selected[1] || null;
  const currentScore = current?.summary?.natural?.diagnostic_index;
  const previousScore = previous?.summary?.natural?.diagnostic_index;
  const delta = typeof currentScore === 'number' && typeof previousScore === 'number'
    ? currentScore - previousScore : null;
  const currentNatural = current?.summary?.natural;

  return (
    <div>
      <h1 className="page-title">仪表盘</h1>
      {err && <div className="error">{err}</div>}
      <div className="dashboard-grid">
        <section className="dashboard-card hero">
          <div className="k">最新轮次 · GEO 诊断指数</div>
          <div className="v">{scoreText(currentScore, loading)}</div>
          <div className="note">第 {current?.run.collect_round ?? '—'} 轮 · {current?.run.question_set_version} · {current?.run.platform} · 自然问句 · 非主指标</div>
          <div className="muted">含品牌名参考：{scoreText(current?.summary?.branded?.diagnostic_index, loading)}</div>
        </section>

        <section className="dashboard-card primary">
          <div className="k">上一轮 · GEO 诊断指数</div>
          <div className="v">{scoreText(previousScore, loading)}</div>
          <div className="note">第 {previous?.run.collect_round ?? '—'} 轮 · 自然问句</div>
        </section>

        <section className="dashboard-card secondary">
          <div className="k">较上一轮的数值变化</div>
          <div className="v delta-value">{deltaText(delta, loading)}</div>
          <div className="note">仅展示数值差异，不代表效果提升</div>
        </section>

        <section className="dashboard-card secondary">
          <div className="k">最新轮次 · 自然提及率</div>
          <div className="v rate-value">{currentNatural ? rateText(currentNatural.mention) : loading ? '…' : '—'}</div>
          <div className="note">k/n 与 95% Wilson 区间</div>
        </section>

        <section className="dashboard-card secondary">
          <div className="k">最新轮次 · 样本量</div>
          <div className="v sample-value">
            {currentNatural ? `${currentNatural.questions} 题 / ${currentNatural.answers} 条回答` : loading ? '…' : '—'}
          </div>
          <div className="note">问句数 / 有效回答数</div>
        </section>

        {canReadQuestions && <section className="dashboard-card tertiary">
          <div className="k">标准库问句</div>
          <div className="v">{loading ? '…' : qCount ?? '—'}</div>
        </section>}
        <section className="dashboard-card tertiary">
          <div className="k">报表数</div>
          <div className="v">{loading ? '…' : rCount ?? '—'}</div>
        </section>
        <section className="dashboard-card tertiary">
          <div className="k">MongoDB</div>
          <div className="v status-value">{mongo === null ? (loading ? '…' : '—') : mongo ? '✓ 正常' : '! 断开'}</div>
        </section>
        <section className="dashboard-card tertiary">
          <div className="k">采集平台</div>
          <div className="v platform-value">豆包</div>
        </section>
      </div>

      <div className="toolbar">
        <button className="btn btn-primary" onClick={() => onNavigate('runs')}>去评测运行</button>
        <button className="btn" onClick={() => onNavigate('reports')}>查看报表</button>
      </div>
      <p className="muted">全流程（采集→打分→诊断→报表）在「评测运行」一键触发；GEO 数值仅作内部诊断，轮次比较不构成效果承诺。</p>
    </div>
  );
}
