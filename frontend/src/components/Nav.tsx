import { useEffect, useState } from 'react';
import { api, type AuthUser } from '../api';
import { NAV_GROUPS, PAGE_LABEL, PAGE_ROLES, type PageKey } from '../App';
import UserMenu from './UserMenu';

const CATEGORY_HINT = '品类，例如 扫地机器人、扫地机';

function SettingsIcon() {
  return (
    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor"
         strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <path d="M4 7h4M12 7h8M4 17h10M18 17h2" />
      <circle cx="10" cy="7" r="2" />
      <circle cx="16" cy="17" r="2" />
    </svg>
  );
}

// Apple 双层导航壳：44px 近黑毛玻璃主栏（页面+用户+主题） + 52px parchment 毛玻璃子栏（产品即品类）
export default function Nav({ page, onNavigate, product, onProduct, role, company,
                              user, onCompany, onLogout, theme, onTheme, rev, onRestored }: {
  page: PageKey; onNavigate: (p: PageKey) => void; product: string; onProduct: (id: string) => void;
  role: string; company: any | null; user: AuthUser;
  onCompany: (c: any | null) => void; onLogout: () => void;
  theme: string; onTheme: () => void; rev: number; onRestored: () => void;
}) {
  const isAdmin = role === 'admin';
  const [prods, setProds] = useState<any[]>([]);
  const [showProd, setShowProd] = useState(false);
  const [pname, setPname] = useState('');
  const [pcat, setPcat] = useState('');
  const [editProd, setEditProd] = useState<any | null>(null);
  const [eForm, setEForm] = useState({ name: '', category: '', names: '', aliases: '', exclude: '' });

  const loadProds = () => { api.products().then(setProds).catch(() => {}); };
  useEffect(loadProds, [rev]);

  const openEdit = (p: any) => {
    const m = p.match || {};
    setEForm({
      name: p.name || '', category: p.category === '其他' ? '' : p.category || '',
      names: (m.names || []).join('、'), aliases: (m.aliases || []).join('、'),
      exclude: (m.exclude || []).join('、'),
    });
    setEditProd(p);
  };
  const splitList = (s: string) => s.split(/[,、，]/).map((x) => x.trim()).filter(Boolean);
  const doEditSave = async () => {
    if (!editProd) return;
    try {
      await api.updateProduct(editProd.product_id, {
        name: eForm.name.trim() || undefined, category: eForm.category.trim() || '其他',
        match: { names: splitList(eForm.names), aliases: splitList(eForm.aliases), exclude: splitList(eForm.exclude) },
      });
      setEditProd(null); loadProds();
    } catch { /* noop */ }
  };
  const delProd = async (id: string) => {
    try {
      await api.delProduct(id);
      loadProds();
      if (product === id) {
        const rest = prods.filter((p) => p.product_id !== id);
        onProduct(rest[0]?.product_id ?? '');
      }
    } catch { /* noop */ }
  };
  const doCreate = async () => {
    if (!pname.trim()) return;
    try {
      const p = await api.createProduct({ name: pname.trim(), category: pcat.trim() || undefined });
      setShowProd(false); setPname(''); setPcat('');
      loadProds();
      if (p?.product_id) onProduct(p.product_id);
    } catch { /* noop */ }
  };

  // 角色可见页面 → 组内可见页；组无可见页则整组隐藏
  const groupPages = (pages: PageKey[]) => pages.filter((k) => PAGE_ROLES[k].includes(role));
  const groups = NAV_GROUPS.map((g) => ({ ...g, pages: groupPages(g.pages) })).filter((g) => g.pages.length > 0);
  const activeGroup = groups.find((g) => g.pages.includes(page)) || groups[0];
  const [openGroup, setOpenGroup] = useState<string | null>(null);
  const drop = groups.find((g) => g.key === openGroup);

  return (
    <>
      <div className="gnav" onMouseLeave={() => setOpenGroup(null)}>
        <div className="gnav-brand" onClick={() => onNavigate('dashboard')}>
          <div className="gnav-logo">G</div>
        </div>
        <nav className="gnav-links">
          {groups.map((g) => (
            <span key={g.key} className={`gnav-link${activeGroup?.key === g.key ? ' active' : ''}`}
                  onMouseEnter={() => setOpenGroup(g.pages.length > 1 ? g.key : null)}
                  onClick={() => onNavigate(g.pages[0])}>
              {g.label}
            </span>
          ))}
        </nav>
        <div className="gnav-right">
          <button className="gnav-icon" title={theme === 'dark' ? '切到浅色' : '切到深色'} onClick={onTheme}>
            {theme === 'dark' ? '☀' : '☾'}
          </button>
          <UserMenu user={user} company={company} onCompany={onCompany} onLogout={onLogout}
                    product={product} onRestored={onRestored} />
        </div>
        {/* 悬停展开面板（apple.com 式）：鼠标在组名/面板上时显示组内页面，离开即收起 */}
        {drop && (
          <div className="gnav-panel">
            <div className="gnav-panel-col">
              <div className="gnav-panel-head">{drop.label}</div>
              {drop.pages.map((k) => (
                <span key={k} className={`gnav-panel-item${page === k ? ' active' : ''}`}
                      onClick={() => { onNavigate(k); setOpenGroup(null); }}>
                  {PAGE_LABEL[k]}
                </span>
              ))}
            </div>
          </div>
        )}
      </div>

      <div className="snav">
        <div className="snav-prods">
          {prods.map((p) => (
            <span key={p.product_id} className={`prod-chip${product === p.product_id ? ' active' : ''}`}
                  onClick={() => onProduct(p.product_id)}>
              {p.name}
              {isAdmin && <button className="mini-act" title="品牌设置" aria-label="品牌设置"
                     onClick={(e) => { e.stopPropagation(); openEdit(p); }}><SettingsIcon /></button>}
              {isAdmin && <button className="mini-act" title="删除产品"
                     onClick={(e) => { e.stopPropagation(); delProd(p.product_id); }}>×</button>}
            </span>
          ))}
          {isAdmin && <button className="prod-add" onClick={() => setShowProd(true)}>＋ 新建产品</button>}
        </div>
        {company?.name && <span className="snav-company">{company.name}</span>}
      </div>

      {showProd && (
        <div className="modal-mask" onClick={() => setShowProd(false)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">新建产品</div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <input placeholder="产品名称" value={pname} onChange={(e) => setPname(e.target.value)} />
              <input placeholder={CATEGORY_HINT} value={pcat} onChange={(e) => setPcat(e.target.value)} />
              <div className="muted" style={{ fontSize: 12 }}>AI 出题要用品类，写具体一点；没填不能出题。有几种叫法都写上，用顿号隔开。</div>
            </div>
            <div style={{ marginTop: 16, textAlign: 'right' }}>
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
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <input placeholder="产品名称" value={eForm.name} onChange={(e) => setEForm({ ...eForm, name: e.target.value })} />
              <input placeholder={CATEGORY_HINT} value={eForm.category} onChange={(e) => setEForm({ ...eForm, category: e.target.value })} />
              <div className="muted" style={{ fontSize: 12 }}>AI 出题要用品类，写具体一点；没填不能出题。有几种叫法都写上，用顿号隔开。</div>
              <input placeholder="品牌名（多个用、分隔）" value={eForm.names} onChange={(e) => setEForm({ ...eForm, names: e.target.value })} />
              <input placeholder="别名/写法（如英文名，不用区分大小写）" value={eForm.aliases} onChange={(e) => setEForm({ ...eForm, aliases: e.target.value })} />
              <input placeholder="剔除词（不算品牌出现的词）" value={eForm.exclude} onChange={(e) => setEForm({ ...eForm, exclude: e.target.value })} />
              <div className="muted" style={{ fontSize: 12 }}>逗号/顿号分隔；其它品牌由 LLM 从回答原文抽取排名（不设竞品名单）。</div>
            </div>
            <div style={{ marginTop: 16, textAlign: 'right' }}>
              <button className="btn" onClick={() => setEditProd(null)}>取消</button>{' '}
              <button className="btn btn-primary" onClick={doEditSave}>保存</button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
