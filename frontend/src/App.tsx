import { useState } from 'react';
import { setProduct as setApiProduct } from './api';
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
import Inspection from './pages/Inspection';

export type PageKey =
  | 'dashboard' | 'questions' | 'runs' | 'reports'
  | 'facts' | 'diagnose' | 'content'
  | 'publish' | 'retest' | 'deploy' | 'inspection';

export const PAGE_LABEL: Record<PageKey, string> = {
  dashboard: '仪表盘', questions: '问句集', runs: '评测运行', reports: '报表',
  facts: '知识库', diagnose: '缺口诊断', content: '内容生成',
  publish: '投放登记', retest: '复测对比', deploy: '官网部署', inspection: '打分抽检',
};

export default function App() {
  const [page, setPage] = useState<PageKey>('dashboard');
  const [product, setProductState] = useState('p-huawei-phone');
  const setProduct = (id: string) => { setProductState(id); setApiProduct(id); };

  return (
    <div className="app">
      <Sidebar page={page} onNavigate={setPage} product={product} onProduct={setProduct} />
      <div className="main">
        <Topbar page={page} />
        <div className="content">
          {page === 'dashboard' && <Dashboard key={product} onNavigate={setPage} />}
          {page === 'questions' && <Questions key={product} />}
          {page === 'runs' && <Runs key={product} />}
          {page === 'reports' && <Reports key={product} />}
          {page === 'facts' && <Facts key={product} />}
          {page === 'diagnose' && <Diagnose key={product} />}
          {page === 'content' && <Content key={product} />}
          {page === 'publish' && <Publish key={product} />}
          {page === 'retest' && <Retest key={product} />}
          {page === 'deploy' && <Deploy key={product} />}
          {page === 'inspection' && <Inspection key={product} />}
        </div>
      </div>
    </div>
  );
}