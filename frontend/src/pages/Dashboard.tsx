import Moved from '../components/Moved';
import Setup from '../components/Setup';
import { useEffect, useState } from 'react';
import { api, getProduct, getUser, fmtTime, percent, type ReportRun, type Question, type WhereData,
  type PublishedData, type ReviewItem, type Comparison } from '../api';
import { PAGE_LABEL, PAGE_ROLES, type PageKey, type Focus } from '../App';
import Icon from '../components/icons';
import { Bars3D, Radar, Ring, Spark, Trend, type Axis } from './dashboardCharts';
import { combined, companies, first, homeNote, last, moved, range, seriesOf, short, whole, type Series } from './dashboardData';
import { Articles, KpiCard, LayerScores, Mistakes, RawTable, Retests, citedNow } from './dashboardBlocks';
import type { Pending } from './pending';

const LAYERS: Record<string, string> = { A: '品类发现', B: '场景需求', C: '推荐排行', D: '对比', E: '口碑', F: '事实核验' };

export default function Dashboard({ onNavigate, role: roleProp, pending }: {
  onNavigate: (p: PageKey, focus?: Focus) => void; role?: string; pending: Pending;
}) {
  const role = roleProp ?? getUser()?.role ?? '';
  return role === 'client' ? <ClientHome onNavigate={onNavigate} /> : <StaffHome onNavigate={onNavigate} role={role} pending={pending} />;
}

/** 当前产品的名字，拿不到就叫「品牌」。 */
function useBrand() {
  const [brand, setBrand] = useState('品牌');
  useEffect(() => {
    api.products().then((list) => {
      const name = list.find((p: any) => p.product_id === getProduct())?.name;
      if (name) setBrand(name);
    }).catch(() => {});
  }, []);
  return brand;
}

const SITE_COLORS = ['#2f62f0', '#0e9f8e', '#9a4fe0', '#d9631e', '#c93d78'];
const siteColor = (site: string) => SITE_COLORS[[...site].reduce((a, c) => a + c.charCodeAt(0), 0) % SITE_COLORS.length];

const trendWord = (s: Series) => (moved(s) > 0 ? '比开始时高' : moved(s) < 0 ? '比开始时低' : '没有测出变化');

function PlatformCards({ series }: { series: Series[] }) {
  return (
    <section className="dash-ai">
      {series.map((s) => {
        const [lo, hi] = range(last(s));
        return (
          <article className="dash-card" key={s.platform} style={{ ['--c' as string]: s.color }}>
            <header>
              <div className="dash-name"><span className="dash-av" aria-hidden="true">{s.label.slice(0, 1)}</span><h2>{s.label}</h2></div>
              <span className={`dash-say${moved(s) > 0 ? ' up' : ''}`}>{trendWord(s)}</span>
            </header>
            <div className="dash-mid">
              <div className="dash-big">{percent(last(s))}</div>
              <Spark values={s.points.map((p) => p.k / p.n)} color={s.color} />
            </div>
            <div className="dash-range"><i style={{ width: `${whole(last(s))}%` }} /><u style={{ left: `${lo}%`, width: `${hi - lo}%` }} /></div>
            <p className="muted">第 {last(s).round} 轮，{last(s).n} 个回答里 {last(s).k} 个提到，可能范围 {Math.round(lo)}% 到 {Math.round(hi)}%</p>
          </article>
        );
      })}
    </section>
  );
}

