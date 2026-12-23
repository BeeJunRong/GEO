import { useEffect, useRef, useState } from 'react';
import { api, fmtTime, type AuthUser, type TrashItem } from '../api';
import { ROLE_LABEL } from '../App';

type Tab = 'basic' | 'users' | 'api' | 'trash';
const KIND_LABEL: Record<string, string> = {
  product: '产品', document: '文档', question: '问句', fact: '事实', report: '报表',
  draft: '草稿', pending: '待补事实', publish: '投放记录', comparison: '复测对比',
};

/** 勾选一个账号能看哪些品牌。 */
function Brands({ prods, value, onChange }: { prods: any[]; value: string[]; onChange: (ids: string[]) => void }) {
  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '4px 14px', margin: '6px 0', fontSize: 13 }}>
      <span className="muted">能看的品牌：</span>
      {prods.map(({ product_id: id, name }) => (
        <label key={id}><input type="checkbox" checked={value.includes(id)}
          onChange={() => onChange(value.includes(id) ? value.filter((x) => x !== id) : [...value, id])} /> {name}</label>
      ))}
    </div>
  );
}

// 右上角统一用户入口：基本信息 / 账号 / API / 回收站 / 退出。
export default function UserMenu({ user, company, onCompany, onLogout, product, onRestored }: {
  product: string; onRestored: () => void;
  user: AuthUser; company: any | null; onCompany: (c: any | null) => void; onLogout: () => void;
}) {
  const isAdmin = user.role === 'admin';
  const isStaff = user.role !== 'client';
  const [open, setOpen] = useState(false);
  const [tab, setTab] = useState<Tab>('basic');
  const [msg, setMsg] = useState('');
  const root = useRef<HTMLDivElement>(null);

  const [coName, setCoName] = useState('');
  useEffect(() => { setCoName(company?.name || ''); }, [company]);
  const [me, setMe] = useState<any | null>(null);
  useEffect(() => { api.me().then(setMe).catch(() => {}); }, []);

  const [usr, setUsr] = useState<any[]>([]);
  const [prods, setProds] = useState<any[]>([]);
  const [nu, setNu] = useState({ username: '', password: '', role: 'operator', products: [] as string[] });
  const [edit, setEdit] = useState<{ user_id: string; username: string; products: string[] } | null>(null);
  const [lf, setLf] = useState({ base_url: '', model: '', api_key: '', api_key_masked: '' });
  const [trash, setTrash] = useState<TrashItem[]>([]);
  const loadTrash = () => { api.trash().then(setTrash).catch((e) => setMsg(String(e))); };
  useEffect(() => { if (open && tab === 'trash') loadTrash(); }, [product, open]);
  const doRestore = async (it: TrashItem) => {
    try {
      const { restored } = await api.restore(it.kind, it.id);
      const n = Object.values(restored).reduce((a, b) => a + b, 0);
      setMsg(n > 1 ? `已恢复${KIND_LABEL[it.kind]}，连同一起删除的数据共 ${n} 条` : `已恢复${KIND_LABEL[it.kind]}`);
      loadTrash(); onRestored();
    } catch (e) { setMsg(String(e)); }
  };
  const loadUsers = () => { api.users().then(setUsr).catch(() => {}); };
  const openTab = (t: Tab) => {
    setTab(t); setMsg('');
    if (t === 'trash') loadTrash();
    if (t === 'users') { loadUsers(); api.products().then(setProds).catch(() => {}); }
    if (t === 'api') api.settingsLlm()
      .then((c) => setLf({ base_url: c.base_url || '', model: c.model || '', api_key: '', api_key_masked: c.api_key_masked || '' })).catch(() => {});
  };

  const saveCo = async () => {
    try { const c = await api.setCompany(coName); onCompany(c); setMsg('公司名已保存'); }
    catch (e) { setMsg(String(e)); }
  };
  const addUser = async () => {
    if (!nu.username.trim() || !nu.password) { setMsg('用户名与口令必填'); return; }
    try {
      await api.userAdd({ ...nu, username: nu.username.trim(), products: nu.role === 'admin' ? [] : nu.products });
      setNu({ username: '', password: '', role: 'operator', products: [] }); setMsg('账号已创建');
      loadUsers();
    } catch (e) { setMsg(String(e)); }
  };
  const saveBrands = async () => {
    try { await api.userUpd(edit!.user_id, { products: edit!.products }); setEdit(null); setMsg('能看的品牌已保存，马上生效'); loadUsers(); }
    catch (e) { setMsg(String(e)); }
  };
  const resetPw = async (id: string, name: string) => {
    const p = window.prompt(`为「${name}」设置新口令（该账号会被强制重新登录）`);
    if (!p) return;
    try { await api.userUpd(id, { password: p }); setMsg('口令已重置'); } catch (e) { setMsg(String(e)); }
  };
  const delUsr = async (id: string, name: string) => {
    if (!window.confirm(`停用账号「${name}」？停用后马上登不上。审核和标注按用户名认人，换了人请用新的名字。`)) return;
    try { await api.userDel(id); setMsg('账号已停用'); loadUsers(); }
    catch (e) { setMsg(String(e)); }
  };
  const saveLlm = async () => {
    try {
      await api.llmSave({ base_url: lf.base_url || undefined, model: lf.model || undefined, api_key: lf.api_key || undefined });
      setLf({ ...lf, api_key: '' }); setMsg('API 配置已保存');
    } catch (e) { setMsg(String(e)); }
  };
  const probeLlm = async () => {
    setMsg('探活中…');
    try { const r = await api.llmProbe(); setMsg(r.ok ? `API 可达（${r.msg}）` : `API 不可达：${r.msg}`); }
    catch (e) { setMsg(String(e)); }
  };

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => { if (root.current && !root.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener('mousedown', onDown);
    return () => document.removeEventListener('mousedown', onDown);
  }, [open]);

  return (
    <div className="user-menu" ref={root}>
      <span className="user-chip" onClick={() => setOpen(!open)} title={user.username}>
        <span className="uava">{user.username.slice(0, 1)}</span>
        <span className="uname">{user.username}</span>
        <span className="uchev">▾</span>
      </span>
      {open && (
        <div className="um-panel">
          <div className="um-tabs">
            <div className={`um-tab${tab === 'basic' ? ' active' : ''}`} onClick={() => openTab('basic')}>基本信息</div>
            {isAdmin && <div className={`um-tab${tab === 'users' ? ' active' : ''}`} onClick={() => openTab('users')}>账号</div>}
            {isStaff && <div className={`um-tab${tab === 'api' ? ' active' : ''}`} onClick={() => openTab('api')}>API</div>}
            {isAdmin && <div className={`um-tab${tab === 'trash' ? ' active' : ''}`} onClick={() => openTab('trash')}>回收站</div>}
            <div className="um-tab danger" onClick={onLogout}>退出</div>
          </div>
          <div className="um-body">
            {tab === 'basic' && (
              <>
                <div className="section-label" style={{ padding: '2px 0' }}><span>公司名称</span></div>
                {isAdmin ? (
                  <div style={{ display: 'flex', gap: 8 }}>
                    <input placeholder="未输入则留空" value={coName} style={{ flex: 1 }}
                           onChange={(e) => setCoName(e.target.value)} />
                    <button className="btn btn-primary" onClick={saveCo}>保存</button>
                  </div>
                ) : (
                  <div className="muted">{company?.name || '未设置（由管理员填写）'}</div>
                )}
                <div className="section-label" style={{ padding: '10px 0 2px' }}><span>我的账号</span></div>
                <div className="muted" style={{ fontSize: 13 }}>
                  {user.username} · {ROLE_LABEL[user.role] || user.role} ·{' '}
                  {me?.role === 'admin' ? '全部产品' : `授权产品 ${me?.products?.length ?? 0} 个`}
                </div>
              </>
            )}
            {tab === 'users' && (
              <>
                <table style={{ fontSize: 12 }}>
                  <thead><tr><th>用户名</th><th>角色</th><th>能看的品牌</th><th></th></tr></thead>
                  <tbody>
                    {usr.map((u) => (
                      <tr key={u.user_id}>
                        <td>{u.username}</td>
                        <td style={{ whiteSpace: 'nowrap' }}>{ROLE_LABEL[u.role] || u.role}</td>
                        <td className="muted">{u.role === 'admin' ? '全部'
                          : (u.products || []).map((id: string) => prods.find((p) => p.product_id === id)?.name || '已删除的品牌').join('、') || '未授权'}</td>
                        <td style={{ whiteSpace: 'nowrap' }}>
                          {u.role !== 'admin' && <button className="btn" onClick={() => setEdit({ ...u, products: u.products || [] })}>选品牌</button>}{' '}
                          <button className="btn" onClick={() => resetPw(u.user_id, u.username)}>重置口令</button>{' '}
                          <button className="btn" onClick={() => delUsr(u.user_id, u.username)}>停用</button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {edit && (
                  <div className="note-box">
                    <b>{edit.username}</b>
                    <Brands prods={prods} value={edit.products} onChange={(products) => setEdit({ ...edit, products })} />
                    <button className="btn btn-primary" onClick={saveBrands}>保存</button>{' '}
                    <button className="btn" onClick={() => setEdit(null)}>取消</button>
                  </div>
                )}
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginTop: 6 }}>
                  <input placeholder="新用户" value={nu.username} style={{ flex: 1 }}
                         onChange={(e) => setNu({ ...nu, username: e.target.value })} />
                  <input placeholder="口令" type="password" value={nu.password} style={{ flex: 1 }}
                         onChange={(e) => setNu({ ...nu, password: e.target.value })} />
                  <select value={nu.role} onChange={(e) => setNu({ ...nu, role: e.target.value })}>
                    {Object.entries(ROLE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                  </select>
                  <button className="btn" style={{ whiteSpace: 'nowrap' }} onClick={addUser}>新增</button>
                </div>
                {nu.role !== 'admin' && <>
                  <Brands prods={prods} value={nu.products} onChange={(products) => setNu({ ...nu, products })} />
                  <div className="muted" style={{ fontSize: 12 }}>一个品牌都没选的账号，登录后什么都看不到。</div>
                </>}
              </>
            )}
            {tab === 'api' && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                <div className="muted">当前 Key：{lf.api_key_masked || '未设置'}</div>
                <input placeholder="base_url（如 http://127.0.0.1:8082/v1）" value={lf.base_url}
                       onChange={(e) => setLf({ ...lf, base_url: e.target.value })} />
                <input placeholder="model" value={lf.model}
                       onChange={(e) => setLf({ ...lf, model: e.target.value })} />
                {isAdmin && (
                  <input placeholder="api_key（留空保持原值）" type="password" value={lf.api_key}
                         onChange={(e) => setLf({ ...lf, api_key: e.target.value })} />
                )}
                <div style={{ textAlign: 'right' }}>
                  {isAdmin && <button className="btn" onClick={probeLlm}>探活</button>}{' '}
                  {isAdmin && <button className="btn btn-primary" onClick={saveLlm}>保存</button>}
                </div>
              </div>
            )}
            {tab === 'trash' && (
              <>
                <div className="muted" style={{ fontSize: 12, marginBottom: 8 }}>
                  已删产品，以及当前产品下已删的数据。恢复产品或文档时，和它一起删掉的数据也会恢复。
                </div>
                {trash.length === 0 ? <div className="muted">没有已删数据</div> : (
                  <table style={{ fontSize: 12 }}>
                    <thead><tr><th>类型</th><th>内容</th><th>删除时间</th><th></th></tr></thead>
                    <tbody>
                      {trash.map((it) => (
                        <tr key={`${it.kind}:${it.id}`}>
                          <td style={{ whiteSpace: 'nowrap' }}>{KIND_LABEL[it.kind] || it.kind}</td>
                          <td style={{ wordBreak: 'break-word' }}>{it.title}</td>
                          <td className="muted" style={{ whiteSpace: 'nowrap' }}>
                            {fmtTime(it.deleted_at)}{it.deleted_by ? ` · ${it.deleted_by}` : ''}
                          </td>
                          <td><button className="btn" onClick={() => doRestore(it)}>恢复</button></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </>
            )}
            {msg && <div className="muted" style={{ marginTop: 10 }}>{msg}</div>}
          </div>
        </div>
      )}
    </div>
  );
}
