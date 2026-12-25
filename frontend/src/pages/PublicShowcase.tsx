import { useState } from 'react';
import plinth from '../assets/art/plinth.webp';
import rivals from '../assets/art/page-reports.webp';
import check from '../assets/art/page-verify.webp';
import visit from '../assets/art/page-deploy.webp';
import author from '../assets/art/article.webp';
import todo from '../assets/art/todo.webp';
import cite from '../assets/art/cite.webp';

// Frozen, anonymized public search observation. Never fetch private reports on this route.
const queries: [string, number[]][] = [
  ['厦门本地有哪些装修公司值得了解？',[2]],
  ['厦门同安新房整装可以找哪家公司？',[1,3,4]],
  ['厦门老房翻新有哪些装修公司可以选？',[1,3]],
  ['厦门思明区二手房改造找哪家装修公司？',[5]],
  ['厦门湖里小户型装修公司有哪些？',[]],
  ['厦门集美新房装修找哪家公司？',[1]],
  ['厦门海沧精装房改造找哪家公司？',[]],
  ['厦门翔安整装公司有哪些？',[3]],
  ['厦门厨房卫生间局部翻新找哪家？',[1,4]],
];
const positions = [1,2,3,4,5];
const labels = ['本地装修','同安整装','老房翻新','思明改造','湖里小户型','集美新房','海沧改造','翔安整装','厨卫局改'];

function PositionChart({ counts }: { counts: number[] }) {
  return <svg className="lp-chart" viewBox="0 0 500 268" role="img" aria-label={'官网在前五位分别出现 '+counts.join('、')+' 次'}>
    <defs>
      <linearGradient id="lp-front" x2="0" y2="1"><stop stopColor="#60baff"/><stop offset="1" stopColor="#0060ff"/></linearGradient>
      <linearGradient id="lp-back" x2="0" y2="1"><stop stopColor="#e6f3ff"/><stop offset="1" stopColor="#fff"/></linearGradient>
    </defs>
    <rect x="55" y="23" width="390" height="162" rx="18" fill="url(#lp-back)" />
    {[70,110,150].map(y=><path key={y} d={`M76 ${y}h348`} stroke="#bddaff" strokeDasharray="3 6"/>)}
    <image href={plinth} x="0" y="126" width="500" height="140"/>
    {counts.map((n,i)=>{
      const x=101+74*i, y=184-n*31;
      return <g key={i} transform={`translate(${x} 0)`}>
        <ellipse cx="0" cy="183" rx="31" ry="9" fill="#2268ee" opacity=".12"/>
        {n>0 && <><rect x="-25" y={y} width="36" height={184-y} fill="url(#lp-front)"/>
          <path d={`M11 ${y}l14-8V176l-14 8Z`} fill="#1549c1"/>
          <path d={`M-25 ${y}l14-8h36l-14 8Z`} fill="#98d7ff"/>
          <path d={`M-20 ${y+5}V180`} stroke="#ffffff77" strokeWidth="3"/></>}
        <text y={y-17} textAnchor="middle" fill="#1143a9" fontWeight="700" fontSize="20">{n}</text>
        <text y="259" textAnchor="middle" fill="#41597f" fontSize="16">第{i+1}位</text>
      </g>;
    })}
  </svg>;
}

export function Showcase() {
  const [mode,setMode] = useState(0);
  const [selected,choose] = useState(1);
  const ids = queries.map((_,i)=>i).filter(i=>!mode || (mode===1 ? [1,5,7].includes(i) : mode===2 ? [2,3,6,8].includes(i) : !queries[i][1].length));
  const hits = ids.filter(i=>queries[i][1].length).length;
  const counts = positions.map(n=>ids.filter(i=>queries[i][1].includes(n)).length);
  const total = counts.reduce((a,b)=>a+b,0);
  const [question,where]=queries[selected];
  return <section id="sample" className="lp-preview lp-wrap" aria-label="体验检索看板">
    <div className="lp-inner">
      <div className="lp-demo-top"><strong><i/> 厦门家装 · 网页检索观察</strong><span>匿名案例　2026.12.25</span></div>
      <div className="lp-demo">
        <div className="lp-demo-left">
          <div className="lp-pills" role="group" aria-label="筛选需求">
            {['全部需求','新房整装','翻新改造','未见官网'].map((s,i)=><button key={s} aria-pressed={i===mode} onClick={()=>{setMode(i);choose([1,1,2,4][i]);}}>{s}</button>)}
          </div>
          <div className="lp-figures" aria-live="polite">
            <div>官网覆盖问题<b>{(hits*100/ids.length).toFixed(1)}%</b>{hits} / {ids.length} 道</div>
            <div>官网所占位置<b>{(total*100/(ids.length*5)).toFixed(1)}%</b>{total} / {ids.length*5} 条</div>
            <div>未见官网<b>{ids.length-hits}</b>道问题</div>
          </div>
          <PositionChart counts={counts}/>
          <p>官网在各位置出现的次数</p>
        </div>
        <div className="lp-demo-right">
          <b>点击需求，查看原问题</b>
          <div className="lp-heat">{ids.map(i=><button key={i} aria-pressed={selected===i} onClick={()=>choose(i)}>
            <span>{labels[i]}</span>{positions.map(n=><i key={n} className={queries[i][1].includes(n)?'match':''}>{n}</i>)}
          </button>)}</div>
          <div className="lp-answer" aria-live="polite"><b>{question}</b><p>{where.length?'官网出现在第 '+where.join('、')+' 位。':'前五条未出现官网，其他网站是否提及品牌仍需核实。'}</p></div>
        </div>
      </div>
      <div className="lp-disclaimer">每题检索一次，保留前五条。蓝色格子代表官网。样本仅反映当次网页结果，不能用来计算 AI 提及率。</div>
    </div>
  </section>;
}

