import { useEffect, useState } from 'react';
import { api } from '../api';

/** 图片库里的一张图。取图要带登录凭据，所以先取回来再显示。 */
export default function Pic({ id, note }: { id: string; note: string }) {
  const [src, setSrc] = useState('');
  const [bad, setBad] = useState(false);
  useEffect(() => {
    let url = '', left = false;
    api.pictureBlob(id).then((u) => { url = u; if (left) URL.revokeObjectURL(u); else setSrc(u); }).catch(() => setBad(true));
    return () => { left = true; if (url) URL.revokeObjectURL(url); };
  }, [id]);
  return bad ? <div className="pic muted">图片取不到，可能已经删了</div> : src ? <img className="pic" src={src} alt={note} /> : <div className="pic" />;
}
