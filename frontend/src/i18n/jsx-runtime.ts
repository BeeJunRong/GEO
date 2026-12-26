// 页面里每个标签都经过这里（vite.config.ts 里的 jsxImportSource）。中文时就是 React 自己的，英文时先把字换掉。
import * as react from 'react/jsx-runtime';
import { lang, tr, trChildren } from './index';

const SHOWN = ['title', 'placeholder', 'aria-label', 'alt', 'label'];
type Make = (type: any, props: any, key?: any) => any;

function localize(type: unknown, props: Record<string, unknown>): Record<string, unknown> {
  if (props.translate === 'no') return props;  // 文章、回答这些原文，一个字不动
  const out = { ...props };
  if (type === 'option' && out.value === undefined && typeof out.children === 'string') out.value = out.children;  // 选中的值还是原来的中文
  if (typeof type === 'string') for (const k of SHOWN) if (typeof out[k] === 'string') out[k] = tr(out[k] as string, true);
  if (typeof out.children === 'string') out.children = tr(out.children);
  else if (Array.isArray(out.children)) out.children = trChildren(out.children);
  return out;
}

const wrap = (make: Make): Make => (type, props, key) => make(type, localize(type, props), key);
export const jsx: Make = lang === 'zh' ? react.jsx : wrap(react.jsx);
export const jsxs: Make = lang === 'zh' ? react.jsxs : wrap(react.jsxs);
export const Fragment = react.Fragment;
