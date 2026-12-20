import { useState } from 'react';
import Sidebar from './components/Sidebar';
import Topbar from './components/Topbar';
import Dashboard from './pages/Dashboard';
import Questions from './pages/Questions';
import Runs from './pages/Runs';
import Reports from './pages/Reports';
import Facts from './pages/Facts';
import Diagnose from './pages/Diagnose';
import Content from './pages/Content';
import Publish from './pages/Publish';
import Retest from './pages/Retest';
import Deploy from './pages/Deploy';

export type PageKey =
  | 'dashboard' | 'questions' | 'runs' | 'reports'
  | 'facts' | 'diagnose' | 'content'
  | 'publish' | 'retest' | 'deploy';

export const PAGE_LABEL: Record<PageKey, string> = {
  dashboard: '仪表盘', questions: '问句集', runs: '评测运行', reports: '报表',
  facts: '知识库', diagnose: '缺口诊断', content: '内容生成',
  publish: '投放登记', retest: '复测对比', deploy: '官网部署',
};

export default function App() {
  const [page, setPage] = useState<PageKey>('dashboard');
  return (
    <div className="app">
      <Sidebar page={page} onNavigate={setPage} />
      <div className="main">
        <Topbar page={page} />
        <div className="content">
          {page === 'dashboard' && <Dashboard onNavigate={setPage} />}
          {page === 'questions' && <Questions />}
          {page === 'runs' && <Runs />}
          {page === 'reports' && <Reports />}
          {page === 'facts' && <Facts />}
          {page === 'diagnose' && <Diagnose />}
          {page === 'content' && <Content />}
          {page === 'publish' && <Publish />}
          {page === 'retest' && <Retest />}
          {page === 'deploy' && <Deploy />}
        </div>
      </div>
    </div>
  );
}