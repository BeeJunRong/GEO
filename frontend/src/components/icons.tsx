import type { MenuKey, PageKey } from '../App';

const PATHS: Record<PageKey | MenuKey, string> = {
  home: 'M3 11l9-8 9 8M5 9.5V21h5v-6h4v6h5V9.5',
  watch: 'M4 4h16v13H4zM8 21h8M12 17v4M7.5 11l2.5-3 3 4 3.5-4',
  analyze: 'M4 20V4M4 20h16M8 16v-4M12 16V8M16 16v-6',
  improve: 'M4 20l4-1L19 8a2.1 2.1 0 0 0-3-3L5 16zM14 7l3 3',
  report: 'M5 3h10l4 4v14H5zM9 17v-4M12 17V9M15 17v-6',
  brand: 'M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2zM19 19v2H6',
  setup: 'M4 7h4M12 7h8M4 17h10M18 17h2M10 5a2 2 0 1 0 0 4 2 2 0 0 0 0-4zM16 15a2 2 0 1 0 0 4 2 2 0 0 0 0-4z',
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
  hubs: 'M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 16.5h7M16.5 13v7',
  publish: 'M21 3L3 10l7 3 3 7zM10 13l5-5',
  replies: 'M4 5h16v11H11l-5 4v-4H4zM8 9h8M8 12h5',
  deploy: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18',
  tasks: 'M4 6h2M4 12h2M4 18h2M9 6h11M9 12h11M9 18h11',
  missing: 'M6 3h9l4 4v14H6zM12 10v4M12 17h.01',
  leads: 'M4 5h16v11H9l-5 4zM8 9h8M8 12h5',
  recipes: 'M5 4h10l4 4v12H5zM15 4v4h4M8.5 12h7M8.5 16h5',
  pictures: 'M4 5h16v14H4zM8.5 10.5h.01M4 16l5-4 4 3 3-2 4 3',
  answers: 'M4 4h16v13H12l-5 4v-4H4zM8 8.5h8M8 12.5h5',
  visibility: 'M4 20V4M4 20h16M7 15l4-5 3 3 5-7',
  rivals: 'M7 20V10M12 20V4M17 20v-7M4 20h16',
  members: 'M9 4a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM2 21c0-4 3-6 7-6s7 2 7 6M17 5a3.5 3.5 0 0 1 0 6.5M22 21c0-3-1.5-5-4-5.7',
  system: 'M4 5h16v6H4zM4 13h16v6H4zM8 8h.01M8 16h.01',
  trash: 'M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14M10 11v6M14 11v6',
  period: 'M4 6h16v15H4zM4 10h16M8 3v4M16 3v4M8 17v-3M12 17v-5M16 17v-2',
  notify: 'M6 17V11a6 6 0 0 1 12 0v6l2 2H4zM10 21h4',
  history: 'M12 4a8 8 0 1 1-7.5 5.2M4 4v5h5M12 8v4.5l3 2',
  retest: 'M4 8h13l-3-3M20 16H7l3 3',
};

export default function Icon({ name }: { name: PageKey | MenuKey }) {
  return (
    <svg className="ico" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path d={PATHS[name]} />
    </svg>
  );
}
