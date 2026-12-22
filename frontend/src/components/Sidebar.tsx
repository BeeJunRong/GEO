import { useEffect, useState } from 'react';
import { api } from '../api';
import { PAGE_ROLES, type PageKey } from '../App';

interface NavItem { key: PageKey; label: string; icon: string }
const SECTIONS: { title: string; items: NavItem[] }[] = [
  { title: '概览', items: [{ key: 'dashboard', label: '仪表盘', icon: '▦' }] },
  {
    title: '数据',
    items: [
      { key: 'questions', label: '问句集', icon: '☰' },
      { key: 'facts', label: '知识库', icon: '▣' },
    ],
  },
  {
    title: '评测',
    items: [
      { key: 'runs', label: '评测运行', icon: '▶' },
      { key: 'reports', label: '报表', icon: '▤' },
      { key: 'inspection', label: '打分抽检', icon: '✓' },
    ],
  },
  {
    title: '优化闭环',
    items: [
      { key: 'diagnose', label: '缺口诊断', icon: '◔' },
      { key: 'content', label: '内容生成', icon: '✎' },
      { key: 'publish', label: '投放登记', icon: '⬆' },
      { key: 'deploy', label: '官网部署', icon: '⛁' },
      { key: 'retest', label: '复测对比', icon: '↻' },
    ],
  },
];

