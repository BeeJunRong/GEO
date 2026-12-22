import { useEffect, useRef, useState } from 'react';
import { api, type AuthUser } from '../api';
import { ROLE_LABEL } from '../App';

// 右上角统一用户入口：基本信息 / 账号 / API / 退出。
export default function UserMenu({ user, company, onCompany, onLogout }: {
  user: AuthUser; company: any | null; onCompany: (c: any | null) => void; onLogout: () => void;
}) {
  const isAdmin = user.role === 'admin';
  const isStaff = user.role !== 'client';
  const [open, setOpen] = useState(false);
  const [tab, setTab] = useState<'basic' | 'users' | 'api'>('basic');
  const [msg, setMsg] = useState('');
  const root = useRef<HTMLDivElement>(null);

  const [coName, setCoName] = useState('');
  useEffect(() => { setCoName(company?.name || ''); }, [company]);
  const [me, setMe] = useState<any | null>(null);
  useEffect(() => { api.me().then(setMe).catch(() => {}); }, []);

  const [usr, setUsr] = useState<any[]>([]);
  const [nu, setNu] = useState({ username: '', password: '', role: 'operator' });
  const [lf, setLf] = useState({ base_url: '', model: '', api_key: '' });
  const openTab = (t: 'basic' | 'users' | 'api') => {
    setTab(t); setMsg('');
    if (t === 'users') api.users().then(setUsr).catch(() => {});
    if (t === 'api') api.settingsLlm()
      .then((c) => setLf({ base_url: c.base_url || '', model: c.model || '', api_key: '' })).catch(() => {});
  };

  const saveCo = async () => {
    try { const c = await api.setCompany(coName); onCompany(c); setMsg('公司名已保存'); }
    catch (e) { setMsg(String(e)); }
  };
  const addUser = async () => {
    if (!nu.username.trim() || !nu.password) { setMsg('用户名与口令必填'); return; }
    try {
      await api.userAdd({ username: nu.username.trim(), password: nu.password, role: nu.role });
      setNu({ username: '', password: '', role: 'operator' }); setMsg('账号已创建');
      api.users().then(setUsr).catch(() => {});
    } catch (e) { setMsg(String(e)); }
  };
  const resetPw = async (id: string, name: string) => {
    const p = window.prompt(`为「${name}」设置新口令（该账号会被强制重新登录）`);
    if (!p) return;
    try { await api.userUpd(id, { password: p }); setMsg('口令已重置'); } catch (e) { setMsg(String(e)); }
  };
  const delUsr = async (id: string, name: string) => {
    if (!window.confirm(`删除账号「${name}」？`)) return;
    try { await api.userDel(id); setMsg('账号已删除'); api.users().then(setUsr).catch(() => {}); }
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
      <span className="user-chip" onClick={() => setOpen(!open)}>
        <span className="uname">{user.username}</span>
        <span className="urole">{ROLE_LABEL[user.role] || user.role}</span>
        <span className="urole">▾</span>
      </span>
      {open && (
        <div className="um-panel">
          <div className="um-tabs">
            <div className={`um-tab${tab === 'basic' ? ' active' : ''}`} onClick={() => openTab('basic')}>基本信息</div>
            {isAdmin && <div className={`um-tab${tab === 'users' ? ' active' : ''}`} onClick={() => openTab('users')}>账号</div>}
            {isStaff && <div className={`um-tab${tab === 'api' ? ' active' : ''}`} onClick={() => openTab('api')}>API</div>}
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
                  <thead><tr><th>用户名</th><th>角色</th><th>授权产品</th><th></th></tr></thead>
                  <tbody>
                    {usr.map((u) => (
                      <tr key={u.user_id}>
                        <td>{u.username}</td>
                        <td>{ROLE_LABEL[u.role] || u.role}</td>
                        <td className="muted">{(u.products || []).length || '全部'}</td>
                        <td style={{ whiteSpace: 'nowrap' }}>
                          <button className="btn" onClick={() => resetPw(u.user_id, u.username)}>重置口令</button>{' '}
                          <button className="btn" onClick={() => delUsr(u.user_id, u.username)}>删除</button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <div style={{ display: 'flex', gap: 8, marginTop: 6 }}>
                  <input placeholder="新用户" value={nu.username} style={{ flex: 1 }}
                         onChange={(e) => setNu({ ...nu, username: e.target.value })} />
                  <input placeholder="口令" type="password" value={nu.password} style={{ flex: 1 }}
                         onChange={(e) => setNu({ ...nu, password: e.target.value })} />
                  <select value={nu.role} onChange={(e) => setNu({ ...nu, role: e.target.value })}>
                    {Object.entries(ROLE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                  </select>
                  <button className="btn" style={{ whiteSpace: 'nowrap' }} onClick={addUser}>新增</button>
                </div>
              </>
            )}
            {tab === 'api' && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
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
            {msg && <div className="muted" style={{ marginTop: 10 }}>{msg}</div>}
          </div>
        </div>
      )}
    </div>
  );
}
