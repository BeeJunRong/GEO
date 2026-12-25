import { useState } from 'react';
import media from '../assets/channels/media.png';
import cms from '../assets/channels/cms.png';
import news from '../assets/channels/news.png';
import './channels.css';

const groups = [
  {
    id: 'media', title: '自媒体与内容平台', en: 'Media platforms',
    intro: '选择平台，查看稿件如何提交、由谁完成发布。',
    image: media, width: 1929, size: 80, x: [217,514,811,1108,1405,1702], y: [340,608],
    names: ['百家号','知乎','搜狐号','网易号','企鹅号','抖音','哔哩哔哩专栏','简书','小红书','头条号','CSDN','公众号'],
  },
  {
    id: 'cms', title: '企业官网、CMS 与博客', en: 'CMS & blogs',
    intro: '建站系统适配清单。以下渠道尚未开放自动发布，接入前需核对站点版本和授权。',
    image: cms, width: 1913, size: 80, x: [247,544,841,1138,1435,1732], y: [381,651],
    names: ['WordPress','PHPCMS','DedeCMS','帝国CMS','PbootCMS','迅睿CMS','Shopify','Ghost','Wix','Webflow','Blogger','API 接口'],
  },
  {
    id: 'news', title: '新闻与权威媒体', en: 'News & publications',
    intro: '以下为选媒参考。投稿需遵守各媒体规则，由媒体独立审核。展示标识不代表合作或保证刊发。',
    image: news, width: 2016, size: 140, x: [361,658,955,1252,1549,1846], y: [360,629],
    names: ['人民网','中华网','环球网','凤凰网','北青网','光明网','中国新闻网','东方网','新华网','央视网','千龙网','国际在线'],
  },
];

function method(id: string, name: string) {
  if (id === 'news') return ['选媒参考', '请通过该媒体公布的官方渠道了解投稿范围、材料要求与审核流程。本系统不代投。'];
  if (id === 'cms') return ['待适配', name === 'API 接口'
    ? '需确认目标站点的接口文档、鉴权方式和草稿权限。目前没有通用直发入口。'
    : '请先确认网站编辑权限、正文格式与图片要求。当前需要在站点后台手动发布。'];
  if (name === '百家号') return ['授权后提交', '配置账号授权后，有封面图的稿件可提交平台审核，缺少封面图时保存为草稿。提交成功不代表已发布。'];
  if (name === '公众号') return ['授权后写草稿', '配置账号授权并补齐封面后可写入草稿箱。请在微信公众平台复核并发布，再登记文章链接。'];
  if (['知乎','搜狐号','网易号','抖音','小红书','头条号'].includes(name))
    return ['人工发布', '工作台可准备标题和正文。请复制稿件到平台，按要求检查内容并发布，再回填原文网址。'];
  return ['待适配', '当前没有该平台的专用发布接口。请在平台后台自行编辑并提交。'];
}

function ChannelGroup({ group }: { group: typeof groups[number] }) {
  const [selected, setSelected] = useState(0);
  const name = group.names[selected];
  const [label, detail] = method(group.id, name);
  return <section id={group.id} className={'lp-channels lp-wrap channels-' + group.id}>
    <small>{group.en}</small><h2>{group.title}</h2><p>{group.intro}</p>
    <div className="lp-logos" role="group" aria-label={group.title}>
      {group.names.map((platform,i) => {
        const x = group.x[i%6], y = group.y[Math.floor(i/6)];
        // The supplied artwork is a six-column sprite. Keep each brand mark at its original aspect ratio.
        return <button key={platform} aria-pressed={i===selected} onClick={()=>setSelected(i)}>
          <span className="lp-mark" aria-hidden="true">
            <img alt="" loading="lazy" src={group.image} style={{width:group.width/group.size*100+'%',left:(.5-x/group.size)*100+'%',top:(.5-y/group.size)*100+'%'}}/>
          </span>
          <strong>{platform}</strong>
          {group.id==='media' && <span className="lp-method">{method(group.id,platform)[0]}</span>}
        </button>;
      })}
    </div>
    <div className="lp-channel-info" aria-live="polite"><b>{name} · {label}</b><span>{detail}</span></div>
  </section>;
}

export default function Channels() {
  return <div className="lp-distribution">
    {groups.map(group=><ChannelGroup key={group.id} group={group}/>)}
  </div>;
}
