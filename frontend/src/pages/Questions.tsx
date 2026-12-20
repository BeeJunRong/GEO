import { useEffect, useState } from 'react';
import { api, type Question } from '../api';

export default function Questions() {
  const [list, setList] = useState<Question[]>([]);
  const [err, setErr] = useState('');
  const [seeding, setSeeding] = useState(false);

  const load = () => {
    api.questions('v1').then(setList).catch((e) => setErr(String(e)));
  };
  useEffect(load, []);

  const seed = async () => {
    setSeeding(true);
    setErr('');
    try {
      await api.seedQuestions();
      load();
    } catch (e) {
      setErr(String(e));
    } finally {
      setSeeding(false);
    }
  };

  const del = async (qid: string) => {
    setErr('');
    try { await api.delQuestion(qid); load(); } catch (e) { setErr(String(e)); }
  };

  return (
    <div>
      <h1 className="page-title">问句集</h1>
      <div className="page-sub">版本 v1 · 冻结 · 意图分层 A–G · 品牌词 ≤20%</div>
      {err && <div className="error">{err}</div>}
      <div className="toolbar">
        <button className="btn btn-primary" disabled={seeding} onClick={seed}>
          {seeding ? '入库中…' : '入库/刷新 v1'}
        </button>
        <span className="badge badge-purple">v1</span>
        <span className="muted">共 {list.length} 题</span>
      </div>
      {list.length === 0 ? (
        <div className="empty">暂无问句，点击「入库/刷新 v1」</div>
      ) : (
        <table>
          <thead>
            <tr><th>ID</th><th>问句</th><th>意图层</th><th>含品牌</th><th>时效</th><th>状态</th><th>操作</th></tr>
          </thead>
          <tbody>
            {list.map((q) => (
              <tr key={q.question_id}>
                <td><code>{q.question_id}</code></td>
                <td>{q.text}</td>
                <td>{q.intent_layer}</td>
                <td>{q.contains_brand_word ? '是' : '否'}</td>
                <td>{q.is_time_sensitive ? '是' : '否'}</td>
                <td>{q.frozen ? <span className="badge badge-blue">冻结</span> : <span className="badge badge-gray">草稿</span>}</td>
                <td><button className="btn" onClick={() => del(q.question_id)}>删除</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}