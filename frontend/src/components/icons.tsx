import type { PageKey } from '../App';

const PATHS: Record<PageKey, string> = {
  dashboard: 'M3 3h8v10H3zM13 3h8v6h-8zM13 11h8v10h-8zM3 15h8v6H3z',
  questions: 'M4 5h16v12H9l-5 4zM9 10h6',
  facts: 'M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2zM19 19v2H6',
  runs: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM10 8.5l5.5 3.5-5.5 3.5z',
  reports: 'M5 3h10l4 4v14H5zM9 17v-4M12 17V9M15 17v-6',
  verify: 'M12 3L2.5 20h19zM12 10v4M12 17h.01',
  inspection: 'M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z',
  goldset: 'M4 4h16v16H4zM8 12l3 3 5-6',
  goldruns: 'M5 21V4h13l-2 4 2 4H5',
  diagnose: 'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM16 16l5 5M11 8v6M8 11h6',
  where: 'M12 21s7-6 7-11a7 7 0 1 0-14 0c0 5 7 11 7 11zM12 8a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5z',
  content: 'M4 20l4-1L19 8a2.1 2.1 0 0 0-3-3L5 16zM14 7l3 3',
  publish: 'M21 3L3 10l7 3 3 7zM10 13l5-5',
  replies: 'M4 5h16v11H11l-5 4v-4H4zM8 9h8M8 12h5',
  deploy: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18',
  retest: 'M4 8h13l-3-3M20 16H7l3 3',
};

export default function Icon({ name }: { name: PageKey }) {
  return (
    <svg className="ico" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path d={PATHS[name]} />
    </svg>
  );
}
