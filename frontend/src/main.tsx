import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import { lang, load, tr } from './i18n';
import './styles.css';
import './blue.css';

// 发新版后，开着旧页面的人会取不到旧文件：刷新一次换成新版。一分钟内只刷一次，免得来回刷
window.addEventListener('vite:preloadError', (e) => {
  if (Date.now() - Number(sessionStorage.getItem('geo-reload') ?? 0) < 60_000) return;
  e.preventDefault();
  sessionStorage.setItem('geo-reload', String(Date.now()));
  location.reload();
});

/** 英文的对照表只在用英文时才下载，下好了再画页面。 */
async function start() {
  if (lang === 'en') {
    try { load((await import('./i18n/en.json')).default); } catch { /* 没下载到就先显示中文 */ }
    document.documentElement.lang = 'en';
    document.title = tr(document.title);
    const ask = window.confirm.bind(window);
    window.confirm = (text) => ask(tr(String(text ?? '')));
  }
  ReactDOM.createRoot(document.getElementById('root')!).render(
    <React.StrictMode>
      <App />
    </React.StrictMode>,
  );
}
start();
