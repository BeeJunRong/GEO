import { useState } from 'react';
import { api, type AuthUser } from '../api';

export default function Login({ onAuthed }: { onAuthed: (u: AuthUser) => void }) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!username.trim() || !password) { setErr('请输入用户名与密码'); return; }
    setBusy(true); setErr('');
    try {
      onAuthed(await api.login(username.trim(), password));
    } catch (e2) {
      setErr(String(e2).replace(/^Error:\s*/, ''));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login-wrap">
      <form className="login-card" onSubmit={submit}>
        <div className="login-brand">
          <div className="brand-logo">G</div>
          <span className="brand-badge">GEO</span>
        </div>
        <div className="login-title">登录评测工作台</div>
        <input autoFocus placeholder="用户名" value={username}
               onChange={(e) => setUsername(e.target.value)} />
        <input type="password" placeholder="密码" value={password}
               onChange={(e) => setPassword(e.target.value)} />
        {err && <div className="error">{err}</div>}
        <button className="btn btn-primary" type="submit" disabled={busy}>
          {busy ? '登录中…' : '登录'}
        </button>
        <div className="muted" style={{ fontSize: 12, textAlign: 'center' }}>
          管理员账号由后端 .env 首次启动引导创建
        </div>
      </form>
    </div>
  );
}
