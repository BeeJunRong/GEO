import { Fragment, useEffect, useState } from 'react';
import { api, getProduct, getToken, setProduct as setApiProduct, type AnswerShow, type AuthUser } from './api';
import Nav, { PageTabs } from './components/Nav';
import { badges, usePending } from './pages/pending';
import Login from './pages/Login';
import Landing from './pages/Landing';
import Dashboard from './pages/Dashboard';
import Questions from './pages/Questions';
import Runs from './pages/Runs';
import Reports from './pages/Reports';
import Facts from './pages/Facts';
import Where from './pages/Where';
import Content from './pages/Content';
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
import Topics from './pages/Topics';
import Missing from './pages/Missing';
import Brand from './pages/Brand';
import Period from './pages/Period';
import History from './pages/History';
import Notify from './pages/Notify';
import { Members, System, Trash } from './pages/Settings';

const PAGE_ART = import.meta.glob<string>('./assets/art/page-*.webp', { eager: true, query: '?url', import: 'default' });

export type PageKey =
  | 'dashboard' | 'questions' | 'runs' | 'reports'
  | 'facts' | 'diagnose' | 'where' | 'content'
  | 'publish' | 'replies' | 'retest' | 'deploy' | 'inspection' | 'verify' | 'goldset' | 'goldruns'
  | 'tasks' | 'brand' | 'missing' | 'answers' | 'visibility' | 'rivals' | 'members' | 'system' | 'trash' | 'period' | 'notify' | 'history';
/** 跳到别的页面时带着哪个问题，写稿时还带着稿型和要发的网站。 */
export interface Focus { round?: number; question_id?: string; draft_id?: string; platform?: string; show?: AnswerShow; format?: string; site?: string }

export const PAGE_LABEL: Record<PageKey, string> = {
  dashboard: '今天', questions: '问题', runs: '采集', reports: '诊断报告',
  facts: '知识库', diagnose: '选题', where: '来源', content: '稿件',
  publish: '发布', replies: '评论', retest: '优化效果', deploy: '官网', inspection: '打分抽检',
  verify: '说错的', goldset: '评测集', goldruns: '考试成绩',
  tasks: '任务', brand: '品牌', missing: '缺什么资料', answers: '回答', visibility: '可见度', rivals: '竞品', members: '成员', system: '公司和接口', trash: '回收站', period: '日周月报', notify: '通知', history: '操作日志',
};

/** 左侧菜单：最多 7 项、只有一层；每项里最多 6 个标签，一个标签只回答一个问题（docs/31 §1）。 */
export type MenuKey = 'home' | 'watch' | 'analyze' | 'improve' | 'report' | 'brand' | 'setup';
export const MENU: { key: MenuKey; label: string; pages: PageKey[] }[] = [
  { key: 'home', label: '首页', pages: ['dashboard', 'tasks'] },
  { key: 'watch', label: '监测', pages: ['answers', 'questions', 'runs'] },
  { key: 'analyze', label: '分析', pages: ['visibility', 'rivals', 'where', 'verify'] },
  { key: 'improve', label: '优化', pages: ['diagnose', 'content', 'publish', 'replies', 'deploy'] },
  { key: 'report', label: '报告', pages: ['reports', 'period', 'retest'] },
  { key: 'brand', label: '品牌资料', pages: ['brand', 'facts', 'missing'] },
  { key: 'setup', label: '设置', pages: ['members', 'system', 'notify', 'history', 'inspection', 'goldset', 'goldruns', 'trash'] },
];
/** 合成一个标签的几页，点进去再选。 */
export const QUALITY: PageKey[] = ['inspection', 'goldset', 'goldruns'];
/** 这个角色在这一项里能看的标签。一个都没有，这一项就不出现在菜单里。 */
export const tabsOf = (menu: { pages: PageKey[] }, role: string) => menu.pages.filter((p) => PAGE_ROLES[p].includes(role));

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
  period: ALL,
  facts: STAFF,
  diagnose: ['admin', 'operator', 'editor'],
  where: ['admin', 'operator', 'editor'],
  content: ['admin', 'fact_reviewer', 'editor'],
  tasks: STAFF,
  brand: STAFF,
  missing: STAFF,
  publish: ['admin', 'operator', 'editor'],
  replies: ['admin', 'operator', 'fact_reviewer', 'editor'],
  retest: ['admin', 'operator', 'client'],
  deploy: ['admin', 'operator', 'editor'],
  inspection: ['admin', 'fact_reviewer', 'annotator'],
  verify: ['admin', 'fact_reviewer'],
  goldset: ['admin', 'annotator'],
  goldruns: ['admin', 'annotator'],
  answers: STAFF,
  visibility: STAFF,
  rivals: STAFF,
  members: ['admin'],
  system: STAFF,
  trash: ['admin'],
  notify: ['admin'],
  history: ['admin'],
};

/** 还没有自己的图的页面，先借用意思相近的。 */
const ART: Partial<Record<PageKey, string>> = {
  tasks: 'questions', brand: 'deploy', missing: 'facts', answers: 'replies', visibility: 'reports', rivals: 'retest', members: 'inspection', system: 'deploy', trash: 'facts', period: 'reports', notify: 'replies', history: 'questions',
};

export default function App() {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [checking, setChecking] = useState(Boolean(getToken()));
  const [login, setLogin] = useState(location.hash === '#login');

  function resetRoute() {
    history.replaceState(null, '', location.pathname + location.search);
    setLogin(false);
    window.scrollTo(0, 0);
  }
  useEffect(() => {
    let active = true;
    const route = () => {
      setLogin(location.hash === '#login');
      if (location.hash === '#login') window.scrollTo(0, 0);
    };
    const expired = () => { setUser(null); resetRoute(); };
    window.addEventListener('hashchange', route);
    window.addEventListener('geo-logout', expired);
    if (getToken()) {
      api.restoreSession().then(u => { if (active) setUser(u); })
        .catch(() => { /* Missing or expired session stays outside the workspace. */ })
        .finally(() => { if (active) setChecking(false); });
    }
    return () => {
      active = false;
      window.removeEventListener('hashchange', route);
      window.removeEventListener('geo-logout', expired);
    };
  }, []);

  if (checking) return <div className="login-wrap" role="status">正在确认登录状态…</div>;
  if (!user) return login
    ? <Login onAuthed={u => { resetRoute(); setUser(u); }} />
    : <Landing />;
  return <Workspace user={user} logout={() => {
    setChecking(true);
    setUser(null);
    resetRoute();
    api.logout().catch(() => {}).finally(() => setChecking(false));
  }} />;
}

function Workspace({ user, logout }: { user: AuthUser; logout: () => void }) {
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
          {page === 'brand' && <Brand key={product} onNavigate={go} onSaved={() => setRev((n) => n + 1)} />}
          {page === 'missing' && <Missing key={product} onNavigate={go} />}
          {page === 'answers' && <Answers key={product} focus={focus} />}
          {page === 'visibility' && <Visibility key={product} onNavigate={go} />}
          {page === 'rivals' && <Rivals key={product} role={user.role} onNavigate={go} />}
          {page === 'where' && <Where key={product} focus={focus} onNavigate={go} />}
          {page === 'content' && <Content key={product} focus={focus} onNavigate={go} />}
          {page === 'publish' && <Publish key={product} />}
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
