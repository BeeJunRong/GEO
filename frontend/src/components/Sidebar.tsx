import { useEffect, useState } from 'react';
import { api } from '../api';
import type { PageKey } from '../App';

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

export default function Sidebar({ page, onNavigate, product, onProduct }: {
  page: PageKey; onNavigate: (p: PageKey) => void; product: string; onProduct: (id: string) => void;
}) {
  const [showSet, setShowSet] = useState(false);
  const [cfg, setCfg] = useState<any>(null);
  const [prods, setProds] = useState<any[]>([]);
  const [showProd, setShowProd] = useState(false);
  const [pname, setPname] = useState('');
  const [pcat, setPcat] = useState('手机');
  const openSettings = () => {
    setShowSet(true);
    api.settingsLlm().then(setCfg).catch(() => setCfg(null));
  };
  const loadProds = () => { api.products().then(setProds).catch(() => {}); };
  useEffect(loadProds, []);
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

      <button className="new-btn" onClick={() => setShowProd(true)}>＋ 新建产品</button>

      <div className="wb-card">
        <div className="section-label" style={{ padding: '0 0 4px' }}><span>工作台</span></div>
        <div className="wb-list">
          {Object.entries(byCompany).map(([cname, ps]) => (
            <div key={cname}>
              <div className="tree-company">🏢 {cname}</div>
              {ps.map((p) => (
                <div key={p.product_id} className={`tree-item${product === p.product_id ? ' active' : ''}`}
                     onClick={() => onProduct(p.product_id)}>
                  <span className="t"> {p.name}</span>
                  <button className="tree-del" title="删除产品"
                          onClick={(e) => { e.stopPropagation(); delProd(p.product_id); }}>×</button>
                </div>
              ))}
            </div>
          ))}
        </div>
      </div>

      <div className="nav-scroll">
        {SECTIONS.map((sec) => (
          <div key={sec.title}>
            <div className="section-label"><span>{sec.title}</span></div>
            {sec.items.map((n) => (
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
        ))}
      </div>

      <div className="sidebar-foot">
        <div className="nav-item" onClick={openSettings}><span>⚙</span><span>设置</span></div>
      </div>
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