import LangSwitch from '../components/LangSwitch';
import { useState } from 'react';
import { api, type AuthUser } from '../api';
import art from '../assets/art/login.webp';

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
      <div className="login-side">
        <h1>让 AI 的回答里<br />有你的品牌</h1>
        <p>看各家 AI 有没有提到你、说得对不对，再一步步补上。</p>
        <img src={art} alt="" width="1200" height="1100" />
      </div>
      <form className="login-card" onSubmit={submit}>
        <div className="login-brand">
          <div className="brand-logo">G</div>
          <span className="brand-badge">GEO</span>
        </div>
        <div className="login-title">登录评测工作台</div>
        <input autoComplete="username" aria-label="用户名" autoFocus placeholder="用户名" value={username}
               onChange={(e) => setUsername(e.target.value)} />
        <input autoComplete="current-password" aria-label="密码" type="password" placeholder="密码" value={password}
               onChange={(e) => setPassword(e.target.value)} />
        {err && <div className="error">{err}</div>}
        <button className="btn btn-primary" type="submit" disabled={busy}>
          {busy ? '登录中…' : '登录'}
        </button>
        <div className="muted" style={{ fontSize: 12, textAlign: 'center' }}>
          忘记密码，请联系给你开账号的人
        </div>
        <a href="#home" style={{ textAlign: 'center' }}>← 返回官网</a>
        <LangSwitch className="link" />
      </form>
    </div>
  );
}
