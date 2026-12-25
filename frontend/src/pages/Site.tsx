import { useEffect, useRef, useState } from 'react';
import { api, fmtTime, isWeb, type SiteCheck, type SiteFile, type SiteState, type SiteVisits } from '../api';
import type { PageKey } from '../App';
import { errText } from '../components/ui';

const STATE: Record<SiteState, [string, string]> = {
  bad: ['先改', 'badge-red'], warn: ['最好改', 'badge-amber'], ok: ['没问题', 'badge-green'], info: ['知道就行', 'badge-gray'],
};
const ORDER: SiteState[] = ['bad', 'warn', 'ok', 'info'];
const path = (url: string) => { try { return decodeURI(new URL(url).pathname); } catch { return url; } };
// 网址是从网页里读来的，不一定是正经网址
const Page = ({ url }: { url: string }) => (isWeb(url) ? <a href={url} target="_blank" rel="noopener noreferrer">{path(url)}</a> : <>{url}</>);

const Out = ({ url, text }: { url: string; text: string }) => (isWeb(url) ? <a href={url} target="_blank" rel="noopener noreferrer">{text}</a> : <>{text}</>);

function Result({ c, onError }: { c: SiteCheck; onError: (e: string) => void }) {
  const [added, setAdded] = useState<string[]>([]);
  const add = async (i: SiteCheck['items'][number]) => {
    onError('');
    try {
      await api.addTask({ title: `官网：${i.label}`, kind: 'page', assignee: null, due: null, note: `${c.domain}\n${i.text}\n怎么改：${i.fix}`.slice(0, 1000) });
      setAdded((a) => [...a, i.key]);
    } catch (e) { onError(errText(e)); }
  };
  const count = (s: SiteState) => c.items.filter((i) => i.state === s).length;
  return <>
    <section className="dash-card">
      <header><div><h2>{count('bad') ? `有 ${count('bad')} 项要先改` : count('warn') ? '没有大问题' : '都没问题'}{count('warn') > 0 && `，${count('warn')} 项最好改`}</h2>
        <p className="muted">{c.domain}，{fmtTime(c.at)} 查的，看了 {c.pages.length} 页</p></div></header>
      <ul className="site-items">{[...c.items].sort((a, b) => ORDER.indexOf(a.state) - ORDER.indexOf(b.state)).map((i) => (
        <li key={i.key}>
          <span className={`badge ${STATE[i.state][1]}`}>{STATE[i.state][0]}</span>
          <div><strong>{i.label}</strong>{i.state === 'ok' && (i.was === 'bad' || i.was === 'warn') && <small className="site-fixed">改好了</small>}
            <p>{i.text}</p>{i.fix && <p className="muted">怎么改：{i.fix}</p>}</div>
          {(i.state === 'bad' || i.state === 'warn') && <button className="btn" disabled={added.includes(i.key)} onClick={() => add(i)}>{added.includes(i.key) ? '加好了' : '加到任务'}</button>}
        </li>))}</ul>
    </section>
    {c.wrong.length > 0 && <section className="dash-card">
      <header><div><h2>官网上和品牌资料对不上的话</h2><p className="muted">不一定是官网错，也可能是资料旧了，两边对一下</p></div></header>
      <table><thead><tr><th>官网写的</th><th>品牌资料里的</th><th>在哪一页</th></tr></thead>
        <tbody>{c.wrong.map((w, n) => <tr key={n}><td>{w.said}</td><td>{w.fact}</td><td><Page url={w.where} /></td></tr>)}</tbody></table>
    </section>}
    <details className="site-pages"><summary>看了哪 {c.pages.length} 页</summary>
      <table><thead><tr><th>页面</th><th>标题</th><th>读到的正文</th></tr></thead>
        <tbody>{c.pages.map((p) => <tr key={p.url}><td><Page url={p.url} /></td>
          <td>{p.title || <span className="muted">没有</span>}</td><td>{p.error || `${p.chars} 个字`}</td></tr>)}</tbody></table>
    </details>
  </>;
}