// 客户首页：只用审核通过的报告
function ClientHome({ onNavigate }: { onNavigate: (p: PageKey) => void }) {
  const [list, setList] = useState<ReportRun[] | null>(null);
  const [err, setErr] = useState('');
  const [comps, setComps] = useState<Comparison[]>([]);
  const brand = useBrand();
  useEffect(() => {
    api.reports().then(setList).catch((e) => setErr(String(e)));
    api.comparisons().then(setComps).catch(() => {});  // 客户只拿得到审核通过的
  }, []);
  const series = seriesOf(list ?? []);
  const now = combined(series, last);
  const start = series.some((s) => s.points.length > 1) ? combined(series, first) : null;
  const lead = series[0];

  return (
    <div className="dash">
      {err && <div className="error">加载失败：{err}</div>}
      {list && !series.length && <div className="empty">还没有可以查看的报告，出具后会显示在这里</div>}
      {lead && now && (
        <>
          <section className="dash-client">
            <div className="dash-client-top">
              <div>
                <h1>现在问{short(lead.label)}，10 次里约有 {(lead.points[lead.points.length - 1].k / last(lead).n * 10).toFixed(1)} 次提到{brand}</h1>
                <p>用买家常问的问题反复提问，数出来的。AI 的回答每次都会变，这是抽样得到的比例。</p>
              </div>
              <div className="dash-client-score">
                <Ring value={whole(now)} label={`综合提及率 ${whole(now)}%`} />
                综合提及率{start ? `，开始时 ${whole(start)}%` : ''}
              </div>
            </div>
            <div className="client-chart"><Bars3D series={series} cited={0} /></div>
            <ul>
              {series.map((s) => {
                const v = (last(s).k / last(s).n) * 10;
                return (
                  <li key={s.platform}>
                    <strong style={{ ['--c' as string]: s.color }}><span className="dash-av" aria-hidden="true">{s.label.slice(0, 1)}</span>{s.label}</strong>
                    <div className="dash-dots" role="img" aria-label={`10 次里约 ${v.toFixed(1)} 次`}>
                      {Array.from({ length: 10 }, (_, i) => (
                        <span key={i}><i style={{ width: `${Math.max(0, Math.min(1, v - i)) * 100}%` }} /></span>
                      ))}
                    </div>
                    <em>10 次里约 <b>{v.toFixed(1)}</b> 次</em>
                  </li>
                );
              })}
            </ul>
          </section>
          <PlatformCards series={series} />
          {series.some((s) => s.points.length > 1) && (
            <section className="dash-card"><header><h2>各轮走势</h2></header><Trend series={series} /></section>
          )}
          <Retests list={comps} onOpen={() => onNavigate('retest')} />
          <p className="muted">
            综合提及率是各平台提到次数相加再除以回答总数（{now.k} ÷ {now.n}），只用来看大趋势；各平台的数据来源不同，比高低请看每家自己的数。{homeNote(list ?? [])}
            最近一份报告：{fmtTime((list ?? []).map((r) => r.created_at).sort().pop()!)}
          </p>
          <div className="toolbar"><button className="btn btn-primary" onClick={() => onNavigate('reports')}>查看完整报告</button></div>
        </>
      )}
    </div>
  );
}

interface Extra {
  questions: Question[] | null; where: WhereData | null; published: PublishedData | null; mistakes: ReviewItem[] | null;
}

