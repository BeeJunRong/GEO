import { useEffect, useState } from 'react';
import { api, type LlmBackupIn, type LlmSettings, type LlmSpend, type SpendRow } from '../api';
import { errText } from './ui';

interface Row { id: string; base_url: string; model: string; api_key: string; masked: string; price_in: string; price_out: string }
const EMPTY: Row = { id: '', base_url: '', model: '', api_key: '', masked: '', price_in: '', price_out: '' };
const show = (n: number | null) => (n === null ? '' : String(n));
const money = (n: number) => `${n < 10 ? n.toFixed(2) : n.toFixed(1)} 元`;
const big = (n: number) => (n >= 10000 ? `${(n / 10000).toFixed(1)} 万` : String(n));
const num = (s: string) => {
  if (!s.trim()) return null;
  const n = Number(s);
  if (Number.isNaN(n)) throw new Error(`「${s}」不是数字`);
  return n;
};

/** 一个模型的几个空。 */
function Fields({ r, set }: { r: Row; set: (r: Row) => void }) {
  return <>
    <label>地址<input placeholder="例如 http://127.0.0.1:8082/v1" value={r.base_url} onChange={(e) => set({ ...r, base_url: e.target.value })} /></label>
    <label>模型名<input value={r.model} onChange={(e) => set({ ...r, model: e.target.value })} /></label>
    <label>密钥<input type="password" autoComplete="new-password" placeholder={r.masked ? `现在是 ${r.masked}，不改就空着` : '没有就空着'} value={r.api_key} onChange={(e) => set({ ...r, api_key: e.target.value })} /></label>
    <div className="price-pair">
      <label>输入单价<input inputMode="decimal" placeholder="元，每百万 token" value={r.price_in} onChange={(e) => set({ ...r, price_in: e.target.value })} /></label>
      <label>输出单价<input inputMode="decimal" placeholder="元，每百万 token" value={r.price_out} onChange={(e) => set({ ...r, price_out: e.target.value })} /></label></div>
  </>;
}

function Table({ name, rows }: { name: string; rows: SpendRow[] }) {
  return (
    <div className="table-scroll"><table><thead><tr><th>{name}</th><th>花费</th><th>调用</th><th>输入</th><th>输出</th></tr></thead>
      <tbody>{rows.map((r) => <tr key={r.name}><td>{r.name}</td><td>{money(r.cost)}</td><td>{r.calls} 次{r.failed > 0 && <span className="muted">，{r.failed} 次没答完</span>}</td>
        <td>{big(r.input_tokens)}</td><td>{big(r.output_tokens)}</td></tr>)}</tbody></table></div>
  );
}

/** 这个月模型花了多少、花在哪里。 */
export function ModelSpend() {
  const [d, setD] = useState<LlmSpend | null>(null);
  const [month, setMonth] = useState('');
  const [err, setErr] = useState('');
  useEffect(() => { api.llmSpend(month).then(setD).catch((e) => setErr(errText(e))); }, [month]);
  const t = d?.total;
  return (
    <section className="dash-card model-card">
      <header><div><h2>模型花费</h2><p className="muted">按上面填的单价算，是估计数，以服务商的账单为准。监测平台时的接口费另算。</p></div>
        {d && d.months.length > 1 && <select aria-label="哪个月" value={d.month} onChange={(e) => setMonth(e.target.value)}>{d.months.map((m) => <option key={m}>{m}</option>)}</select>}</header>
      {err && <div className="error">{err}</div>}
      {d && t && <>
        {d.blocked && <div className="warn">{d.blocked}</div>}
        <p><b className="spend-total">{money(t.cost)}</b>　<span className="muted">{d.month}，{t.calls} 次调用{d.cap !== null && `，每月上限 ${d.cap} 元`}</span></p>
        {d.cap !== null && d.cap > 0 && <i className="meter-bar"><b style={{ width: `${Math.min(100, (t.cost / d.cap) * 100)}%`, background: t.cost >= d.cap ? 'var(--num-red)' : 'var(--accent)' }} /></i>}
        {t.no_price > 0 && <div className="warn">有 {t.no_price} 次用的模型没有填单价，不知道花了多少，没有算进去。</div>}
        {t.guessed > 0 && <p className="muted">有 {t.guessed} 次服务商没有报用量，是按字数估的，会偏多一点。</p>}
        {t.calls > 0 ? <><Table name="用来做什么" rows={d.by_purpose} /><Table name="品牌" rows={d.by_product} /><Table name="模型" rows={d.by_model} /></> : <div className="empty">这个月还没有用过模型</div>}
      </>}
    </section>
  );
}

