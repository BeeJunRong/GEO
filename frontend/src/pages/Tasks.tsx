import { useEffect, useState } from 'react';
import { api, getUser, type Work, type WorkBoard, type WorkKind } from '../api';
import type { Focus, PageKey } from '../App';
import { Drawer, Seg, errText } from '../components/ui';
import { Detail } from './Answers';

/** 做这类事去哪一页。 */
const GO: Partial<Record<WorkKind, PageKey>> = { fact: 'missing', write: 'content', page: 'diagnose', publish: 'publish', collect: 'runs' };
const DAYS = 14;
const WEEK = '日一二三四五六';
const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
export const today = () => iso(new Date());
const plus = (n: number) => { const d = new Date(); d.setDate(d.getDate() + n); return iso(d); };
const short = (day: string) => `${+day.slice(5, 7)} 月 ${+day.slice(8, 10)} 日`;
const isOpen = (t: Work) => t.status === 'todo' || t.status === 'doing';

type Form = { title: string; kind: WorkKind; assignee: string; due: string; note: string };

/** 新建，或者点开看和改。不是安排任务的人只能改进度、说明和认领。 */
function TaskDrawer({ task, board, manager, me, start, onClose, onSaved, onNavigate }: {
  task: Work | null; board: WorkBoard; manager: boolean; me: string; start: Partial<Form>; onClose: () => void; onSaved: () => void;
  onNavigate: (p: PageKey, f?: Focus) => void;
}) {
  const [f, setF] = useState<Form>(task ? { title: task.title, kind: task.kind, assignee: task.assignee ?? '', due: task.due ?? '', note: task.note ?? '' }
    : { title: '', kind: 'other', assignee: '', due: '', note: '', ...start });
  const [err, setErr] = useState('');
  const [answer, setAnswer] = useState('');
  const set = (part: Partial<Form>) => setF({ ...f, ...part });
  const run = async (fn: () => Promise<unknown>) => { setErr(''); try { await fn(); onSaved(); } catch (e) { setErr(errText(e)); } };
  const all = { title: f.title, kind: f.kind, assignee: f.assignee || null, due: f.due || null, note: f.note };
  const save = (e: React.FormEvent) => {
    e.preventDefault();
    run(() => (!task ? api.addTask(all) : api.setTask(task.task_id, manager ? all : { note: f.note })));
  };
  const move = (status: Work['status']) => run(() => api.setTask(task!.task_id, { status }));
  const can = manager || !task?.assignee || task.assignee === me;
  const to = task && GO[task.kind];
  if (answer) return <Detail id={answer} onClose={() => setAnswer('')} />;
  return (
    <Drawer title={task ? task.title : '新任务'} onClose={onClose}>
      {err && <div className="error">{err}</div>}
      {task?.question_text && <p className="muted">对应的问题：{task.question_text}</p>}
      {!!task?.evidence?.length && <><h3>为什么要做</h3>{task.evidence.map((e) => <div key={e.key} className="note-box">
        {e.rounds.length > 0 && `第 ${e.rounds.join('、')} 轮，`}{e.why}
        {e.snapshot_ids[0] && <button className="btn" style={{ marginLeft: 8 }} onClick={() => setAnswer(e.snapshot_ids[0])}>看回答</button>}</div>)}</>}
      {task && can && <div className="toolbar">
        {task.status === 'todo' && <button className="btn btn-primary" onClick={() => move('doing')}>开始做</button>}
        {task.status === 'doing' && <button className="btn btn-primary" onClick={() => move('done')}>做完了</button>}
        {task.status === 'todo' && <button className="btn" onClick={() => move('done')}>做完了</button>}
        {isOpen(task) ? <button className="btn" onClick={() => move('dropped')}>不做了</button> : <button className="btn" onClick={() => move('todo')}>重新打开</button>}
        {!task.assignee && isOpen(task) && <button className="btn" onClick={() => run(() => api.setTask(task.task_id, { assignee: me }))}>我来做</button>}
        {to && isOpen(task) && <button className="btn" onClick={() => onNavigate(to, task.question_id ? { question_id: task.question_id } : undefined)}>去做</button>}
      </div>}
      <form className="form-col" onSubmit={save}>
        <fieldset disabled={!!task && !manager}>
          <label>要做什么<input required maxLength={200} value={f.title} onChange={(e) => set({ title: e.target.value })} /></label>
          <label>哪一类<select value={f.kind} onChange={(e) => set({ kind: e.target.value as WorkKind })}>
            {Object.entries(board.kinds).map(([k, name]) => <option key={k} value={k}>{name}</option>)}</select></label>
          <label>谁来做<select value={f.assignee} onChange={(e) => set({ assignee: e.target.value })}>
            <option value="">还没定</option>{board.people.map((p) => <option key={p.username}>{p.username}</option>)}</select></label>
          <label>几号前<input type="date" value={f.due} onChange={(e) => set({ due: e.target.value })} /></label>
        </fieldset>
        <label>说明<textarea rows={3} maxLength={1000} disabled={!can} value={f.note} onChange={(e) => set({ note: e.target.value })} /></label>
        {can && <div><button className="btn btn-primary">{task ? '保存' : '建好'}</button></div>}
      </form>
    </Drawer>
  );
}

