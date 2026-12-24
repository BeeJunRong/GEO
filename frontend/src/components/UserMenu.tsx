import { useEffect, useRef, useState } from 'react';
import { api, type AuthUser } from '../api';
import { ROLE_LABEL } from '../App';

// 右上角：我是谁、能看几个产品、退出。账号、接口和回收站在「设置」里。
export default function UserMenu({ user, onLogout }: { user: AuthUser; onLogout: () => void }) {
  const [open, setOpen] = useState(false);
  const [me, setMe] = useState<any | null>(null);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => { api.me().then(setMe).catch(() => {}); }, []);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => { if (root.current && !root.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener('mousedown', onDown);
    return () => document.removeEventListener('mousedown', onDown);
  }, [open]);

  return (
    <div className="user-menu" ref={root}>
      <button className="user-chip" onClick={() => setOpen(!open)} title={user.username} aria-expanded={open}>
        <span className="uava">{user.username.slice(0, 1)}</span>
        <span className="uname">{user.username}</span>
        <span className="uchev">▾</span>
      </button>
      {open && (
        <div className="um-panel">
          <b>{user.username}</b>
          <span className="muted">{ROLE_LABEL[user.role] || user.role}，{me?.role === 'admin' ? '能看全部产品' : `能看 ${me?.products?.length ?? 0} 个产品`}</span>
          <button className="btn" onClick={onLogout}>退出登录</button>
        </div>
      )}
    </div>
  );
}