/** 主模型、备用模型、单价和每月上限。只有管理员能改。 */
export default function ModelSettings({ isAdmin }: { isAdmin: boolean }) {
  const [main, setMain] = useState<Row>(EMPTY);
  const [spare, setSpare] = useState<Row[]>([]);
  const [cap, setCap] = useState('');
  const [most, setMost] = useState(3);
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');
  const [rev, setRev] = useState(0);
  const put = (c: LlmSettings) => {
    setMain({ id: '', base_url: c.base_url, model: c.model, api_key: '', masked: c.api_key_masked, price_in: show(c.price_in), price_out: show(c.price_out) });
    setSpare(c.backups.map((b) => ({ id: b.id, base_url: b.base_url, model: b.model, api_key: '', masked: b.api_key_masked, price_in: show(b.price_in), price_out: show(b.price_out) })));
    setCap(show(c.month_cap)); setMost(c.most_backups);
  };
  useEffect(() => { api.settingsLlm().then(put).catch((e) => setErr(errText(e))); }, []);
  const save = async (e: React.FormEvent) => {
    e.preventDefault(); setErr(''); setMsg('');
    try {
      const backups: LlmBackupIn[] = spare.map((b) => ({ id: b.id, base_url: b.base_url, model: b.model, api_key: b.api_key, price_in: num(b.price_in), price_out: num(b.price_out) }));
      put(await api.llmSave({ base_url: main.base_url || undefined, model: main.model || undefined, api_key: main.api_key || undefined,
        price_in: num(main.price_in), price_out: num(main.price_out), month_cap: num(cap), backups }));
      setMsg('保存了'); setRev(rev + 1);
    } catch (x) { setErr(errText(x)); }
  };
  const probe = async () => {
    setErr(''); setMsg('正在试…');
    try {
      const r = await api.llmProbe();
      setMsg([{ model: '主模型', ok: r.ok, msg: r.msg }, ...r.backups].map((x) => `${x.model}：${x.ok ? '连得上' : `连不上，${x.msg}`}`).join('；'));
    } catch (x) { setMsg(''); setErr(errText(x)); }
  };
  return <>
    <section className="dash-card model-card">
      <header><div><h2>模型接口</h2><p className="muted">写稿、打分、判断都用它。{isAdmin ? '改完点保存，再点「试一下」看连不连得上。' : '只有管理员能改。'}</p></div></header>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok">{msg}</div>}
      <form className="form-col" onSubmit={save}><fieldset disabled={!isAdmin}>
        <h3>主模型</h3>
        <Fields r={main} set={setMain} />
        <h3>备用模型</h3>
        <p className="muted">主模型连不上、欠费、太忙时，写稿、出题、诊断和问答自动换成它。打分不换，不然同一轮的分数不能比；评论也不换，读者写的话只给本机或内网的模型看。</p>
        {spare.map((b, i) => <div key={i} className="note-box"><Fields r={b} set={(r) => setSpare(spare.map((x, j) => (j === i ? r : x)))} />
          {isAdmin && <button type="button" className="btn" onClick={() => setSpare(spare.filter((_, j) => j !== i))}>去掉这一个</button>}</div>)}
        {isAdmin && spare.length < most && <div><button type="button" className="btn" onClick={() => setSpare([...spare, EMPTY])}>加一个备用的</button></div>}
        <h3>每月上限</h3>
        <label>一个月最多花多少元<input inputMode="decimal" placeholder="不填就是不限" value={cap} onChange={(e) => setCap(e.target.value)} />
          <small className="muted">到了就停：排队的稿会等着，打分会暂停并说明原因。下个月自动恢复。设上限要先填单价；本机的模型不收钱，可以不填。</small></label>
        {isAdmin && <div className="row-acts"><button className="btn btn-primary">保存</button><button type="button" className="btn" onClick={probe}>试一下</button></div>}
      </fieldset></form>
    </section>
    {isAdmin && <ModelSpend key={rev} />}
  </>;
}
