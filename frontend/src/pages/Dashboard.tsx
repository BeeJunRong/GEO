import { useEffect, useState } from 'react';
import { api } from '../api';
import type { PageKey } from '../App';

export default function Dashboard({ onNavigate }: { onNavigate: (p: PageKey) => void }) {
  const [mongo, setMongo] = useState<boolean | null>(null);
  const [qCount, setQCount] = useState<number | null>(null);
  const [rCount, setRCount] = useState<number | null>(null);
  const [err, setErr] = useState('');

  useEffect(() => {
    (async () => {
      try {
        const h = await api.health();
        setMongo(h.mongo);
        const qs = await api.questions();
        setQCount(qs.length);
        const rs = await api.reports();
        setRCount(rs.length);
      } catch (e) {
        setErr(String(e));
      }
    })();
  }, []);

  return (
    <div>
      <h1 className="page-title">仪表盘</h1>
      <div className="page-sub">GEO 评测平台总览 · 试点：华为手机 / 竞品小米</div>
      {err && <div className="error">加载失败：{err}（请确认后端已启动）</div>}
      <div className="cards">
        <div className="card">
          <div className="k">MongoDB</div>
          <div className="v">{mongo === null ? '…' : mongo ? '正常' : '断开'}</div>
        </div>
        <div className="card">
          <div className="k">问句数（v1）</div>
          <div className="v">{qCount ?? '…'}</div>
        </div>
        <div className="card">
          <div className="k">报表数</div>
          <div className="v">{rCount ?? '…'}</div>
        </div>
        <div className="card">
          <div className="k">采集平台</div>
          <div className="v" style={{ fontSize: 16 }}>豆包（未验证）</div>
        </div>
      </div>
      <div className="toolbar">
        <button className="btn btn-primary" onClick={() => onNavigate('runs')}>触发评测运行</button>
        <button className="btn" onClick={() => onNavigate('reports')}>查看报表</button>
      </div>
      <p className="muted">
        说明：采集（豆包）需交互登录且选择器未实测，状态为「未验证」；本仪表盘仅展示已入库数据。
      </p>
    </div>
  );
}