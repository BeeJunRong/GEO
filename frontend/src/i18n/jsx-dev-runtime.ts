// 开发时用的，和 jsx-runtime.ts 一样。
import { Fragment, jsx, jsxs } from './jsx-runtime';

export { Fragment };
export const jsxDEV = (type: any, props: any, key: any, many: boolean) => (many ? jsxs : jsx)(type, props, key);
