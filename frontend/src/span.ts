// 把选中的文字换算成在回答里的位置。位置按「字」数，和后端一致：JS 的 length 会把一个表情算成 2，不能直接用。
export interface Span { span: string; start: number; end: number }

const count = (s: string) => Array.from(s).length;

/** before 是选中部分前面的全部原文，selected 是选中的原文。首尾的空格和换行不要。 */
export function toSpan(before: string, selected: string): Span | null {
  const span = selected.trim();
  if (!span) return null;
  const start = count(before) + count(selected.slice(0, selected.indexOf(span)));
  return { span, start, end: start + count(span) };
}

/** 当前在 box 里选中的文字；没选或选在别处时返回 null。box 里只能有回答原文，多一个字位置就错了。 */
export function selectedSpan(box: HTMLElement): Span | null {
  const sel = window.getSelection();
  if (!sel || !sel.rangeCount || sel.isCollapsed || !sel.getRangeAt(0).intersectsNode(box)) return null;
  const range = sel.getRangeAt(0).cloneRange();
  const all = document.createRange();
  all.selectNodeContents(box);
  // 拖到框外面时只取框里的部分
  if (range.compareBoundaryPoints(Range.START_TO_START, all) < 0) range.setStart(all.startContainer, all.startOffset);
  if (range.compareBoundaryPoints(Range.END_TO_END, all) > 0) range.setEnd(all.endContainer, all.endOffset);
  const before = document.createRange();
  before.selectNodeContents(box);
  before.setEnd(range.startContainer, range.startOffset);
  // Range 的文字就是原文；Selection 的 toString 会按显示效果改动换行
  return toSpan(before.toString(), range.toString());
}
