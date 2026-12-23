import { useRef, useState } from 'react';

/** 一段只读的文字，加一个复制按钮。 */
export default function CopyField({ name, text, rows, note }: { name: string; text: string; rows: number; note: string }) {
  const box = useRef<HTMLTextAreaElement>(null);
  const [done, setDone] = useState('');
  const copy = async () => {
    box.current?.select();
    try { await navigator.clipboard.writeText(text); setDone('复制好了'); }
    catch { setDone(document.execCommand('copy') ? '复制好了' : '浏览器不让复制，文字已经选中，请按 Ctrl+C'); } // 没有 https 时只能用旧办法
  };
  return <>
    <div className="toolbar" style={{ margin: '12px 0 6px' }}><b>{name}</b><button type="button" className="btn" onClick={copy}>复制{name}</button>
      <span className="muted">{done || note}</span></div>
    <textarea ref={box} aria-label={name} readOnly rows={rows} value={text} />
  </>;
}
