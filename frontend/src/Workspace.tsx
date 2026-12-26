import { Fragment, useEffect, useState } from 'react';
import { api, getProduct, setProduct as setApiProduct, type AuthUser } from './api';
import { PAGE_ROLES, type Focus, type PageKey } from './App';
import Nav, { PageTabs } from './components/Nav';
import { badges, usePending } from './pages/pending';
import Dashboard from './pages/Dashboard';
import Questions from './pages/Questions';
import Runs from './pages/Runs';
import Reports from './pages/Reports';
import Facts from './pages/Facts';
import Where from './pages/Where';
import Content from './pages/Content';
import Hubs from './pages/Hubs';
import Publish from './pages/Publish';
import Replies from './pages/Replies';
import Retest from './pages/Retest';
import Site from './pages/Site';
import Inspection from './pages/Inspection';
import GoldSet from './pages/GoldSet';
import GoldRuns from './pages/GoldRuns';
import Verify from './pages/Verify';
import Answers from './pages/Answers';
import Visibility from './pages/Visibility';
import Rivals from './pages/Rivals';
import Tasks from './pages/Tasks';
import Leads from './pages/Leads';
import Topics from './pages/Topics';
import Missing from './pages/Missing';
import Pictures from './pages/Pictures';
import Recipes from './pages/Recipes';
import Brand from './pages/Brand';
import Period from './pages/Period';
import History from './pages/History';
import Notify from './pages/Notify';
import { Members, System, Trash } from './pages/Settings';

const PAGE_ART = import.meta.glob<string>('./assets/art/page-*.webp', { eager: true, query: '?url', import: 'default' });

/** 还没有自己的图的页面，先借用意思相近的。 */
const ART: Partial<Record<PageKey, string>> = {
  hubs: 'content', tasks: 'questions', leads: 'replies', brand: 'deploy', missing: 'facts', pictures: 'content', recipes: 'content', answers: 'replies', visibility: 'reports', rivals: 'retest', members: 'inspection', system: 'deploy', trash: 'facts', period: 'reports', notify: 'replies', history: 'questions',
};

/** 登录后的工作台。 */
export default function Workspace({ user, logout }: { user: AuthUser; logout: () => void }) {
  const [page, setPage] = useState<PageKey>('dashboard');
  const [product, setProductState] = useState(getProduct());
  const [focus, setFocus] = useState<Focus | null>(null);
  const go = (to: PageKey, on?: Focus) => { setFocus(on ?? null); setPage(to); };
  const setProduct = (id: string) => { setFocus(null); setProductState(id); setApiProduct(id); };
  const [rev, setRev] = useState(0);  // 恢复数据后加一，让页面和产品列表重新取数
  const [noProduct, setNoProduct] = useState(false);
  const [company, setCompany] = useState<any | null>(null);
  const [theme, setTheme] = useState(localStorage.getItem('geo-theme') || 'light');

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('geo-theme', theme);
  }, [theme]);

  // 登录后只见授权产品：当前产品不在列表时自动切到第一个
  useEffect(() => {
    if (!user) return;
    api.products().then((ps) => {
      setNoProduct(!ps.length);
      if (ps.length && !ps.some((p: any) => p.product_id === getProduct())) setProduct(ps[0].product_id);
    }).catch(() => {});
    if (user.role !== 'client') api.company().then(setCompany).catch(() => {});  // 客户没有权限看
  }, [user, rev, product]);

  // 角色无权访问当前页时回首页
  useEffect(() => {
    if (user && !PAGE_ROLES[page].includes(user.role)) setPage('dashboard');
  }, [user, page]);

  const pending = usePending(user?.role ?? '', product, page);

  return (
    <div className="app">
      <Nav page={page} onNavigate={go} product={product} onProduct={setProduct} rev={rev} role={user.role} badges={badges(pending)} company={company} user={user}
           onLogout={logout} theme={theme} onTheme={() => setTheme(theme === 'dark' ? 'light' : 'dark')} />
      <div className={page === 'facts' ? 'content content-fit' : 'content'}
           style={{ ['--page-art' as string]: `url("${PAGE_ART[`./assets/art/page-${ART[page] ?? page}.webp`] ?? ''}")` }}>
        <PageTabs page={page} role={user.role} badges={badges(pending)} onNavigate={go} />
        {!product && noProduct && !['members', 'system', 'trash', 'notify', 'history'].includes(page) && <div className="empty">还没有可用的产品。管理员可以新建产品，或到「设置 › 回收站」恢复。</div>}
        {page === 'members' && <Members />}
        {page === 'system' && <System key={product} role={user.role} company={company} onCompany={setCompany} />}
        {page === 'notify' && <Notify />}
        {page === 'history' && <History />}
        {page === 'trash' && <Trash product={product} onRestored={() => setRev((n) => n + 1)} />}
        {product && <Fragment key={`${product}:${rev}`}>
        {page === 'dashboard' && <Dashboard key={product} onNavigate={go} role={user.role} pending={pending} />}
          {page === 'questions' && <Questions key={product} role={user.role} />}
          {page === 'runs' && <Runs key={product} admin={user.role === 'admin'} />}
          {page === 'reports' && <Reports key={product} role={user.role} />}
          {page === 'period' && <Period key={product} role={user.role} />}
          {page === 'facts' && <Facts key={product} product={product} />}
          {page === 'diagnose' && <Topics key={product} focus={focus} onNavigate={go} />}
          {page === 'tasks' && <Tasks key={product} onNavigate={go} />}
          {page === 'leads' && <Leads key={product} />}
          {page === 'brand' && <Brand key={product} onNavigate={go} onSaved={() => setRev((n) => n + 1)} />}
          {page === 'missing' && <Missing key={product} onNavigate={go} />}
          {page === 'pictures' && <Pictures key={product} />}
          {page === 'recipes' && <Recipes key={product} />}
          {page === 'answers' && <Answers key={product} focus={focus} />}
          {page === 'visibility' && <Visibility key={product} onNavigate={go} />}
          {page === 'rivals' && <Rivals key={product} role={user.role} onNavigate={go} />}
          {page === 'where' && <Where key={product} focus={focus} onNavigate={go} />}
          {page === 'content' && <Content key={product} focus={focus} onNavigate={go} />}
          {page === 'hubs' && <Hubs key={product} onNavigate={go} />}
          {page === 'publish' && <Publish key={product} onNavigate={go} />}
          {page === 'replies' && <Replies key={product} />}
          {page === 'retest' && <Retest key={product} role={user.role} />}
          {page === 'deploy' && <Site key={product} role={user.role} onNavigate={go} />}
        {page === 'inspection' && <Inspection key={product} />}
        {page === 'verify' && <Verify key={product} onNavigate={go} />}
        {page === 'goldset' && <GoldSet key={product} />}
        {page === 'goldruns' && <GoldRuns key={product} />}
        </Fragment>}
      </div>
    </div>
  );
}
