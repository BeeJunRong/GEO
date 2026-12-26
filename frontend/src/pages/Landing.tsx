import LangSwitch from '../components/LangSwitch';
import { useRef, useState } from 'react';
import monitor from '../assets/art/login.webp';
import source from '../assets/art/page-where.webp';
import knowledge from '../assets/art/page-facts.webp';
import improve from '../assets/art/page-content.webp';
import { Sea, Swarm } from '../components/Scene3D';
import { Lights, Thread, useBackdrop } from '../components/Backdrop';
import { usePolish } from '../components/usePolish';
import Channels from './Channels';
import FlowStory from './FlowStory';
import './landing.css';
import './showcase.css';
import './motion.css';
import { Showcase, Capabilities, Planner } from './PublicShowcase';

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
  const [expanded, setExpanded] = useState(false);
  const [sea, setSea] = useState(false);
  const [swarm, setSwarm] = useState(false);
  const [finale, setFinale] = useState(false);
  const page = useRef<HTMLDivElement>(null);
  usePolish(page);
  useBackdrop(page);
  return <div className="lp" id="home" ref={page}><Lights/><Thread id="lp-line"/>
    <header><div className="lp-wrap"><Logo/>
      <button className="lp-burger" aria-expanded={expanded} onClick={()=>setExpanded(!expanded)}>菜单 {expanded?'−':'+'}</button>
      <nav className={expanded?'expanded':''} aria-label="官网导航" onClick={()=>setExpanded(false)}>
        <a href="#sample">看板体验</a><a href="#product">产品功能</a><a href="#workflow">使用流程</a>
        <a href="#media">发布渠道</a><a href="#team">团队协作</a><a href="#plan">监测计划</a><a href="#faq">常见问题</a>
      </nav>
      <LangSwitch className="lp-lang"/>
      <a href="#login" className="lp-login">登录 <span aria-hidden="true">↗</span></a>
    </div></header>
    <main>
      <div className={`lp-sky${sea ? ' on' : ''}`}>
        <Sea onReady={setSea}/>
        <svg className="lp-waves" viewBox="0 0 1600 660" preserveAspectRatio="none" aria-hidden="true">
          {Array.from({length: 22}, (_, i) => <path key={i} d={`M-30 ${220+i*10} C340 ${540-i*3} 520 ${620+i*5} 910 490 S1390 ${60+12*i} 1640 ${160+i*10}`} fill="none" stroke="white" strokeWidth="1.6"/>)}
        </svg>
        <section className="lp-hero lp-wrap">
          <div className="lp-eyebrow"><i/> 品牌 AI 搜索监测与优化</div>
          <h1>让你的品牌，<span>被 AI 看见</span></h1>
          <p>客户向 AI 寻找推荐时，谁被提到了？<br/>从回答原文和引用来源出发，找到值得补充的品牌信息。</p>
          <div className="lp-actions"><a className="lp-main" href="#login">登录工作台　→</a><a href="#sample">体验数据看板</a></div>
        </section>
        <Showcase/>
      </div>
      <section className="lp-wrap lp-product-title" id="product">
        <small>AI 搜索监测</small>
        <h2>品牌被提到了，还是被推荐了？</h2>
        <p>分开查看不同平台的网页回答与 API 结果，保留每次提问的原文和来源。</p>
        <div className="lp-platforms" aria-label="平台示例">{['豆包','DeepSeek','通义千问','文心','腾讯元宝','Kimi'].map(name=><span key={name}>{name}</span>)}</div>
        <p className="lp-caption">平台及渠道以工作台的实际配置和授权为准。</p>
      </section>
      <section className="lp-preview lp-wrap" aria-label="产品功能">
          <div className="lp-inner">
            <div className="lp-tabs" role="group" aria-label="选择产品功能">
              {features.map((f,i)=><button key={f.label} aria-pressed={index===i} onClick={()=>select(i)}>{f.label}</button>)}
            </div>
            <div className="lp-display" aria-live="polite"><div>
              <small>0{index+1}　/　{feature.label}</small>
              <h2>{feature.title}</h2><p>{feature.intro}</p>
              <ul>{feature.items.map(item=><li key={item}>{item}</li>)}</ul>
            </div><div className={`lp-art${swarm ? ' on' : ''}`}><img loading="lazy" src={feature.art} alt=""/><Swarm set="features" shape={index} onReady={setSwarm}/>
              <span aria-hidden="true">{['品牌提及', '引用域名', '知识问答', '内容审核'][index]}</span>
              <span aria-hidden="true">{['回答快照', '来源变化', '文档定位', '效果复测'][index]}</span>
            </div></div>
          </div>
      </section>
      <Capabilities/>
      <FlowStory/>
      <Channels/>
      <Planner/>
      <section className="lp-faq lp-wrap" id="faq"><h2>常见问题</h2>
        <div>{[
          ['GEO 是什么？','GEO 指生成式引擎优化。通过观察 AI 如何回答客户问题，核实品牌资料、补充信息缺口，再用相同问题检查变化。'],
          ['GEO 和 SEO 有什么区别？','SEO 关注网页在搜索结果中的发现与排名。GEO 还会追问，AI 的回答有没有提到品牌、如何描述它、引用了哪些来源。'],
          ['能看到竞争对手的表现吗？','可以按同一组问题核对有哪些竞品出现，查看提及位置和上下文。品牌同时出现并不代表 AI 更推荐其中一家。'],
          ['为什么网页端和 API 要分开看？','同一平台的网页和 API 可能使用不同模型、检索设置和上下文。把两个渠道分开，前后变化更容易解释。'],
          ['怎么判断一次内容更新是否有效？','先保存更新前的回答，在相同题目和渠道下复测，再比对提及、推荐和引用的变化。单轮涨跌不能证明是某一篇文章带来的。'],
          ['提到品牌就算推荐吗？','仅出现品牌名算提及。回答明确建议选择该品牌，才会进一步判断为推荐。可以打开原文复核。'],
          ['能保证 AI 一定推荐我的品牌吗？','不能。回答会随平台、问题和时间变化。多次采样有助于看清差异，单次结果无法保证未来的推荐。'],
          ['如何进入工作台？','点击右上角登录，使用管理员分配的账号。已登录的用户再次访问时会直接进入工作台。']
        ].map(([q,a])=><details key={q}><summary>{q}</summary><p>{a}</p></details>)}</div>
      </section>
      <section className={`lp-ending${finale ? ' on' : ''}`}><Sea finale onReady={setFinale}/><Thread id="lp-line-end"/><h2>从客户最常问的三个问题开始</h2>
        <div className="lp-actions"><a className="lp-main" href="#login">登录工作台　→</a><a href="#plan">准备监测计划</a></div>
      </section>
    </main>
    <footer className="lp-wrap"><div><Logo/><p>品牌 AI 搜索监测与优化</p></div>
      <div><b>产品</b><a href="#sample">看板体验</a><a href="#product">品牌监测</a><a href="#more">分析与优化</a></div>
      <div><b>发布渠道</b><a href="#media">自媒体平台</a><a href="#cms">CMS 与博客</a><a href="#news">新闻媒体</a></div>
      <div><b>使用指南</b><a href="#workflow">使用流程</a><a href="#team">团队协作</a><a href="#plan">监测计划</a></div>
      <div><b>帮助</b><a href="#faq">常见问题</a><a href="#login">登录工作台</a><a href="#home">返回顶部 ↑</a></div>
    </footer>
  </div>;
}
