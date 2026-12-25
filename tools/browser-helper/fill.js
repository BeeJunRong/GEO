/**
 * 把标题和正文填进当前页面的编辑器。在平台的网页里运行，所以要写成一个不依赖外面的函数。
 * 只填空的框，不改人已经写的东西；不点任何按钮，不读登录信息。
 * 返回 { title, body }：ok 填好了；none 没找到框；busy 框里已经有字；check 填了，但和原文不一样，要人看。
 */
export async function fillPage(title, paragraphs) {
  const wait = (ms) => new Promise((done) => setTimeout(done, ms));
  const plain = (s) => s.replace(/[\s\u200b\ufeff]/g, '');
  const textOf = (el) => plain(el.value ?? el.innerText ?? '');
  const area = (el) => { const r = el.getBoundingClientRect(); return r.width * r.height; };
  const usable = (el) => {
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 80 && r.height > 10 && s.visibility !== 'hidden' && s.display !== 'none' && !el.disabled && !el.readOnly;
  };
  const hint = (el) => [el.placeholder, el.getAttribute('aria-label'), el.getAttribute('data-placeholder'),
    ...[...el.querySelectorAll('[data-placeholder]')].map((x) => x.getAttribute('data-placeholder'))].join(' ');

  const boxes = [...document.querySelectorAll('textarea, input[type="text"], input:not([type]), [contenteditable="true"], [contenteditable=""]')].filter(usable);
  const titleBox = boxes.find((el) => /标题/.test(hint(el)));
  const bodyBox = boxes.filter((el) => el !== titleBox && el.tagName !== 'INPUT' && !/标题|评论|搜索/.test(hint(el)) && !(titleBox && el.contains(titleBox)))
    .sort((a, b) => area(b) - area(a))[0];

  const put = async (el, parts) => {
    if (!el) return 'none';
    if (textOf(el)) return 'busy';
    el.focus();
    if ('value' in el) {
      // 直接赋值，React 这类页面看不到，要用原生的写法再通知一声
      const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, parts.join('\n\n'));
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
    } else {
      const escape = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
      const html = parts.map((p) => `<p>${escape(p)}</p>`).join('');
      const range = document.createRange();
      range.selectNodeContents(el);
      const selection = getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      const data = new DataTransfer();
      data.setData('text/plain', parts.join('\n\n'));
      data.setData('text/html', html);
      // 编辑器自己会处理粘贴；没人处理的，就是普通的可编辑区域
      const nobody = el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
      if (nobody) document.execCommand('insertHTML', false, html);
    }
    await wait(400);
    return textOf(el) === plain(parts.join('')) ? 'ok' : 'check';
  };
  const first = await put(titleBox, [title]);
  return { title: first, body: await put(bodyBox, paragraphs) };
}
