import { PAGE_LABEL, type PageKey } from '../App';

export default function Topbar({ page }: { page: PageKey }) {
  return (
    <div className="topbar">
      <span className="crumb">GEO / {PAGE_LABEL[page]}</span>
      <span className="avatar" title="用户" />
    </div>
  );
}