function StaffHome({ onNavigate, role, pending }: { onNavigate: (p: PageKey, focus?: Focus) => void; role: string; pending: Pending }) {
  const [mongo, setMongo] = useState<boolean | null>(null);
  const [reports, setReports] = useState<ReportRun[] | null>(null);
  const [extra, setExtra] = useState<Extra>({ questions: null, where: null, published: null, mistakes: null });
  const [err, setErr] = useState('');
  const brand = useBrand();
  const can = (page: PageKey) => PAGE_ROLES[page].includes(role);

  useEffect(() => {
    Promise.all([api.health(), api.reports()])
      .then(([health, list]) => { setMongo(health.mongo); setReports(list); })
      .catch((e) => setErr(String(e)));
    // 其余几样按角色去拿，拿不到就不显示那一块，不挡着整页
    const put = <K extends keyof Extra>(key: K, job: Promise<Extra[K]>) =>
      job.then((value) => setExtra((x) => ({ ...x, [key]: value }))).catch(() => {});
    put('questions', api.questions());
    if (can('where')) put('where', api.where());
    if (can('verify')) put('mistakes', api.reviewQueue('done').then((q) => q.items));
    if (role === 'admin' || role === 'operator') put('published', api.published());
  }, []);

  const staffReports = (reports ?? []).filter((r) => (r.audience || 'internal') === 'internal');
  const series = seriesOf(staffReports);
  const [reviewPlatform, setReviewPlatform] = useState('');
  const review = series.find(s => s.platform === reviewPlatform) ?? series[0];
  const now = combined(series, last);
  const start = series.some((s) => s.points.length > 1) ? combined(series, first) : null;
  const up = series.filter((s) => moved(s) > 0).map((s) => s.label);
  const down = series.filter((s) => moved(s) < 0).map((s) => s.label);
  const flat = series.filter((s) => s.points.length > 1 && !moved(s)).map((s) => s.label);

  // 每个问题各平台提到几次
  const gaps = (extra.where?.questions ?? []).map((q) => {
    const cells = Object.values(q.platforms).filter((c) => c.asked > 0);
    return { ...q, asked: cells.reduce((a, c) => a + c.asked, 0), hit: cells.reduce((a, c) => a + c.mentioned, 0), gap: cells.some((c) => c.gap) };
  }).filter((q) => q.asked > 0);
  const axes: Axis[] = Object.keys(LAYERS).flatMap((layer) => {
    const ids = new Set((extra.questions ?? []).filter((q) => q.intent_layer === layer).map((q) => q.question_id));
    const hits = gaps.filter((q) => ids.has(q.question_id));
    const asked = hits.reduce((a, q) => a + q.asked, 0);
    return asked ? [{ name: LAYERS[layer], value: Math.round((hits.reduce((a, q) => a + q.hit, 0) / asked) * 100) }] : [];
  });

  const { writing, toReview, toPublish } = pending;
  const clientWaiting = (reports ?? []).filter((r) => r.audience === 'client' && r.review?.status === 'draft').length;
  const todo = ([
    ['tasks', pending.tasks, '件分给你的任务该做完了', '今天到期或者过期了'],
    ['replies', pending.comments, '条评论要人处理', '转人工、发送失败或结果不明'],
    ['content', toReview, '篇稿等审核', '编辑和事实两道审核'],
    ['publish', toPublish, '个发布任务等人处理', '点发布、核对结果'],
    ['verify', pending.conflicts, '处说法和资料对不上', '核对后定哪个对'],
    ['reports', can('reports') ? clientWaiting : null, '份客户版报告等审核', '通过后客户才能看到'],
  ] as [PageKey, number | null, string, string][]).filter(([page, n]) => n && can(page));
  const todoTotal = todo.reduce((a, [, n]) => a + (n ?? 0), 0);

  const records = extra.published?.records ?? null;
  const cited = records && citedNow(records);
  const uncited = records?.filter((r) => !r.cited.some((c) => c.state === 'cited')).length ?? 0;
  const newest = records?.map((r) => r.published_at).sort().pop();
  const rounds = series.map((s) => last(s).round), sizes = series.map((s) => last(s).n);
  const badge = series.length
    ? `${new Set(rounds).size === 1 ? `第 ${rounds[0]} 轮` : '最近一轮'}已打完分${new Set(sizes).size === 1 ? `，${series.length > 1 ? '各家' : ''}各问 ${sizes[0]} 次` : ''}`
    : '';
  const asked = series.reduce((a, s) => a + last(s).n, 0);
  const roundRates = [...new Set(series.flatMap((s) => s.points.map((p) => p.round)))].sort((a, b) => a - b)
    .map((round) => series.map((s) => s.points.find((p) => p.round === round)))
    .filter((all) => all.every(Boolean))
    .map((all) => all.reduce((a, p) => a + p!.k, 0) / all.reduce((a, p) => a + p!.n, 0));

  const chain = ([
    ['questions', '出题', extra.questions?.length ?? null, '个问题', false],
    ['runs', '拿回答', asked || null, '个回答', false],
    ['reports', '打分', series.length ? Math.max(...series.map((s) => last(s).round)) : null, '轮', false],
    ['diagnose', '缺口', extra.where ? gaps.filter((q) => q.gap).length : null, '题要补', false],
    ['where', '来源', extra.where?.sites.length ?? null, '个网站', false],
    ['content', '写稿', writing, '篇在写', false],
    ['content', '审核', toReview, '篇等审', !!toReview],
    ['publish', '发布', toPublish, '个等人', !!toPublish],
    ['replies', '评论', pending.comments, '条等回', !!pending.comments],
    ['retest', '盯结果', extra.published?.records.length ?? null, '篇在跟', false],
  ] as [PageKey, string, number | null, string, boolean][]).filter(([page]) => can(page));

  const [sitePlatform, setSitePlatform] = useState('');
  const platform = extra.where?.platforms.find((p) => p.platform === sitePlatform)
    ?? extra.where?.platforms.find((p) => p.known > 0);
  const sites = platform ? [...(extra.where?.sites ?? [])].filter((s) => s.times[platform.platform])
    .sort((a, b) => b.times[platform.platform] - a.times[platform.platform]).slice(0, 6) : [];

  return (
    <div className="dash">
      {err && <div className="error">加载失败：{err}（请确认后端已启动）</div>}

      <section className="dash-hero">
        <div className="dash-hero-text">
          {now ? (
            <>
              <span className="dash-badge">{badge}</span>
              <h1>
                <span>{series.length === 1 ? `${series[0].label}，` : companies(series) === 1 ? `${short(series[0].label)}两个通道合起来，` : `${companies(series)} 家合起来，`}</span><span>AI 提到{brand}</span>
                <span>{start ? <>从 {whole(start)}% 到 </> : '的比例是 '}<b className="grad">{whole(now)}%</b></span>
              </h1>
              <p className="muted">
                {up.length ? `${up.join('、')}比开始时高。` : ''}{down.length ? `${down.join('、')}比开始时低。` : ''}
                {!flat.length ? '' : flat.length <= 3 ? `${flat.join('、')}还没有测出变化。` : flat.length === series.length ? '各平台都还没有测出变化。' : `其余 ${flat.length} 个平台还没有测出变化。`}{!start ? '只测过一轮，复测后才能比。' : ''}{homeNote(staffReports)}
              </p>
              <div className="dash-score">
                <Ring value={whole(now)} label={`综合提及率 ${whole(now)}%`} />
                <div className="muted"><strong>综合提及率</strong>各平台提到次数相加，除以回答总数：{now.k} ÷ {now.n}</div>
              </div>
            </>
          ) : (
            <>
              <h1>{reports ? `还没有${brand}的测量结果` : '正在读数据'}</h1>
              <p className="muted">跑完一轮评测并出报表后，这里显示各家 AI 提到品牌的情况。</p>
              {reports && can('runs') && <button className="btn btn-primary" onClick={() => onNavigate('runs')}>去采集</button>}
            </>
          )}
        </div>
        {series.length > 0 && <Bars3D series={series} cited={cited?.hits || 0} />}
      </section>
      {review && can('answers') && <div className="review-links">
        <strong>核对回答</strong>
        <select aria-label="核对平台" value={review.platform} onChange={e => setReviewPlatform(e.target.value)}>
          {series.map(s => <option key={s.platform} value={s.platform}>{s.label} · 第 {last(s).round} 轮</option>)}
        </select>
        <button className="btn" onClick={() => onNavigate('answers', { show: 'miss', platform: review.platform, round: last(review).round })}>查未提及</button>
        <button className="btn" onClick={() => onNavigate('answers', { show: 'wrong', platform: review.platform, round: last(review).round })}>查错误说法</button>
        <span className="muted">含本轮各类问法，主提及率只统计不带品牌的自然原题</span>
      </div>}
      <Moved role={role} onNavigate={onNavigate} />
      <Setup role={role} onNavigate={onNavigate} />

      {now && (
        <ul className="dash-kpi">
          <KpiCard tone="blue" value={`${whole(now)}%`} label="综合提及率"><Spark values={roundRates} color="var(--accent)" /></KpiCard>
          {cited && (
            <KpiCard tone="teal" value={cited.hits} label="次被回答引用（发出去的内容）">
              {cited.by.map((c) => <span className="chip" key={c.label}>{short(c.label)} {c.hits}</span>)}
              {!cited.by.length && '还没有带引用来源的回答'}
            </KpiCard>
          )}
          {records && (
            <KpiCard tone="violet" value={records.length} label="篇内容发出去了">
              {newest && <span className="chip">最近一篇 {newest.slice(5, 10)}</span>}
              {uncited > 0 && <span className="chip">{uncited} 篇还没查到被引用</span>}
              {!records.length && '还没有投放登记'}
            </KpiCard>
          )}
          <KpiCard tone="orange" value={todoTotal} label="件事等人处理">
            {todo.map(([page, n]) => <span className="chip" key={page}>{PAGE_LABEL[page]} {n}</span>)}
            {!todo.length && '现在没有'}
          </KpiCard>
        </ul>
      )}

      {series.length > 0 && (
        <div className={axes.length >= 3 ? 'dash-two' : ''}>
          <section className="dash-card">
            <header><div><h2>各轮走势</h2><p className="muted">每家单独看，浅色带是{series[0].label}的可能范围</p></div></header>
            <Trend series={series} />
            <RawTable series={series} />
            <LayerScores reports={staffReports} series={series} />
          </section>
          {axes.length >= 3 && (
            <section className="dash-card">
              <header><div><h2>品牌体检图</h2><p className="muted">按问题类型，各平台合起来提到品牌的比例</p></div></header>
              <Radar axes={axes} />
            </section>
          )}
        </div>
      )}

      {series.length > 0 && <PlatformCards series={series} />}

      <section className="dash-card">
        <header><div><h2>做到哪一步了</h2><p className="muted">橙色的要人处理</p></div></header>
        <ol className="dash-chain">
          {chain.map(([page, name, n, unit, warn]) => (
            <li key={name} className={warn ? 'warn-step' : ''}>
              <button onClick={() => onNavigate(page)}>
                <b><Icon name={page} />{warn && <em>{n}</em>}</b><span>{name}</span><small className="muted">{n == null ? '—' : `${n} ${unit}`}</small>
              </button>
            </li>
          ))}
        </ol>
      </section>

      <div className="dash-two even">
        <section className="dash-card">
          <header><h2>要处理的事</h2></header>
          {!todo.length && <div className="empty">现在没有要人处理的事</div>}
          <ul className="dash-todo">
            {todo.map(([page, n, what, note]) => (
              <li key={what}>
                <span className="tile"><Icon name={page} /></span>
                <div><strong>{n} {what}{page === 'replies' && <span className="tag-now">马上</span>}</strong><small className="muted">{note}</small></div>
                <button className="btn" onClick={() => onNavigate(page)}>去处理</button>
              </li>
            ))}
          </ul>
        </section>
        {extra.where && (
          <section className="dash-card">
            <header>
              <div>
                <h2>AI 爱看哪些网站</h2>
                <p className="muted">
                  {!platform ? '还没有带来源的回答' : platform.sources === 'searched'
                    ? `${platform.known} 个回答里搜到过它的有几个，搜到不等于引用` : `${platform.known} 个带来源的回答里引用过它的有几个`}
                </p>
              </div>
              <div className="dash-seg" role="group" aria-label="选一个平台">
                {extra.where.platforms.filter((p) => p.known > 0).map((p) => (
                  <button key={p.platform} aria-pressed={p === platform} onClick={() => setSitePlatform(p.platform)}>{p.label}</button>
                ))}
              </div>
            </header>
            <ul className="dash-sites">
              {platform && sites.map((s) => (
                <li key={s.site} className={records ? 'with-tag' : ''}>
                  <span className="dash-av" aria-hidden="true" style={{ ['--c' as string]: siteColor(s.site) }}>{s.name.slice(0, 1)}</span>
                  <span>{s.name}</span>
                  <div><i style={{ width: `${(s.times[platform.platform] / sites[0].times[platform.platform]) * 100}%` }} /></div>
                  <b>{s.times[platform.platform]}</b>
                  {records && (() => {
                    const sent = records.filter((r) => r.site === s.name || r.site === s.site).length;
                    return <span className={`site-tag${sent ? ' on' : ''}`}>{sent ? `发过 ${sent} 篇` : '还没发'}</span>;
                  })()}
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>

      <div className={gaps.length > 0 && extra.mistakes ? 'dash-two' : ''}>
      {gaps.length > 0 && (
        <section className="dash-card">
          <header><div><h2>这些问题最该补内容</h2><p className="muted">格子里是「提到次数 / 问的次数」</p></div></header>
          <div className="table-scroll">
            <table className="dash-gaps">
              <thead><tr><th>用户会问</th>{extra.where!.platforms.map((p) => <th key={p.platform}><i style={{ background: series.find((s) => s.platform === p.platform)?.color ?? 'var(--muted)' }} />{short(p.label)}</th>)}<th /></tr></thead>
              <tbody>
                {[...gaps].sort((a, b) => a.hit / a.asked - b.hit / b.asked).slice(0, 6).map((q) => (
                  <tr key={q.question_id}>
                    <td>{q.text}</td>
                    {extra.where!.platforms.map((p) => {
                      const c = q.platforms[p.platform];
                      return <td key={p.platform}>{c?.asked
                        ? <span className={`dash-cell h${c.mentioned ? Math.ceil((c.mentioned / c.asked) * 3) : 0}`}>{c.mentioned}/{c.asked}</span>
                        : <span className="muted">—</span>}</td>;
                    })}
                    <td>{can('where') && <button className="btn" onClick={() => onNavigate('where')}>去补</button>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
      {extra.mistakes && <Mistakes items={extra.mistakes} onOpen={() => onNavigate('verify')} />}
      </div>

      {records && records.length > 0 && <Articles records={records} onOpen={() => onNavigate('retest')} />}

      <p className="muted">
        数据库{mongo === null ? '…' : mongo ? '正常' : '断开'} · 问句 {extra.questions?.length ?? '…'} · 报表 {reports?.length ?? '…'}。
        综合提及率只看大趋势，各平台的数据来源不同，比高低请看每家自己的数。
      </p>
    </div>
  );
}