function Visits({ v, onSaved, onError }: { v: SiteVisits | null; onSaved: (v: SiteVisits) => void; onError: (e: string) => void }) {
  const file = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const send = async (f?: File) => {
    if (!f) return;
    onError(''); setBusy(true);
    try { onSaved(await api.importVisits(f)); } catch (e) { onError(errText(e)); }
    setBusy(false);
    if (file.current) file.current.value = '';
  };
  return (
    <section className="dash-card">
      <header><div><h2>谁来过官网</h2><p className="muted">请网站的技术同事导一份访问日志（access log，50 MB 以内），数一数哪些爬虫来过、文章里的链接有没有人点。只数次数，访客的 IP 不保存</p></div>
        <button className="btn" disabled={busy} onClick={() => file.current?.click()}>{busy ? '正在数…' : v ? '换一份日志' : '传访问日志'}</button>
        <input ref={file} type="file" hidden aria-label="访问日志" onChange={(e) => send(e.target.files?.[0])} /></header>
      {v && <>
        <p className="muted">{v.first ? `${v.first} 到 ${v.last}，` : ''}一共 {v.lines} 次访问</p>
        {v.bots.length ? <table><thead><tr><th>爬虫</th><th>来了几次</th><th>看得最多的页</th></tr></thead>
          <tbody>{v.bots.map((b) => <tr key={b.bot}><td>{b.owner} <small className="muted">{b.bot}</small></td><td>{b.n}</td>
            <td>{b.paths.slice(0, 3).map((p) => `${p.path}（${p.n}）`).join('、')}</td></tr>)}</tbody></table> : <p>这份日志里一家都没有。</p>}
        {v.absent.length > 0 && <p className="muted">没看到：{v.absent.join('、')}。</p>}
        <p className="muted">名字是访问的人自己报的，可能有假。来过也不等于会引用。</p>
        {v.articles.length > 0 && <>
          <h3>文章里的链接有没有人点</h3>
          {!v.came_from && <div className="warn">这份日志没有记访客是从哪一页来的，数不出点击。请技术同事把日志格式改成带来源的（nginx 用 combined 格式），再导一份。</div>}
          <table><thead><tr><th>文章</th><th>看了几次</th><th>里面的链接</th><th>点了几次</th></tr></thead>
            <tbody>{v.articles.flatMap((a) => a.links.map((x, i) => <tr key={`${a.url} ${i}`}>
              {i === 0 && <><td rowSpan={a.links.length}><Out url={a.url} text={a.title} /></td><td rowSpan={a.links.length}>{a.n}</td></>}
              <td><Out url={x.url} text={x.title} /></td><td>{x.n ?? <span className="muted">看不出来</span>}</td></tr>))}</tbody></table>
          <p className="muted">已经去掉报了名字的爬虫，没报名字的机器还在里面，数字会偏大。链接指到别的网站的看不出来。</p>
        </>}
      </>}
    </section>
  );
}

const save = (f: SiteFile) => {
  const url = URL.createObjectURL(new Blob([f.text], { type: 'text/plain;charset=utf-8' }));
  const a = document.createElement('a');
  a.href = url; a.download = f.name; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};

/** 站点地图、结构化数据、llms.txt：系统写好，由网站的技术同事放上去。docs/31 §6.5。 */
function Files({ domain }: { domain: string }) {
  const [files, setFiles] = useState<SiteFile[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const make = async () => {
    setErr(''); setBusy(true);
    try { setFiles((await api.siteFiles(domain)).files); } catch (e) { setErr(errText(e)); }
    setBusy(false);
  };
  return (
    <section className="dash-card">
      <header><div><h2>给网站放的文件</h2><p className="muted">站点地图、结构化数据、llms.txt。只用查到的网址、发在官网的文章和确认过的品牌资料，不会改你的网站</p></div>
        <button className="btn" disabled={busy} onClick={make}>{busy ? '正在生成…' : files ? '重新生成' : '生成'}</button></header>
      {err && <div className="error">{err}</div>}
      {files && <ul className="site-items">{files.map((f) => (
        <li key={f.name}>
          <span className="badge badge-blue">{f.label}</span>
          <div><strong>{f.name}</strong>{f.count !== null && <small className="muted"> {f.count} 条</small>}
            <p className="muted">{f.how}</p>
            <details><summary>看内容</summary><pre className="site-file">{f.text}</pre></details></div>
          <button className="btn" onClick={() => save(f)}>下载</button>
        </li>))}</ul>}
    </section>
  );
}

/** 优化 › 官网：AI 和搜索引擎能不能进来、读不读得到。docs/31 §6.1。 */
export default function Site({ role, onNavigate }: { role: string; onNavigate: (p: PageKey) => void }) {
  const [data, setData] = useState<{ domains: string[]; check: SiteCheck | null; visits: SiteVisits | null } | null>(null);
  const [domain, setDomain] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  useEffect(() => {
    api.site().then((d) => { setData(d); setDomain(d.check && d.domains.includes(d.check.domain) ? d.check.domain : d.domains[0] ?? ''); }).catch((e) => setErr(errText(e)));
  }, []);
  const run = async () => {
    setErr(''); setBusy(true);
    try { const check = await api.checkSite(domain); setData((d) => d && { ...d, check }); } catch (e) { setErr(errText(e)); }
    setBusy(false);
  };
  return (
    <div>
      <h1 className="page-title">AI 读得到我们的官网吗？</h1>
      <div className="page-sub">AI 回答时会参考网页。官网把爬虫挡在外面，或者字都写在图片里，写得再好也没用。</div>
      {err && <div className="error">{err}</div>}
      {data && (!data.domains.length ? <div className="empty">还没有填官网。{role === 'editor' ? '请运营在「分析 › 竞品」里填。' : <button className="link" onClick={() => onNavigate('rivals')}>去「分析 › 竞品」填上</button>}</div> : <>
        <div className="toolbar">
          {data.domains.length > 1 ? <select aria-label="查哪个官网" value={domain} onChange={(e) => setDomain(e.target.value)}>{data.domains.map((d) => <option key={d}>{d}</option>)}</select> : <b>{domain}</b>}
          <button className="btn btn-primary" disabled={busy} onClick={run}>{busy ? '正在查，要一会儿…' : data.check ? '再查一遍' : '查一遍'}</button>
          <span className="muted">最多看 10 页，只看，不改网站</span>
        </div>
        {data.check && <Result key={data.check.at} c={data.check} onError={setErr} />}
        {data.check && <Files key={domain + data.check.at} domain={domain} />}
        <Visits v={data.visits} onSaved={(visits) => setData((d) => d && { ...d, visits })} onError={setErr} />
      </>)}
    </div>
  );
}