/** 首页 › 任务：谁在几号前做什么，和哪天发什么排在一起。 */
export default function Tasks({ onNavigate }: { onNavigate: (page: PageKey, focus?: Focus) => void }) {
  const { username: me = '', role = '' } = getUser() ?? {};
  const manager = ['admin', 'operator', 'editor'].includes(role);
  const [board, setBoard] = useState<WorkBoard | null>(null);
  const [who, setWho] = useState<'all' | 'mine' | 'done'>('all');
  const [open, setOpen] = useState<{ task: Work | null; start: Partial<Form> } | null>(null);
  const [err, setErr] = useState('');
  const load = () => { api.tasks().then(setBoard).catch((e) => setErr(errText(e))); };
  useEffect(load, []);
  const head = <>
    <h1 className="page-title">谁在几号前做什么？</h1>
    <div className="page-sub">任务要人自己点「做完了」，系统不会替你判断。从「优化 › 选题」也能直接建。</div>
    {err && <div className="error">{err}</div>}
  </>;
  if (!board) return <div>{head}{!err && <div className="empty">正在读取…</div>}</div>;
  const now = today();
  const todo = board.tasks.filter(isOpen), done = board.tasks.filter((t) => !isOpen(t)), mine = todo.filter((t) => t.assignee === me);
  const shown = who === 'done' ? done : who === 'mine' ? mine : todo;
  const groups: [string, Work[]][] = who === 'done' ? [['最近做完的', shown]] : [
    ['过期了', shown.filter((t) => t.due && t.due < now)], ['今天', shown.filter((t) => t.due === now)],
    ['7 天内', shown.filter((t) => t.due && t.due > now && t.due <= plus(7))], ['以后', shown.filter((t) => t.due && t.due > plus(7))],
    ['没定日期', shown.filter((t) => !t.due)]];
  return (
    <div>
      {head}
      <section className="dash-card">
        <header><div><h2>这两周</h2><p className="muted">点日期可以在那天建任务。带「发」字的是定了日子发的稿</p></div></header>
        <ol className="cal">{Array.from({ length: DAYS }, (_, i) => plus(i)).map((day) => {
          const things = todo.filter((t) => t.due === day), posts = board.scheduled.filter((s) => s.day === day);
          return (
            <li key={day} className={day === now ? 'now' : ''}>
              <button className="cal-day" disabled={!manager} onClick={() => setOpen({ task: null, start: { due: day } })} aria-label={`在 ${short(day)} 建任务`}>
                <b>{+day.slice(8, 10)}</b> 周{WEEK[new Date(`${day}T00:00`).getDay()]}</button>
              {things.slice(0, 3).map((t) => <button key={t.task_id} className="cal-it" title={t.title} onClick={() => setOpen({ task: t, start: {} })}>{t.title}</button>)}
              {posts.slice(0, 2).map((s) => <button key={s.task_id} className="cal-it post" title={`${s.account ?? ''}：${s.title}`} onClick={() => onNavigate('publish')}>发 {s.title}</button>)}
              {things.length > 3 && <small className="muted">还有 {things.length - 3} 件</small>}
            </li>);
        })}</ol>
      </section>
      <div className="toolbar">
        <Seg label="看哪些" value={who} onChange={setWho} options={[['all', <>没做完 <small>{todo.length}</small></>], ['mine', <>我的 <small>{mine.length}</small></>], ['done', '做完的']]} />
        {manager && <button className="btn btn-primary" style={{ marginLeft: 'auto' }} onClick={() => setOpen({ task: null, start: {} })}>建一个任务</button>}
      </div>
      {!shown.length && <div className="empty">{who === 'done' ? '还没有做完的任务' : who === 'mine' ? '没有分给你的任务' : '现在没有任务。可以自己建，也可以到「优化 › 选题」挑一个问题建。'}</div>}
      {groups.filter(([, list]) => list.length).map(([name, list]) => (
        <section key={name}>
          <h2>{name} <small className="muted">{list.length}</small></h2>
          <ul className="work">{list.map((t) => (
            <li key={t.task_id}><button className="card" onClick={() => setOpen({ task: t, start: {} })}>
              <span className="badge badge-gray">{board.kinds[t.kind]}</span>
              <strong>{t.title}{t.question_text && t.question_text !== t.title && <small className="muted">{t.question_text}</small>}</strong>
              <span>{t.assignee ?? <span className="muted">还没分人</span>}</span>
              <span className={t.due && t.due < now && isOpen(t) ? 'late' : 'muted'}>{t.due ? short(t.due) : '没定日期'}</span>
              <span className={`badge ${t.status === 'doing' ? 'badge-blue' : t.status === 'done' ? 'badge-green' : 'badge-gray'}`}>{board.status[t.status]}</span>
            </button></li>))}</ul>
        </section>))}
      {open && <TaskDrawer key={open.task?.task_id ?? 'new'} {...open} board={board} manager={manager} me={me} onNavigate={onNavigate}
                           onClose={() => setOpen(null)} onSaved={() => { setOpen(null); load(); }} />}
    </div>
  );
}
