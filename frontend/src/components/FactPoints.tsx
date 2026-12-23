import { useState } from 'react';
import { api, pointText, type FactPoint } from '../api';

// 自动核对认得的写法；写别的也能存，只是不拿来比数字
const ATTRIBUTES = ['价格', '原价', '活动价', '运费', '容量', '重量', '成分', '全成分', '产品', '渠道', '成立年份', '上市年份', '发布年份',
  '门店数', '网点数', '发货时间', '到货时间', '交期', '退货期', '保质期', '质保期', '续航时长', '电池容量', '屏幕尺寸', '功率', '描述'];

type Row = Omit<FactPoint, 'scope'> & { limits: string };
const toRow = ({ scope, ...p }: FactPoint): Row => ({ ...p, limits: (scope || []).join('、') });
const NEW: Row = { subject: '', attribute: '', value: '', unit: '', polarity: '+', valid_from: null, valid_to: null, limits: '', rest: '' };

/** 一条事实拆出来的要点：谁、哪方面、是什么、什么时候有效。系统拿它核对 AI 的说法。 */
export default function FactPoints({ fact, canEdit, onClose, onSaved }: {
  fact: { fact_id: string; fact: string; entity: string; triples?: FactPoint[]; triples_edited?: { by: string; at: string } | null; triples_stale?: boolean };
  canEdit: boolean; onClose: () => void; onSaved: (labels: number) => void;
}) {
  const [rows, setRows] = useState<Row[]>((fact.triples || []).map(toRow));
  const [err, setErr] = useState('');
  const set = (i: number, change: Partial<Row>) => setRows((rs) => rs.map((r, j) => (j === i ? { ...r, ...change } : r)));
  const drop = (i: number) => setRows((rs) => rs.filter((_, j) => j !== i));
  const save = async (points: FactPoint[] | null) => {
    setErr('');
    try { onSaved((await api.saveFactPoints(fact.fact_id, points)).labels_to_review); } catch (e) { setErr((e as Error).message); }
  };
  const again = () => {
    if (window.confirm('按现在的原文重新拆一遍？人工改过的要点和有效期都会去掉。')) save(null);
  };
  const unread = (r: Row) => !r.subject && r.attribute === '描述';

  return (
    <div className="modal-mask" onClick={onClose}>
      <div className="modal modal-wide" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">核对要点</div>
        <div className="quote">{fact.fact}</div>
        <p className="muted">系统从原文里拆出这些要点，拿来核对 AI 说得对不对。{canEdit && '拆错的可以改，漏掉的可以补。价格这类会变的内容，请填上有效期：过期之后不再拿它来证明 AI 说对了；录了新内容以后，AI 还照旧的说，就算说错。'}</p>
        {fact.triples_stale && <div className="error">原文改过了，下面还是按旧原文改的要点。请重新看一遍再保存；没保存之前，这条事实不拿来核对。</div>}
        {err && <div className="error">{err}</div>}
        <datalist id="point-attributes">{ATTRIBUTES.map((a) => <option key={a} value={a} />)}</datalist>
        <div className="table-scroll"><table className="points">
          <thead><tr><th>说的是谁</th><th>哪方面</th><th /><th>是什么</th><th>单位</th><th title="只在什么情况下成立，例如 50ml、京东、两支装">只适用于</th><th>从哪天起</th><th>到哪天为止</th>{canEdit && <th />}</tr></thead>
          <tbody>{rows.map((r, i) => !unread(r) && (
            <tr key={i}>
              <td><input disabled={!canEdit} value={r.subject} placeholder={fact.entity} onChange={(e) => set(i, { subject: e.target.value })} /></td>
              <td><input disabled={!canEdit} list="point-attributes" value={r.attribute} onChange={(e) => set(i, { attribute: e.target.value })} /></td>
              <td><select disabled={!canEdit} className="point-is" value={r.polarity} onChange={(e) => set(i, { polarity: e.target.value as '+' | '-' })}>
                <option value="+">是、有</option><option value="-">不是、没有</option></select></td>
              <td><input disabled={!canEdit} value={r.value} onChange={(e) => set(i, { value: e.target.value })} /></td>
              <td><input disabled={!canEdit} className="point-short" value={r.unit} onChange={(e) => set(i, { unit: e.target.value })} /></td>
              <td><input disabled={!canEdit} value={r.limits} onChange={(e) => set(i, { limits: e.target.value })} />
                {r.rest && <div className="muted">没读懂的条件：{r.rest}
                  {canEdit && <button className="src-toggle" onClick={() => set(i, { rest: '' })}>不要了</button>}</div>}</td>
              <td><input disabled={!canEdit} type="date" value={r.valid_from || ''} onChange={(e) => set(i, { valid_from: e.target.value || null })} /></td>
              <td><input disabled={!canEdit} type="date" value={r.valid_to || ''} onChange={(e) => set(i, { valid_to: e.target.value || null })} /></td>
              {canEdit && <td><button className="btn" onClick={() => drop(i)}>删掉</button></td>}
            </tr>
          ))}</tbody>
        </table></div>
        {!rows.some((r) => !unread(r)) && <div className="empty">还没有拆出要点</div>}
        {rows.some(unread) && (
          <div className="note-box">这些话没读懂，只当提示，不拿来判对错。需要的话，在上面补成要点：
            {rows.map((r, i) => unread(r) && <div key={i}>「{r.value}」{canEdit && <button className="src-toggle" onClick={() => drop(i)}>不要了</button>}</div>)}
          </div>
        )}
        <div className="gold-actions">
          {canEdit && <div className="row-acts">
            <button className="btn" onClick={() => setRows([...rows, { ...NEW, subject: rows.find((r) => r.subject)?.subject || fact.entity }])}>加一条</button>
            {(fact.triples_edited || fact.triples_stale) && <button className="btn" onClick={again}>按原文重新拆</button>}
          </div>}
          <span>
            <button className="btn" onClick={onClose}>{canEdit ? '取消' : '关闭'}</button>{' '}
            {canEdit && <button className="btn btn-primary" onClick={() => save(rows.map(({ limits, ...r }) => ({
              ...r, scope: limits.split(/[、,，]/).map((s) => s.trim()).filter(Boolean) })))}>保存</button>}
          </span>
        </div>
      </div>
    </div>
  );
}

/** 已经过期的和 30 天内到期的要点。过期的留着有用：能看出 AI 说的是旧情况。 */
export function DuePoints({ facts, onOpen }: {
  facts: { fact_id: string; due: (FactPoint & { expired: boolean })[] }[]; onOpen: (factId: string) => void;
}) {
  const due = facts.flatMap((f) => f.due.map((p) => ({ ...p, fact_id: f.fact_id })))
    .sort((a, b) => (a.valid_to! < b.valid_to! ? -1 : 1));
  if (!due.length) return null;
  const expired = due.filter((p) => p.expired).length;
  return (
    <details className="note-box due-points">
      <summary>{[expired && `${expired} 项已过期`, due.length > expired && `${due.length - expired} 项 30 天内到期`].filter(Boolean).join('，')}</summary>
      <div className="muted">有了新内容就另录一条事实；还没变的，把日期往后改。过期的不用删，留着能看出 AI 说的是旧情况。</div>
      <div className="fact-list">{due.map((p, i) => (
        <div key={i}>
          <span className={`badge ${p.expired ? 'badge-red' : 'badge-amber'}`}>{p.expired ? '已过期' : '快到期'}</span>{' '}
          {pointText(p)}，到 {p.valid_to} <button className="src-toggle" onClick={() => onOpen(p.fact_id)}>查看</button>
        </div>
      ))}</div>
    </details>
  );
}
