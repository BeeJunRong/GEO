import { useEffect, useState } from 'react';
import { api } from '../api';
import { errText } from './ui';

/** 在页面里打开一份报告。 */
export default function ReportView({ runId, title, onClose }: { runId: string; title: string; onClose: () => void }) {
  const [url, setUrl] = useState('');
  const [err, setErr] = useState('');
  useEffect(() => {
    let live = true, made = '';
    api.reportViewBlob(runId).then((u) => { made = u; if (live) setUrl(u); else URL.revokeObjectURL(u); }).catch((e) => { if (live) setErr(errText(e)); });
    return () => { live = false; if (made) URL.revokeObjectURL(made); };
  }, [runId]);
  return (
    <div className="modal-mask" onClick={onClose}>
      <div className="modal report-view" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">{title}<button className="btn" onClick={onClose}>关闭</button></div>
        {err && <div className="error">{err}</div>}
        {/* 没给 allow-scripts，报告里万一混进脚本也不会执行 */}
        {url && <iframe title="报告" sandbox="allow-same-origin" src={url} />}
      </div>
    </div>
  );
}
