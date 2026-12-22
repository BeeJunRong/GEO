import { PAGE_LABEL, type PageKey } from '../App';
import UserMenu from './UserMenu';
import type { AuthUser } from '../api';

export default function Topbar({ page, user, company, onCompany, onLogout }: {
  page: PageKey; user: AuthUser; company: any | null;
  onCompany: (c: any | null) => void; onLogout: () => void;
}) {
  return (
    <div className="topbar">
      <span className="crumb">GEO / {PAGE_LABEL[page]}</span>
      <UserMenu user={user} company={company} onCompany={onCompany} onLogout={onLogout} />
    </div>
  );
}
