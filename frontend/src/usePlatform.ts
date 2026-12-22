import { useState } from 'react';
import { PLATFORMS } from './api';

const KEY = 'geo_platform';

// 各页共用上次选的 AI 平台，换页不用重选
export function usePlatform() {
  const saved = localStorage.getItem(KEY);
  const [platform, set] = useState(PLATFORMS.some(([id]) => id === saved) ? saved! : 'doubao');
  return [platform, (id: string) => { localStorage.setItem(KEY, id); set(id); }] as const;
}
