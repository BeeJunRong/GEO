import { useState } from 'react';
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

const WORKSPACES = [
  { key: 'huawei', label: '华为手机 · 问句集 v1', tag: '试点' },
  { key: 'xiaomi', label: '竞品：小米（仅分析）', tag: '—' },
];

export default function Sidebar({ page, onNavigate }: { page: PageKey; onNavigate: (p: PageKey) => void }) {
  const [showSet, setShowSet] = useState(false);
  const [cfg, setCfg] = useState<any>(null);
  const [ws, setWs] = useState('huawei');
  const openSettings = () => {
    setShowSet(true);
    api.settingsLlm().then(setCfg).catch(() => setCfg(null));
  };
  return (
    <aside className="sidebar">
      <div className="brand">
        <div className="brand-logo">G</div>
        <span className="brand-badge">GEO</span>
      </div>

      <button className="new-btn" onClick={() => onNavigate('runs')}>＋ 新建评测运行</button>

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

      <div style={{ marginTop: 'auto', paddingTop: 10, borderTop: '1px solid var(--border)' }}>
        <div className="section-label"><span>工作台</span></div>
        {WORKSPACES.map((w) => (
          <div key={w.key} className={`tree-item${ws === w.key ? ' active' : ''}`} onClick={() => setWs(w.key)}>
            <span className="t">🗀 {w.label}</span>
            <span className="time">{w.tag}</span>
          </div>
        ))}
        <div className="nav-item" onClick={openSettings} style={{ marginTop: 6 }}><span>⚙</span><span>设置</span></div>
      </div>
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