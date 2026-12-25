import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import './styles.css';
import './blue.css';

// 发新版后，开着旧页面的人会取不到旧文件：刷新一次换成新版。一分钟内只刷一次，免得来回刷
window.addEventListener('vite:preloadError', (e) => {
  if (Date.now() - Number(sessionStorage.getItem('geo-reload') ?? 0) < 60_000) return;
  e.preventDefault();
  sessionStorage.setItem('geo-reload', String(Date.now()));
  location.reload();
});

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);