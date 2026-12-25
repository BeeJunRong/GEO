import { useState } from 'react';
import monitor from '../assets/art/login.webp';
import source from '../assets/art/page-where.webp';
import knowledge from '../assets/art/page-facts.webp';
import improve from '../assets/art/page-content.webp';
import './landing.css';

const features = [
  { label: '品牌监测', art: monitor, title: '用户问同一个问题，AI 每次都提到你吗？',
    intro: '围绕客户真实的选购问题，按平台、轮次查看每次回答。点开任意一条，回到当时的原文。',
    items: ['看品牌提及和推荐的区别', '对比同一道题的多次回答', '定位没有出现品牌的场景'] },
  { label: '引用分析', art: source, title: '哪些网页出现在 AI 的回答里？',
    intro: '沿着回答中的引用找到原始网页，分清品牌官网、行业媒体和其他来源。对比两轮结果，看哪些来源发生了变化。',
    items: ['查看引用域名', '回查具体链接', '区分没有引用和未取得引用信息'] },
  { label: '企业知识库', art: knowledge, title: 'AI 对品牌的描述，有什么依据？',
    intro: '把企业资料和已经核实的事实放在一起。核对产品、服务和案例的描述时，随时回看文档原文。',
    items: ['导入企业资料', '复核冲突和过期信息', '按问题查找原始证据'] },
  { label: '内容优化', art: improve, title: '发现信息缺口后，先改哪一篇？',
    intro: '从没被提到的问题出发，结合已有资料挑选主题。跟踪写稿和审核进度，修改后用相同问题复测。',
    items: ['按需求整理选题', '审核稿件中的事实', '对照修改前后的回答'] },
];

function Logo() {
  return <a href="#home" className="lp-logo" aria-label="GEO 首页"><svg width="36" height="36" viewBox="0 0 36 36" aria-hidden="true">
    <rect width="36" height="36" rx="11" fill="#0668ff" />
    <path d="M26 12a10 10 0 1 0 1 8H17" stroke="white" strokeWidth="3.5" fill="none" strokeLinecap="round"/>
    <circle cx="27" cy="9" r="3.4" fill="#8efaff"/></svg>GEO</a>;
}

export default function Landing() {
  const [index, select] = useState(0);
  const feature = features[index];
  return <div className="lp" id="home">
    <header><div className="lp-wrap"><Logo/>
      <nav aria-label="官网导航"><a href="#product">产品功能</a><a href="#workflow">使用流程</a><a href="#faq">常见问题</a></nav>
      <a href="#login" className="lp-login">登录 <span aria-hidden="true">↗</span></a>
    </div></header>
    <main>
      <div className="lp-sky">
        <svg className="lp-waves" viewBox="0 0 1600 660" preserveAspectRatio="none" aria-hidden="true">
          {Array.from({length: 22}, (_, i) => <path key={i} d={`M-30 ${220+i*10} C340 ${540-i*3} 520 ${620+i*5} 910 490 S1390 ${60+12*i} 1640 ${160+i*10}`} fill="none" stroke="white" strokeWidth="1.6"/>)}
        </svg>
        <section className="lp-hero lp-wrap">
          <div className="lp-eyebrow"><i/> 品牌 AI 搜索监测与优化</div>
          <h1>让你的品牌，<span>被 AI 看见</span></h1>
          <p>客户向 AI 寻找推荐时，谁被提到了？<br/>从回答原文和引用来源出发，找到值得补充的品牌信息。</p>
          <div className="lp-actions"><a className="lp-main" href="#login">登录工作台　→</a><a href="#product">了解产品</a></div>
        </section>
        <section className="lp-preview lp-wrap" id="product" aria-label="产品功能">
          <div className="lp-inner">
            <div className="lp-tabs" role="group" aria-label="选择产品功能">
              {features.map((f,i)=><button key={f.label} aria-pressed={index===i} onClick={()=>select(i)}>{f.label}</button>)}
            </div>
            <div className="lp-display" aria-live="polite"><div>
              <small>0{index+1}　/　{feature.label}</small>
              <h2>{feature.title}</h2><p>{feature.intro}</p>
              <ul>{feature.items.map(item=><li key={item}>{item}</li>)}</ul>
            </div><div className="lp-art"><img src={feature.art} alt=""/>
              <span aria-hidden="true">{['品牌提及', '引用域名', '知识问答', '内容审核'][index]}</span>
              <span aria-hidden="true">{['回答快照', '来源变化', '文档定位', '效果复测'][index]}</span>
            </div></div>
          </div>
        </section>
      </div>
      <section className="lp-flow lp-wrap" id="workflow">
        <h2>从一个客户问题开始</h2>
        <p>以「厦门同安新房整装可以找哪家公司？」为例</p>
        <ol>{[
          ['记录回答','每次独立提问，保留平台、时间、回答和引用。'],
          ['核对依据','查看推荐了哪些公司，回到原文确认服务区域和案例。'],
          ['补充资料','如果缺少同安案例，先核实施工内容，再完善案例页。'],
          ['同题复测','沿用相同问法和采集渠道，查看品牌提及与引用的变化。']
        ].map(([title,text],i)=><li key={title}><small>0{i+1}</small><h3>{title}</h3><p>{text}</p></li>)}</ol>
      </section>
      <section className="lp-faq lp-wrap" id="faq"><h2>常见问题</h2>
        <div>{[
          ['GEO 是什么？','GEO 指生成式引擎优化。通过观察 AI 如何回答客户问题，核实品牌资料、补充信息缺口，再用相同问题检查变化。'],
          ['提到品牌就算推荐吗？','仅出现品牌名算提及。回答明确建议选择该品牌，才会进一步判断为推荐。可以打开原文复核。'],
          ['能保证 AI 一定推荐我的品牌吗？','不能。回答会随平台、问题和时间变化。多次采样有助于看清差异，单次结果无法保证未来的推荐。'],
          ['如何进入工作台？','点击右上角登录，使用管理员分配的账号。已登录的用户再次访问时会直接进入工作台。']
        ].map(([q,a])=><details key={q}><summary>{q}</summary><p>{a}</p></details>)}</div>
      </section>
    </main>
    <footer className="lp-wrap"><Logo/><a href="#home">返回顶部 ↑</a><a href="#login">登录工作台 →</a></footer>
  </div>;
}
