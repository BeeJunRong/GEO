import { Fragment, useEffect, useState } from 'react';
import { api, getProduct, getToken, getUser, setProduct as setApiProduct, type AuthUser } from './api';
import Nav from './components/Nav';
import { badges, usePending } from './pages/pending';
import Login from './pages/Login';
import Dashboard from './pages/Dashboard';
import Questions from './pages/Questions';
import Runs from './pages/Runs';
import Reports from './pages/Reports';
import Facts from './pages/Facts';
import Diagnose from './pages/Diagnose';
import Where from './pages/Where';
import Content from './pages/Content';
import Publish from './pages/Publish';
import Replies from './pages/Replies';
import Retest from './pages/Retest';
import Deploy from './pages/Deploy';
import Inspection from './pages/Inspection';
import GoldSet from './pages/GoldSet';
import GoldRuns from './pages/GoldRuns';
import Verify from './pages/Verify';

const PAGE_ART = import.meta.glob<string>('./assets/art/page-*.webp', { eager: true, query: '?url', import: 'default' });

export type PageKey =
  | 'dashboard' | 'questions' | 'runs' | 'reports'
  | 'facts' | 'diagnose' | 'where' | 'content'
  | 'publish' | 'replies' | 'retest' | 'deploy' | 'inspection' | 'verify' | 'goldset' | 'goldruns';
/** 跳到别的页面时带着哪个问题，写稿时还带着稿型和要发的网站。 */
export interface Focus { question_id: string; platform?: string; format?: string; site?: string }

export const PAGE_LABEL: Record<PageKey, string> = {
  dashboard: '仪表盘', questions: '问句集', runs: '评测运行', reports: '报表',
  facts: '知识库', diagnose: '缺口诊断', where: '去哪发', content: '内容生成',
  publish: '发布', replies: '评论', retest: '复测对比', deploy: '官网部署', inspection: '打分抽检',
  verify: '矛盾复核', goldset: '评测集', goldruns: '考试成绩',
};

// 主导航四组：主栏显组名，子导航显组内页面（角色过滤后无可见页的组整组隐藏）
export const NAV_GROUPS: { key: string; label: string; pages: PageKey[] }[] = [
  { key: 'overview', label: '概览', pages: ['dashboard'] },
  { key: 'data', label: '数据', pages: ['questions', 'facts'] },
  { key: 'eval', label: '评测', pages: ['runs', 'reports', 'verify', 'inspection', 'goldset', 'goldruns'] },
  { key: 'loop', label: '优化', pages: ['diagnose', 'where', 'content', 'publish', 'replies', 'deploy', 'retest'] },
];

export const ROLE_LABEL: Record<string, string> = {
  admin: '管理员', operator: '运营', fact_reviewer: '审核员',
  annotator: '标注员', editor: '编辑', client: '客户',
};

// 与 docs/21 §2 权限矩阵一致（后端 require_role 的前端镜像，仅用于菜单可见性）
const ALL = ['admin', 'operator', 'fact_reviewer', 'annotator', 'editor', 'client'];
const STAFF = ['admin', 'operator', 'fact_reviewer', 'annotator', 'editor'];
export const PAGE_ROLES: Record<PageKey, string[]> = {
  dashboard: ALL,
  questions: STAFF,
  runs: ['admin', 'operator'],
  reports: ALL,
  facts: STAFF,
  diagnose: ['admin', 'operator'],
  where: ['admin', 'operator', 'editor'],
  content: ['admin', 'operator', 'fact_reviewer', 'annotator', 'editor'],
  publish: ['admin', 'operator', 'editor'],
  replies: ['admin', 'operator', 'fact_reviewer', 'editor'],
  retest: ['admin', 'operator', 'client'],
  deploy: ['admin', 'editor'],
  inspection: ['admin', 'fact_reviewer', 'annotator'],
  verify: ['admin', 'fact_reviewer'],
  goldset: ['admin', 'annotator'],
  goldruns: ['admin', 'annotator'],
};

export default function App() {
  const [user, setUser] = useState<AuthUser | null>(getUser());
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

  useEffect(() => {
    const onLogout = () => setUser(null);
    window.addEventListener('geo-logout', onLogout);
    if (!user && getToken()) api.me().then((u) => setUser({ username: u.username, role: u.role })).catch(() => {});
    return () => window.removeEventListener('geo-logout', onLogout);
  }, []);

  // 登录后只见授权产品：当前产品不在列表时自动切到第一个
  useEffect(() => {
    if (!user) return;
    api.products().then((ps) => {
      setNoProduct(!ps.length);
      if (ps.length && !ps.some((p: any) => p.product_id === getProduct())) setProduct(ps[0].product_id);
    }).catch(() => {});
    if (user.role !== 'client') api.company().then(setCompany).catch(() => {});  // 客户没有权限看
  }, [user, rev, product]);

  // 角色无权访问当前页时回仪表盘
  useEffect(() => {
    if (user && !PAGE_ROLES[page].includes(user.role)) setPage('dashboard');
  }, [user, page]);

  const pending = usePending(user?.role ?? '', product, page);

  if (!user) return <Login onAuthed={setUser} />;

  const logout = () => { api.logout().catch(() => {}); setUser(null); setCompany(null); };

  return (
    <div className="app">
      <Nav page={page} onNavigate={go} product={product} onProduct={setProduct} rev={rev} onRestored={() => setRev((n) => n + 1)}
           role={user.role} badges={badges(pending)} company={company} user={user} onCompany={setCompany}
           onLogout={logout} theme={theme} onTheme={() => setTheme(theme === 'dark' ? 'light' : 'dark')} />
      <div className={page === 'facts' ? 'content content-fit' : 'content'}
           style={{ ['--page-art' as string]: `url("${PAGE_ART[`./assets/art/page-${page}.webp`] ?? ''}")` }}>
        {!product && noProduct && <div className="empty">还没有可用的产品。管理员可以新建产品，或从右上角用户菜单的「回收站」恢复。</div>}
        {product && <Fragment key={`${product}:${rev}`}>
        {page === 'dashboard' && <Dashboard key={product} onNavigate={go} role={user.role} pending={pending} />}
          {page === 'questions' && <Questions key={product} role={user.role} product={product} />}
          {page === 'runs' && <Runs key={product} />}
          {page === 'reports' && <Reports key={product} role={user.role} />}
          {page === 'facts' && <Facts key={product} product={product} />}
          {page === 'diagnose' && <Diagnose key={product} onNavigate={go} />}
          {page === 'where' && <Where key={product} focus={focus} onNavigate={go} />}
          {page === 'content' && <Content key={product} focus={focus} role={user.role} />}
          {page === 'publish' && <Publish key={product} />}
          {page === 'replies' && <Replies key={product} />}
          {page === 'retest' && <Retest key={product} role={user.role} />}
          {page === 'deploy' && <Deploy key={product} />}
        {page === 'inspection' && <Inspection key={product} />}
        {page === 'verify' && <Verify key={product} onNavigate={go} />}
        {page === 'goldset' && <GoldSet key={product} />}
        {page === 'goldruns' && <GoldRuns key={product} />}
        </Fragment>}
      </div>
    </div>
  );
}
