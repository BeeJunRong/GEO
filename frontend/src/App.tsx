import { lazy, Suspense, useEffect, useState } from 'react';
import { api, getToken, type AnswerShow, type AuthUser } from './api';
import Login from './pages/Login';
import Landing from './pages/Landing';

// 工作台单独一包：没登录的访客不用下载。打开登录页或带着登录状态进来时就开始取
const load = () => import('./Workspace');
const Workspace = lazy(load);

export type PageKey =
  | 'dashboard' | 'questions' | 'runs' | 'reports'
  | 'facts' | 'diagnose' | 'where' | 'content'
  | 'hubs' | 'publish' | 'replies' | 'retest' | 'deploy' | 'inspection' | 'verify' | 'goldset' | 'goldruns'
  | 'tasks' | 'leads' | 'brand' | 'missing' | 'pictures' | 'recipes' | 'answers' | 'visibility' | 'rivals' | 'members' | 'system' | 'trash' | 'period' | 'notify' | 'history';
/** 跳到别的页面时带着哪个问题，写稿时还带着稿型和要发的网站。 */
export interface Focus { round?: number; question_id?: string; draft_id?: string; platform?: string; show?: AnswerShow; format?: string; site?: string }

export const PAGE_LABEL: Record<PageKey, string> = {
  dashboard: '今天', questions: '问题', runs: '采集', reports: '诊断报告',
  facts: '知识库', diagnose: '选题', where: '来源', content: '稿件',
  hubs: '专题', publish: '发布', replies: '评论', retest: '优化效果', deploy: '官网', inspection: '打分抽检',
  verify: '说错的', goldset: '评测集', goldruns: '考试成绩',
  tasks: '任务', leads: '留言', brand: '品牌', missing: '缺什么资料', pictures: '图片库', recipes: '写稿要求', answers: '回答', visibility: '可见度', rivals: '竞品', members: '成员', system: '公司和接口', trash: '回收站', period: '日周月报', notify: '通知', history: '操作日志',
};

/** 左侧菜单：最多 7 项、只有一层；每项里最多 6 个标签，一个标签只回答一个问题（docs/31 §1）。 */
export type MenuKey = 'home' | 'watch' | 'analyze' | 'improve' | 'report' | 'brand' | 'setup';
export const MENU: { key: MenuKey; label: string; pages: PageKey[] }[] = [
  { key: 'home', label: '首页', pages: ['dashboard', 'tasks', 'leads'] },
  { key: 'watch', label: '监测', pages: ['answers', 'questions', 'runs'] },
  { key: 'analyze', label: '分析', pages: ['visibility', 'rivals', 'where', 'verify'] },
  { key: 'improve', label: '优化', pages: ['diagnose', 'content', 'hubs', 'publish', 'replies', 'deploy'] },
  { key: 'report', label: '报告', pages: ['reports', 'period', 'retest'] },
  { key: 'brand', label: '品牌资料', pages: ['brand', 'facts', 'recipes', 'pictures', 'missing'] },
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
  leads: ['admin', 'operator'],
  brand: STAFF,
  missing: STAFF,
  pictures: STAFF,
  recipes: ['admin', 'operator', 'editor'],
  hubs: ['admin', 'operator', 'editor'],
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

  useEffect(() => { if (login || checking) load().catch(() => {}); }, [login, checking]);

  const waiting = <div className="login-wrap" role="status">正在确认登录状态…</div>;
  if (checking) return waiting;
  if (!user) return login
    ? <Login onAuthed={u => { resetRoute(); setUser(u); }} />
    : <Landing />;
  return <Suspense fallback={waiting}><Workspace user={user} logout={() => {
    setChecking(true);
    setUser(null);
    resetRoute();
    api.logout().catch(() => {}).finally(() => setChecking(false));
  }} /></Suspense>;
}
