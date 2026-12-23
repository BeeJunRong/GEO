import { useState } from 'react';
import { PLATFORMS } from './api';

const KEY = 'geo_platform';

// 各页共用上次选的 AI 平台，换页不用重选；从别的页面带着平台跳过来时，先用带来的（first）。没选过时用 DeepSeek：首轮以官方 API 为主
export function usePlatform(first?: string) {
  const saved = first || localStorage.getItem(KEY);
  const [platform, set] = useState(PLATFORMS.some(([id]) => id === saved) ? saved! : 'deepseek_api');
  return [platform, (id: string) => { localStorage.setItem(KEY, id); set(id); }] as const;
}
