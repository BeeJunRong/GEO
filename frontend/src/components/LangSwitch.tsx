import { lang, setLang } from '../i18n';

/** 换界面语言。按钮上写的是要换成的那种。 */
export default function LangSwitch({ className }: { className: string }) {
  const to = lang === 'zh' ? 'en' : 'zh';
  return <button type="button" className={className} translate="no" lang={to} aria-label={to === 'en' ? 'Switch to English' : '换成中文'} onClick={() => setLang(to)}>{to === 'en' ? 'English' : '中文'}</button>;
}
