// 等人处理的数量：左侧菜单的角标和仪表盘共用，只取一次。
import { useEffect, useState } from 'react';
import { api, getUser } from '../api';
import { today } from './Tasks';
import { PAGE_ROLES, type PageKey } from '../App';

export interface Pending {
  writing: number | null; toReview: number | null; toPublish: number | null;
  comments: number | null; conflicts: number | null; tasks: number | null; periods: number | null; leads: number | null;
}

const NONE: Pending = { writing: null, toReview: null, toPublish: null, comments: null, conflicts: null, tasks: null, periods: null, leads: null };

/** 没权限或取不到的项保持 null，界面上就不显示。换页面时重新取一次，免得数字过时。 */
export function usePending(role: string, product: string, page: PageKey): Pending {
  const [pending, setPending] = useState<Pending>(NONE);
  useEffect(() => { setPending(NONE); }, [role, product]);
  useEffect(() => {
    if (!role || !product) return;
    let live = true;
    const can = (p: PageKey) => PAGE_ROLES[p].includes(role);
    const put = (job: Promise<Partial<Pending>>) =>
      job.then((part) => { if (live) setPending((old) => ({ ...old, ...part })); }).catch(() => {});
    if (can('tasks')) put(api.tasks().then((b) => ({ // 分给我、今天该做完的
      tasks: b.tasks.filter((t) => t.assignee === getUser()?.username && ['todo', 'doing'].includes(t.status) && !!t.due && t.due <= today()).length,
    })));
    if (can('leads')) put(api.leads().then((b) => ({ leads: b.leads.filter((x) => x.status === 'new').length })));
    if (can('content')) put(api.drafts().then((list) => ({
      writing: list.filter((d) => d.status !== 'approved').length,
      toReview: list.filter((d) => d.status === 'approved' && !d.publishable).length,
    })));
    if (can('publish')) put(api.publishBoard().then((b) => ({
      toPublish: b.tasks.filter((t) => ['waiting', 'draft_box', 'unknown', 'failed'].includes(t.status)).length,
    })));
    if (can('replies') && role !== 'fact_reviewer') put(api.replyBoard('now').then((b) => ({ comments: b.counts.now })));
    if (role === 'admin') put(api.periods().then((l) => ({ periods: l.filter((r) => r.review?.status === 'draft').length })));
    if (can('verify')) put(api.reviewQueue('pending').then((q) => ({ conflicts: q.counts.pending })));
    return () => { live = false; };
  }, [role, product, page]);
  return pending;
}

/** 菜单上每个页面旁边的数字。 */
export const badges = (p: Pending): Partial<Record<PageKey, number>> => ({
  content: p.toReview ?? 0, publish: p.toPublish ?? 0, replies: p.comments ?? 0, verify: p.conflicts ?? 0, tasks: p.tasks ?? 0, leads: p.leads ?? 0, period: p.periods ?? 0,
});
