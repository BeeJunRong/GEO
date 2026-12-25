import { fillPage } from './fill.js';

const $ = (id) => document.getElementById(id);
const make = (tag, props = {}, ...kids) => { const el = Object.assign(document.createElement(tag), props); el.append(...kids); return el; };
let conn = null;

function say(text, bad = false) {
  $('message').textContent = text;
  $('message').className = bad ? 'bad' : '';
  $('message').hidden = !text;
}

/** 点按钮做一件事：做的时候不能再点，出错了写出来。 */
function button(text, act, main = false) {
  const el = make('button', { type: 'button', textContent: text, className: main ? 'main' : '' });
  el.onclick = async () => {
    say(''); el.disabled = true;
    try { await act(); } catch (e) { say(e.message, true); } finally { el.disabled = false; }
  };
  return el;
}

async function ask(path, body) {
  let r;
  try {
    r = await fetch(`${conn.server}/api${path}`, {
      method: body ? 'POST' : 'GET', credentials: 'omit',
      headers: { Authorization: `Bearer ${conn.token}`, ...(body ? { 'Content-Type': 'application/json' } : {}) },
      body: body && JSON.stringify(body),
    });
  } catch { throw new Error('连不上系统。检查网址，以及浏览器能不能直接打开它（证书有问题时打不开）'); }
  const out = await r.json().catch(() => null);
  if (!r.ok) throw Object.assign(new Error(typeof out?.detail === 'string' ? out.detail : `系统返回 ${r.status}`), { status: r.status });
  if (!out) throw new Error('这个网址不是 GEO 系统');
  return out;
}

/** 只准 https；自己电脑上的例外。钥匙不能明文传。 */
function serverOf(text) {
  const u = new URL(text);
  if (u.protocol !== 'https:' && !(u.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(u.hostname))) throw new Error('网址要以 https:// 开头');
  return { origin: u.origin, pattern: `${u.protocol}//${u.hostname}/*` };
}

async function showTasks() {
  $('connect').hidden = true; $('refresh').hidden = false; $('leave').hidden = false;
  let got;
  try { got = await ask('/helper/tasks'); } catch (e) {
    if (e.status === 401) { await leave(); }
    throw e;
  }
  $('view').replaceChildren(make('p', { className: 'muted', textContent: `${got.user}，有 ${got.tasks.length} 篇要你发` }),
    ...got.tasks.map((t) => {
      const el = button('', () => showTask(t.task_id));
      el.className = 'card pick'; el.disabled = !!t.wait;
      el.append(make('h2', { textContent: t.title }), make('div', { className: 'muted', textContent: `${t.brand}，发到${t.platform_label}「${t.account || '账号没有了'}」` }),
        ...(t.wait ? [make('div', { className: 'muted', textContent: t.wait })] : []));
      return el;
    }));
}

const copy = (name, text) => button(`复制${name}`, async () => { await navigator.clipboard.writeText(text); say(`${name}复制好了`); });
const onSite = (url, hosts) => { try { const h = new URL(url).hostname; return hosts.some((x) => h === x || h.endsWith(`.${x}`)); } catch { return false; } };
const currentTab = async () => (await chrome.tabs.query({ active: true, currentWindow: true }))[0];
const RESULT = { ok: '填好了', none: '没找到能填的框，请用复制', busy: '框里已经有字，没有动它', check: '填了，但和原文不完全一样，请对一遍，不对就清空后用复制' };

async function showTask(id) {
  const p = await ask(`/helper/tasks/${encodeURIComponent(id)}`);
  const allow = () => chrome.permissions.request({ origins: p.hosts.map((h) => `https://*.${h}/*`) });
  const fill = async () => {
    if (!await allow()) throw new Error(`没有允许访问${p.platform_label}，填不了。可以用复制`);
    const tab = await currentTab();
    if (!onSite(tab?.url, p.hosts)) throw new Error(`当前页面不是${p.platform_label}。先打开写文章的页面`);
    const [{ result }] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: fillPage, args: [p.title, p.paragraphs] });
    if (!result) throw new Error('页面不让填，请用复制');
    say(`标题：${RESULT[result.title]}。正文：${RESULT[result.body]}。检查无误后，由你点平台的发布`, result.title !== 'ok' || result.body !== 'ok');
  };
  const url = make('input', { type: 'url', placeholder: 'https://…', ariaLabel: '发出去以后的网址' });
  const here = async () => {
    if (!await allow()) throw new Error('没有允许读取当前页面的网址，请手工粘贴');
    const tab = await currentTab();
    if (!onSite(tab?.url, p.hosts)) throw new Error(`当前页面不是${p.platform_label}的文章`);
    url.value = tab.url;
  };
  const done = async () => {
    if (!url.value.trim()) throw new Error('先填发出去以后的网址');
    await ask(`/helper/tasks/${encodeURIComponent(id)}/published`, { url: url.value.trim() });
    await showTasks(); say('登记好了');
  };
  $('view').replaceChildren(button('返回', showTasks), make('div', { className: 'card' },
    make('h2', { textContent: p.title }), make('div', { className: 'muted', textContent: `发到${p.platform_label}，正文 ${p.body_len} 字` }),
    ...p.warnings.map((w) => make('p', { className: 'muted', textContent: w })),
    make('div', { className: 'row' }, button('打开写文章的页面', () => chrome.tabs.create({ url: p.editor_url })), button('填进当前页面', fill, true)),
    make('div', { className: 'row' }, copy('标题', p.title), copy('正文', p.body)),
    make('details', {}, make('summary', { textContent: '看正文' }), make('pre', { textContent: p.body })),
    make('ol', {}, ...p.todo.map((x) => make('li', { textContent: x })))),
  make('div', { className: 'card' }, make('label', { textContent: '发出去以后，读者能打开的网址' }, url),
    make('div', { className: 'row' }, button('用当前页面的网址', here), button('已发出，填网址', done, true))));
}

async function leave() {
  await chrome.storage.local.remove('conn');
  conn = null;
  $('view').replaceChildren(); $('refresh').hidden = $('leave').hidden = true; $('connect').hidden = false;
}

$('connect').onsubmit = async (e) => {
  e.preventDefault(); say('');
  try {
    const { origin, pattern } = serverOf($('server').value.trim());
    if (!await chrome.permissions.request({ origins: [pattern] })) throw new Error('没有允许访问系统，连不上');
    conn = { server: origin, token: $('token').value.trim() };
    await showTasks();
    await chrome.storage.local.set({ conn });
    $('token').value = '';
  } catch (x) { await leave(); say(x.message, true); }
};
$('refresh').onclick = () => { say(''); showTasks().catch((e) => say(e.message, true)); };
$('leave').onclick = () => leave().then(() => say('断开了。钥匙还有效，不再用的话到系统里停用'));

conn = (await chrome.storage.local.get('conn')).conn || null;
if (conn) showTasks().catch((e) => say(e.message, true)); else $('connect').hidden = false;