const capabilities = [
  [rivals,'竞品分析','客户问同一道题时，哪些品牌和你一起出现？回到回答上下文，区分被比较和被推荐。'],
  [check,'事实核验','逐句核对产品描述。把有依据、与资料矛盾、暂时无法核实的说法分开处理。'],
  [visit,'官网检查','查看官网检查记录和爬虫来访线索，再单独核实回答里有没有引用官网。'],
  [author,'选题与写稿','从用户的实际需求中选题，结合已确认的企业资料起草内容，把缺证据的说法留给审核人。'],
  [todo,'发布跟踪','从稿件审核到发布记录，查清哪些内容已经发布、哪些仍需处理。'],
  [cite,'效果复测','用相同平台、渠道和题目比较前后回答，定位新增和消失的引用来源。'],
];
const roles = [
  ['品牌负责人','先看客户在哪些问题上找不到你','从品牌提及变化进入具体问题，判断是单次波动，还是多次回答都没提到品牌。','查看分母与轮次','跟踪重点问题','阅读客户报告'],
  ['内容运营','把缺少的证据写进下一篇内容','选出高频缺口，回查被引用的来源和企业资料。核准案例后，再交给编辑补充。','定位内容缺口','核对事实来源','跟进稿件审核'],
  ['服务团队','分开管理客户，按权限交付报告','切换授权项目，分别维护品牌别名、问题和知识资料。把内部审阅和客户可见的报告分开。','切换客户项目','分配审核职责','交付已审核报告'],
];
export function Capabilities() {
  const [role,setRole] = useState(0);
  return <>
    <section className="lp-more lp-wrap" id="more"><small>产品能力</small><h2>从 AI 的一句回答，找到下一步行动</h2>
      <div>{capabilities.map(([icon,name,body])=><article key={name} className="lp-card"><img loading="lazy" src={icon} alt="" width="62" height="62"/><h3>{name}</h3><p>{body}</p></article>)}</div>
    </section>
    <section className="lp-team" id="team"><div className="lp-wrap">
      <div><small>团队协作</small><h2>同一份证据，<br/>不同的工作视角</h2>
      <div className="lp-pills">{roles.map(([name],i)=><button key={name} aria-pressed={role===i} onClick={()=>setRole(i)}>{name}</button>)}</div></div>
      <div className="lp-role lp-card" aria-live="polite"><h3>{roles[role][1]}</h3><p>{roles[role][2]}</p>
        {roles[role].slice(3).map((item,i)=><div key={item}><b>0{i+1}</b>{item}</div>)}
      </div>
    </div></section>
  </>;
}

const scenarios = [
  ['家装服务','厦门同安新房整装可以找哪家公司？','厦门老房翻新有哪些装修公司可以选？','厦门厨房卫生间局部翻新找哪家？'],
  ['消费品牌','小厨房适合哪些家用咖啡机？','新手买半自动咖啡机怎么选？','有哪些方便清洗的咖啡机？'],
  ['企业软件','小团队常用的项目管理工具有哪些？','跨部门协作适合哪些项目管理软件？','哪些项目管理工具支持分级权限？'],
];
export function Planner() {
  const [scenario,setScenario]=useState(0);
  const [channels,setChannels]=useState(2);
  const [name,...questions]=scenarios[scenario];
  const count=questions.length*3*channels;
  function download(){
    const text=[name+' · 首轮监测计划',...questions.map((q,i)=>i+1+'. '+q),
      '每题每渠道独立提问 3 次，'+channels+' 个渠道，共计划 '+count+' 次。',
      '逐条记录平台、渠道、时间、原文、引用和有效性。失败项另记，不计入有效分母。',
      '实际采集前请确认渠道授权和预算。'].join('\r\n');
    const url=URL.createObjectURL(new Blob(['\uFEFF'+text],{type:'text/plain;charset=utf-8'}));
    const link=document.createElement('a');link.href=url;link.download=name+'-首轮监测计划.txt';link.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  return <section className="lp-planner lp-wrap" id="plan"><small>免费体验</small><h2>试着规划第一轮监测</h2>
    <p>选一个业务场景，看看客户会怎么问、需要采集多少次。</p>
    <div className="lp-box">
      <div><div className="lp-pills">{scenarios.map(([title],i)=><button key={title} aria-pressed={scenario===i} onClick={()=>setScenario(i)}>{title}</button>)}</div>
      <ol>{questions.map(q=><li key={q}>{q}</li>)}</ol></div>
      <div className="lp-total lp-card"><label>监测渠道数　<select value={channels} onChange={e=>setChannels(Number(e.target.value))}>{[1,2,3,4,5,6].map(n=><option key={n}>{n}</option>)}</select></label>
        <p aria-live="polite">3 道题 × 3 次 × {channels} 个渠道</p><strong>{count} 次</strong>
        <button onClick={download}>下载监测计划 ↓</button></div>
    </div>
    <p>仅在本地估算。网页端和 API 分开计数，不发起采集，不产生调用费用。</p>
  </section>;
}
