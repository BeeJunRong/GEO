import { ROLE_LABEL, PAGE_LABEL, type PageKey } from '../App';
import type { AuthUser } from '../api';

export default function Topbar({ page, user, onLogout }: {
  page: PageKey; user: AuthUser; onLogout: () => void;
}) {
  return (
    <div className="topbar">
      <span className="crumb">GEO / {PAGE_LABEL[page]}</span>
      <span className="user-chip" title={user.username}>
        <span className="uname">{user.username}</span>
        <span className="urole">{ROLE_LABEL[user.role] || user.role}</span>
      </span>
      <button className="btn" onClick={onLogout}>退出</button>
    </div>
  );
}
