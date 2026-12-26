import { useEffect, useRef, useState } from 'react';
import { api, type AuthUser } from '../api';
import { MENU, PAGE_LABEL, QUALITY, tabsOf, type PageKey } from '../App';
import UserMenu from './UserMenu';
import { tr } from '../i18n';
import Assistant from './Assistant';
import Icon from './icons';
import LangSwitch from './LangSwitch';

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

type Badges = Partial<Record<PageKey, number>>;

/** 页面顶上的标签：同一个菜单里的几个页面。只有一个能看时不显示。 */
export function PageTabs({ page, role, badges, onNavigate }: {
  page: PageKey; role: string; badges: Badges; onNavigate: (p: PageKey) => void;
}) {
  const tabs = tabsOf(MENU.find((m) => m.pages.includes(page))!, role);
  const quality = tabs.filter((k) => QUALITY.includes(k));
  const top = tabs.filter((k) => !QUALITY.includes(k) || k === quality[0]);
  const row = (keys: PageKey[], name: string, cls: string, merged: boolean) => keys.length > 1 && (
    <nav className={cls} aria-label={name}>
      {keys.map((k) => {
        const group = merged && QUALITY.includes(k);
        return (
          <button key={k} aria-current={k === page || (group && QUALITY.includes(page)) ? 'page' : undefined} onClick={() => onNavigate(k)}>
            {group ? '质量把关' : PAGE_LABEL[k]}{!!badges[k] && <i className="side-n" aria-label={`${badges[k]} 件等处理`}>{badges[k]}</i>}
          </button>
        );
      })}
    </nav>
  );
  return <>{row(top, '这一项里的页面', 'ptabs', true)}{QUALITY.includes(page) && row(quality, '质量把关', 'ptabs ptabs-sub', false)}</>;
}

// 外框：左侧菜单 + 顶栏（产品、主题、用户）
export default function Nav({ page, onNavigate, product, onProduct, role, company,
                              user, onLogout, theme, onTheme, rev, badges }: {
  page: PageKey; onNavigate: (p: PageKey) => void; product: string; onProduct: (id: string) => void;
  role: string; company: any | null; user: AuthUser;
  onLogout: () => void;
  theme: string; onTheme: () => void; rev: number;
  badges: Badges;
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

  const menu = MENU.map((m) => ({ ...m, pages: tabsOf(m, role) })).filter((m) => m.pages.length > 0);

  return (
    <>
      <aside className="side">
        <button className="side-brand" onClick={() => onNavigate('dashboard')}><span className="side-logo" aria-hidden="true">G</span>GEO</button>
        <nav aria-label="页面">
          {menu.map((m) => {
            const waiting = m.pages.reduce((n, k) => n + (badges[k] ?? 0), 0);
            return (
              <button key={m.key} className={`side-item${m.key === 'setup' ? ' side-setup' : ''}`} aria-current={m.pages.includes(page) ? 'page' : undefined}
                      onClick={() => onNavigate(m.pages[0])}>
                <Icon name={m.key} />{m.label}
                {!!waiting && <i className="side-n" aria-label={`${waiting} 件等处理`}>{waiting}</i>}
              </button>
            );
          })}
        </nav>
      </aside>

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
        <div className="snav-right">
          {role !== 'client' && product && <Assistant key={product} go={onNavigate} />}
          <PageFinder role={role} go={onNavigate} />
          <button className="snav-icon" title={theme === 'dark' ? '切到浅色' : '切到深色'} onClick={onTheme}>
            {theme === 'dark' ? '☀' : '☾'}
          </button>
          <LangSwitch className="snav-ask" />
          <UserMenu user={user} onLogout={onLogout} />
        </div>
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
              <div className="muted" style={{ fontSize: 12 }}>逗号/顿号分隔；竞品名单在「分析 › 竞品」里填。</div>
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

function PageFinder({ role, go }: { role: string; go: (p: PageKey) => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [query, setQuery] = useState('');
  const choices = MENU.flatMap(m => tabsOf(m, role).map(page => ({ page, name: tr(m.label) + ' / ' + tr(PAGE_LABEL[page]) })))
    .filter(item => item.name.toLowerCase().includes(query.trim().toLowerCase()));
  function show() {
    if (document.querySelector('dialog[open], .modal-mask, .drawer-mask')) return;
    setQuery('');
    dialog.current?.showModal();
    dialog.current?.querySelector('input')?.focus();
  }
  useEffect(() => {
    function shortcut(e: KeyboardEvent) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); show(); }
    }
    window.addEventListener('keydown', shortcut);
    return () => window.removeEventListener('keydown', shortcut);
  }, []);
  function choose(page: PageKey) { dialog.current?.close(); go(page); }
  return <>
    <button className="snav-icon" aria-label="查找页面" title="查找页面 Ctrl / ⌘ + K" onClick={show}>
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
    </button>
    <dialog ref={dialog} className="page-finder" aria-label="查找页面">
      <div className="matrix-tools">
        <input type="search" placeholder="查找页面，例如：竞品" aria-label="页面名称" value={query}
          onChange={e => setQuery(e.target.value)} onKeyDown={e => {
            if (e.key === 'Enter' && !e.nativeEvent.isComposing && choices.length) choose(choices[0].page);
          }} />
        <button className="btn" onClick={() => dialog.current?.close()}>关闭</button>
      </div>
      {choices.map(item => <button key={item.page} className="find-choice" onClick={() => choose(item.page)}>{item.name}</button>)}
      {!choices.length && <p className="muted">没有匹配页面</p>}
    </dialog>
  </>;
}