export default function Sidebar({ page, onNavigate, product, onProduct, role }: {
  page: PageKey; onNavigate: (p: PageKey) => void; product: string; onProduct: (id: string) => void;
  role: string;
}) {
  const isAdmin = role === 'admin';
  const canSettings = ['admin', 'operator', 'fact_reviewer', 'annotator', 'editor'].includes(role);
  const [showSet, setShowSet] = useState(false);
  const [cfg, setCfg] = useState<any>(null);
  const [prods, setProds] = useState<any[]>([]);
  const [showProd, setShowProd] = useState(false);
  const [pname, setPname] = useState('');
  const [pcat, setPcat] = useState('手机');
  const [editProd, setEditProd] = useState<any | null>(null);
  const [eForm, setEForm] = useState({ name: '', category: '', names: '', aliases: '', exclude: '', competitors: '' });
  const openEdit = (p: any) => {
    const m = p.match || {};
    setEForm({
      name: p.name || '', category: p.category || '其他',
      names: (m.names || []).join('、'), aliases: (m.aliases || []).join('、'),
      exclude: (m.exclude || []).join('、'), competitors: (p.competitors || []).join('、'),
    });
    setEditProd(p);
  };
  const splitList = (s: string) => s.split(/[,、，]/).map((x) => x.trim()).filter(Boolean);
  const doEditSave = async () => {
    if (!editProd) return;
    try {
      await api.updateProduct(editProd.product_id, {
        name: eForm.name.trim() || undefined, category: eForm.category || undefined,
        match: { names: splitList(eForm.names), aliases: splitList(eForm.aliases), exclude: splitList(eForm.exclude) },
        competitors: splitList(eForm.competitors),
      });
      setEditProd(null); loadProds();
    } catch { /* noop */ }
  };
  const openSettings = () => {
    setShowSet(true);
    api.settingsLlm().then(setCfg).catch(() => setCfg(null));
  };
  const loadProds = () => { api.products().then(setProds).catch(() => {}); };
  useEffect(loadProds, []);

  const [company, setCompany] = useState<any | null>(null);
  const companyTitle = company?.name || '';
  useEffect(() => { api.company().then(setCompany).catch(() => {}); }, []);
  const [showCo, setShowCo] = useState(false);
  const [coName, setCoName] = useState('');
  const [coMsg, setCoMsg] = useState('');
  const [usr, setUsr] = useState<any[]>([]);
  const [nu, setNu] = useState({ username: '', password: '', role: 'operator' });
  const [lf, setLf] = useState({ base_url: '', model: '', api_key: '' });
  const ROLE_LABEL: Record<string, string> = {
    admin: '管理员', operator: '运营', fact_reviewer: '审核员',
    annotator: '标注员', editor: '编辑', client: '客户',
  };
  const openCompany = () => {
    setShowCo(true); setCoName(companyTitle); setCoMsg('');
    api.users().then(setUsr).catch(() => {});
    api.settingsLlm().then((c) => setLf({ base_url: c.base_url || '', model: c.model || '', api_key: '' })).catch(() => {});
  };
  const saveCo = async () => {
    try {
      const c = await api.setCompany(coName);
      setCompany(c); setCoMsg('公司名已保存'); loadProds();
    } catch (e) { setCoMsg(String(e)); }
  };
  const addUser = async () => {
    if (!nu.username.trim() || !nu.password) { setCoMsg('用户名与口令必填'); return; }
    try {
      await api.userAdd({ username: nu.username.trim(), password: nu.password, role: nu.role });
      setNu({ username: '', password: '', role: 'operator' }); setCoMsg('');
      api.users().then(setUsr).catch(() => {});
    } catch (e) { setCoMsg(String(e)); }
  };
  const resetPw = async (id: string, name: string) => {
    const p = window.prompt(`为「${name}」设置新口令（该账号会被强制重新登录）`);
    if (!p) return;
    try { await api.userUpd(id, { password: p }); setCoMsg('口令已重置'); } catch (e) { setCoMsg(String(e)); }
  };
  const delUsr = async (id: string, name: string) => {
    if (!window.confirm(`删除账号「${name}」？`)) return;
    try { await api.userDel(id); api.users().then(setUsr).catch(() => {}); } catch (e) { setCoMsg(String(e)); }
  };
  const saveLlm = async () => {
    try {
      await api.llmSave({ base_url: lf.base_url || undefined, model: lf.model || undefined, api_key: lf.api_key || undefined });
      setLf({ ...lf, api_key: '' }); setCoMsg('API 配置已保存');
    } catch (e) { setCoMsg(String(e)); }
  };
  const probeLlm = async () => {
    setCoMsg('探活中…');
    try { const r = await api.llmProbe(); setCoMsg(r.ok ? `API 可达（${r.msg}）` : `API 不可达：${r.msg}`); }
    catch (e) { setCoMsg(String(e)); }
  };
  const delProd = async (id: string) => {
    try {
      await api.delProduct(id);
      loadProds();
      if (product === id) {
        const rest = prods.filter((p) => p.product_id !== id);
        if (rest.length) onProduct(rest[0].product_id);
      }
    } catch { /* noop */ }
  };
  const doCreate = async () => {
    if (!pname.trim()) return;
    try {
      const p = await api.createProduct({ name: pname.trim(), category: pcat });
      setShowProd(false); setPname('');
      loadProds();
      if (p?.product_id) onProduct(p.product_id);
    } catch { /* noop */ }
  };

  const byCompany: Record<string, any[]> = {};
  prods.forEach((p) => { (byCompany[p.company_name || '公司'] ||= []).push(p); });

  return (
    <aside className="sidebar">
      <div className="brand">
        <div className="brand-logo">G</div>
        <span className="brand-badge">GEO</span>
      </div>

      {isAdmin && <button className="new-btn" onClick={() => setShowProd(true)}>＋ 新建产品</button>}

      <div className="wb-card">
        <div className="section-label" style={{ padding: '0 0 4px' }}><span>{companyTitle}</span></div>
        <div className="wb-list">
          {Object.entries(byCompany).map(([cname, ps]) => (
            <div key={cname || '_'}>
              {cname && cname !== companyTitle && <div className="tree-company">🏢 {cname}</div>}
              {ps.map((p) => (
                <div key={p.product_id} className={`tree-item${product === p.product_id ? ' active' : ''}`}
                     onClick={() => onProduct(p.product_id)}>
                  <span className="t"> {p.name}</span>
                  {isAdmin && <button className="tree-del" title="品牌配置"
                          onClick={(e) => { e.stopPropagation(); openEdit(p); }}>✎</button>}
                  {isAdmin && <button className="tree-del" title="删除产品"
                          onClick={(e) => { e.stopPropagation(); delProd(p.product_id); }}>×</button>}
                </div>
              ))}
            </div>
          ))}
        </div>
      </div>

      <div className="nav-scroll">
        {SECTIONS.map((sec) => {
          const items = sec.items.filter((n) => PAGE_ROLES[n.key].includes(role));
          if (!items.length) return null;
          return (
            <div key={sec.title}>
              <div className="section-label"><span>{sec.title}</span></div>
              {items.map((n) => (
                <div
                  key={n.key}
                  className={`nav-item${page === n.key ? ' active' : ''}`}
                  onClick={() => onNavigate(n.key)}
                >
                  <span>{n.icon}</span>
                  <span>{n.label}</span>
                </div>
              ))}
            </div>
          );
        })}
      </div>

      {canSettings && (
        <div className="sidebar-foot">
          {isAdmin && <div className="nav-item" onClick={openCompany}><span>🏢</span><span>输入公司</span></div>}
          <div className="nav-item" onClick={openSettings}><span>⚙</span><span>设置</span></div>
        </div>
      )}
      {showCo && (
        <div className="modal-mask" onClick={() => setShowCo(false)}>
          <div className="modal" onClick={(e) => e.stopPropagation()} style={{ width: 460, maxWidth: '92vw' }}>
            <div className="modal-head">公司 · 账号 · API</div>
            {coMsg && <div className="muted" style={{ marginBottom: 8 }}>{coMsg}</div>}
            <div className="section-label" style={{ padding: '2px 0' }}><span>公司名称</span></div>
            <div style={{ display: 'flex', gap: 8 }}>
              <input placeholder="未输入则留空" value={coName} style={{ flex: 1 }}
                     onChange={(e) => setCoName(e.target.value)} />
              <button className="btn btn-primary" onClick={saveCo}>保存</button>
            </div>
            <div className="section-label" style={{ padding: '10px 0 2px' }}><span>账号管理</span></div>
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
            <div className="section-label" style={{ padding: '10px 0 2px' }}><span>API（LLM）</span></div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              <input placeholder="base_url（如 http://127.0.0.1:8082/v1）" value={lf.base_url}
                     onChange={(e) => setLf({ ...lf, base_url: e.target.value })} />
              <input placeholder="model" value={lf.model}
                     onChange={(e) => setLf({ ...lf, model: e.target.value })} />
              <input placeholder="api_key（留空保持原值）" type="password" value={lf.api_key}
                     onChange={(e) => setLf({ ...lf, api_key: e.target.value })} />
              <div style={{ textAlign: 'right' }}>
                <button className="btn" onClick={probeLlm}>探活</button>{' '}
                <button className="btn btn-primary" onClick={saveLlm}>保存</button>
              </div>
            </div>
            <div style={{ marginTop: 10, textAlign: 'right' }}>
              <button className="btn" onClick={() => setShowCo(false)}>关闭</button>
            </div>
          </div>
        </div>
      )}
      {showProd && (
        <div className="modal-mask" onClick={() => setShowProd(false)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">新建产品</div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              <input placeholder="产品名称" value={pname} onChange={(e) => setPname(e.target.value)} />
              <select value={pcat} onChange={(e) => setPcat(e.target.value)}>
                <option value="手机">手机</option>
                <option value="汽车">汽车</option>
                <option value="其他">其他</option>
              </select>
            </div>
            <div style={{ marginTop: 12, textAlign: 'right' }}>
              <button className="btn" onClick={() => setShowProd(false)}>取消</button>{' '}
              <button className="btn btn-primary" onClick={doCreate}>创建</button>
            </div>
          </div>
        </div>
      )}
      {editProd && (
        <div className="modal-mask" onClick={() => setEditProd(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">品牌配置 · {editProd.product_id}</div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              <input placeholder="产品名称" value={eForm.name} onChange={(e) => setEForm({ ...eForm, name: e.target.value })} />
              <input placeholder="品牌名（多个用、分隔）" value={eForm.names} onChange={(e) => setEForm({ ...eForm, names: e.target.value })} />
              <input placeholder="别名/写法（如英文名）" value={eForm.aliases} onChange={(e) => setEForm({ ...eForm, aliases: e.target.value })} />
              <input placeholder="剔除词（不算品牌出现的词）" value={eForm.exclude} onChange={(e) => setEForm({ ...eForm, exclude: e.target.value })} />
              <input placeholder="竞品监视名单" value={eForm.competitors} onChange={(e) => setEForm({ ...eForm, competitors: e.target.value })} />
              <div className="muted" style={{ fontSize: 12 }}>逗号/顿号分隔；名单用于打分抽取的品牌判定与竞品关注。</div>
            </div>
            <div style={{ marginTop: 12, textAlign: 'right' }}>
              <button className="btn" onClick={() => setEditProd(null)}>取消</button>{' '}
              <button className="btn btn-primary" onClick={doEditSave}>保存</button>
            </div>
          </div>
        </div>
      )}
      {showSet && (
        <div className="modal-mask" onClick={() => setShowSet(false)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">设置 · LLM API 配置（只读）</div>
            {cfg ? (
              <div style={{ fontSize: 13, lineHeight: 2 }}>
                <div>base_url：{cfg.base_url}</div>
                <div>model：{cfg.model}</div>
                <div>api_key：{cfg.api_key_masked}</div>
              </div>
            ) : <div className="muted">加载中…</div>}
            <div style={{ marginTop: 12, textAlign: 'right' }}>
              <button className="btn" onClick={() => setShowSet(false)}>关闭</button>
            </div>
          </div>
        </div>
      )}
    </aside>
  );
}