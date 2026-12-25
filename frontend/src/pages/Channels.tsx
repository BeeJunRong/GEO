import { useEffect, useRef, useState } from 'react';
import media from '../assets/channels/media.webp';
import cms from '../assets/channels/cms.webp';
import news from '../assets/channels/news.webp';
import './channels.css';

const groups = [
  {
    id: 'media', title: '自媒体与内容平台',
    intro: '选择平台，查看稿件如何提交、由谁完成发布。',
    image: media, width: 1929, size: 80, x: [217,514,811,1108,1405,1702], y: [340,608],
    names: ['百家号','知乎','搜狐号','网易号','企鹅号','抖音','哔哩哔哩专栏','简书','小红书','头条号','CSDN','公众号'],
  },
  {
    id: 'cms', title: '企业官网、CMS 与博客',
    intro: 'WordPress 和自己开发的网站，授权后可由系统发布。其他建站系统尚未适配，需在站点后台手动发布。',
    image: cms, width: 1913, size: 80, x: [247,544,841,1138,1435,1732], y: [381,651],
    names: ['WordPress','PHPCMS','DedeCMS','帝国CMS','PbootCMS','迅睿CMS','Shopify','Ghost','Wix','Webflow','Blogger','API 接口'],
  },
  {
    id: 'news', title: '新闻与权威媒体',
    intro: '以下为选媒参考。投稿需遵守各媒体规则，由媒体独立审核。展示标识不代表合作或保证刊发。',
    image: news, width: 2016, size: 140, x: [361,658,955,1252,1549,1846], y: [360,629],
    names: ['人民网','中华网','环球网','凤凰网','北青网','光明网','中国新闻网','东方网','新华网','央视网','千龙网','国际在线'],
  },
];

function method(id: string, name: string) {
  if (id === 'news') return ['选媒参考', '请通过该媒体公布的官方渠道了解投稿范围、材料要求与审核流程。本系统不代投。'];
  if (name === 'WordPress') return ['授权后发布', '填写网站地址并配置应用程序密码后，审核通过的稿件可直接发布到网站，发布后的网址自动登记。封面图和分类需在网站后台设置。'];
  if (name === 'API 接口') return ['授权后发布', '网站按我们的接口说明做一个接收地址，稿件带签名送达，网络出错时自动重试。网站返回文章网址后自动登记。'];
  if (id === 'cms') return ['待适配', '请先确认网站编辑权限、正文格式与图片要求。当前需要在站点后台手动发布。'];
  if (name === '百家号') return ['授权后提交', '配置账号授权后，有封面图的稿件可提交平台审核，缺少封面图时保存为草稿。提交成功不代表已发布。'];
  if (name === '公众号') return ['授权后写草稿', '配置账号授权并补齐封面后可写入草稿箱。请在微信公众平台复核并发布，再登记文章链接。'];
  if (['知乎','搜狐号','网易号','抖音','小红书','头条号'].includes(name))
    return ['人工发布', '工作台可准备标题和正文。请复制稿件到平台，按要求检查内容并发布，再回填原文网址。'];
  return ['待适配', '当前没有该平台的专用发布接口。请在平台后台自行编辑并提交。'];
}

const COPIES = 3; // 一排铺三遍，滚起来接得上。改了它，channels.css 的 lp-drift 也要改

/** 三类发布渠道合在一块：上面切换，图标两排对着缓缓流动，鼠标停上去就停。 */
export default function Channels() {
  const [index, setIndex] = useState(0), [selected, setSelected] = useState(0);
  const box = useRef<HTMLElement>(null), [near, setNear] = useState(false);
  const show = (i: number) => { setIndex(i); setSelected(0); };
  useEffect(() => { // 快滚到时才取图标。用不了 loading="lazy"：图被裁在小框里，浏览器以为看不见，一直不取
    const seen = new IntersectionObserver(([e]) => { if (e.isIntersecting) { setNear(true); seen.disconnect(); } }, { rootMargin: '900px' });
    seen.observe(box.current!);
    return () => seen.disconnect();
  }, []);
  useEffect(() => { // 导航和页脚的 #media、#cms、#news 直接切到那一类
    const jump = (hash: string) => { const i = groups.findIndex((g) => '#' + g.id === hash); if (i >= 0) show(i); };
    const click = (e: MouseEvent) => jump((e.target as Element).closest?.('a')?.getAttribute('href') ?? '');
    const back = () => jump(location.hash);
    back();
    document.addEventListener('click', click); addEventListener('hashchange', back);
    return () => { document.removeEventListener('click', click); removeEventListener('hashchange', back); };
  }, []);
  const group = groups[index], name = group.names[selected], [label, detail] = method(group.id, name);
  const tile = (i: number, copy: number) => {
    const x = group.x[i%6], y = group.y[Math.floor(i/6)];
    // The supplied artwork is a six-column sprite. Keep each brand mark at its original aspect ratio.
    return <button key={group.names[i]} aria-pressed={i===selected} tabIndex={copy ? -1 : undefined} onClick={()=>setSelected(i)}>
      <span className="lp-mark" aria-hidden="true">
        {near && <img alt="" src={group.image} style={{width:group.width/group.size*100+'%',left:(.5-x/group.size)*100+'%',top:(.5-y/group.size)*100+'%'}}/>}
      </span>
      <strong>{group.names[i]}</strong>
      {group.id==='media' && <span className="lp-method">{method(group.id,group.names[i])[0]}</span>}
    </button>;
  };
  return <section className={'lp-distribution channels-' + group.id} id="media" ref={box}><i id="cms"/><i id="news"/>
    <div className="lp-channels lp-wrap">
      <small>发布渠道</small><h2>写好的内容，发到客户会看到的地方</h2>
      <div className="lp-pills lp-kinds" role="group" aria-label="选择渠道类型">
        {groups.map((g,i)=><button key={g.id} aria-pressed={i===index} onClick={()=>show(i)}>{g.title}</button>)}
      </div>
      <p>{group.intro}</p>
    </div>
    <div className="lp-stream" role="group" aria-label={group.title} key={group.id}>
      {[0,6].map(from=><div className="lp-lane" key={from}>
        {Array.from({length:COPIES},(_,copy)=><div key={copy} aria-hidden={copy>0 || undefined}>
          {Array.from({length:6},(_,i)=>tile(from+i,copy))}
        </div>)}
      </div>)}
    </div>
    <div className="lp-channel-info lp-wrap" aria-live="polite"><b>{name} · {label}</b><span>{detail}</span></div>
  </section>;
}
