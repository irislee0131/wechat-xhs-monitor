import assert from 'node:assert/strict';
import {Workbook,SpreadsheetFile} from '@oai/artifact-tool';

export async function semanticBook(items,meta,names,through,output,safe){
 const wb=Workbook.create(), overview=wb.worksheets.add('舆情总览'), focus=wb.worksheets.add('重点风险清单');
 const ev=meta.events, detail=ev?wb.worksheets.add('合并明细'):null, all=wb.worksheets.add(ev?'原文索引':'全部舆情明细');
 const navy='#14324F',teal='#006D70',ink='#263F55',muted='#49677D',amber='#96400E';
 const font=(color=ink,bold=false,size=10)=>({name:'Microsoft YaHei',color,bold,size});
 const ai=meta.semantic;
 const records=items.flatMap(r=>Object.entries(r.ai).map(([name,a])=>({r,name,a})));
 const high=records.filter(x=>['L2','L3','L4'].includes(x.a.level));
 const order=new Map();
 for(const {name,a} of high){
   const key=JSON.stringify([name,a.topic]);
   if(!order.has(key))order.set(key,order.size);
 }
 const rank=x=>order.get(JSON.stringify([x.name,x.a.topic]));
 high.sort((x,y)=>rank(x)-rank(y)||y.a.level.localeCompare(x.a.level));
 assert.equal(records.length,ai.total);assert.equal(high.length,ai.focus);
 assert.equal(records.filter(x=>x.a.status==='已分析').length,ai.success);
 const gap=Object.entries(meta.sources).flatMap(([p,s])=>Object.entries(s.keywords).filter(([,v])=>v['搜索成功']<v['计划']).map(([n])=>p+' '+n));
 const period=meta.start+' 至 '+through;
 function init(sh,widths,last,end,title,sub,color){
   sh.showGridLines=false;sh.tabColor=color;
   const base=sh.getRange('A1:'+end+last);
   base.format.font=font();base.format.rowHeight=24;base.format.verticalAlignment='center';
   widths.forEach((w,j)=>sh.getCell(0,j).format.columnWidth=w);
   for(const [i,label,fill,fg,size] of [[1,title,color,'#FFFFFF',15],[2,sub,'#E8F1F5',muted,10]]){
     const banner=sh.getRange('A'+i+':'+end+i);banner.merge();
     sh.getCell(i-1,0).values=[[label]];banner.format.fill=fill;banner.format.font=font(fg,true,size);banner.format.rowHeight=i===1?35:27;
   }
 }
 function header(sh,address,labels){
   let h=sh.getRange(address);h.values=[labels];h.format.fill=navy;h.format.font=font('#FFFFFF',true);h.format.rowHeight=28;h.format.horizontalAlignment='center';
 }
 function note(sh,i,text,warn=false){
   let b=sh.getRange('A'+i+':O'+i);b.merge();sh.getCell(i-1,0).values=[[text]];
   b.format.font=font(warn?amber:muted,warn);b.format.fill=warn?'#FFF1DF':'#F1F6F8';b.format.rowHeight=25;
 }
 const title='双平台舆情周报   /   '+period+'     ·     '+meta.total+' 篇去重内容';
 const counts=Object.entries(meta.sources).map(([p,s])=>p+' '+s.count+' 篇，检索 '+s.searches+'/'+s.planned).join('      |      ');
 init(overview,[27,10,10,10,10,11,11,10,10,10,10,10,12,12,12],names.length+13,'O',title,counts+'      |      '+ai.model+' 分析成功 '+ai.success+'/'+ai.total+' 条主体记录',navy);
 note(overview,3,(gap.length?'检索未完成 · '+gap.join('、')+'。':'采集状态 · '+meta.status+'。')+'  检索缺口不能视为零舆情。风险等级反映报道内容，事实需核实。',meta.status!=='完成'||ai.success!==ai.total);
 note(overview,4,ev?'按主体计 '+records.length+' 条，合并为 '+ev.groups.length+' 条明细。L2 及以上 '+high.length+' 条，合并为 '+ev.focus+' 项。下表仍按发布记录统计。'+(ev.failed?'有 '+ev.failed+' 批归并失败，已逐篇保留。':''):'每篇文章按涉及主体分别判断。L2 及以上共 '+high.length+' 条，按主体分为 '+order.size+' 组相似主题。',!!ev?.failed);
 const labels=['主体','记录','正面','中性','负面','正负混合','无法判断','L0','L1','L2','L3','L4','待核实','不适用','未分析'];
 header(overview,'A6:O6',labels);
 const last=Math.max(5,4+records.length), ref=c=>"'"+all.name+"'!$"+c+"$5:$"+c+"$"+last;
 names.forEach((name,j)=>{
   const i=j+7;overview.getCell(i-1,0).values=[[safe(name)]];
   const formulas=labels.slice(1).map((label,k)=>{
      let col=String.fromCharCode(66+k);
      return k===0?'=COUNTIF('+ref('A')+',$A'+i+')':'=COUNTIFS('+ref('A')+',$A'+i+','+ref(k<=5?'C':'B')+','+col+'$6)';
   });
   overview.getRange('B'+i+':O'+i).formulas=[formulas];
   overview.getRange('A'+i+':O'+i).format.fill=j%2?'#EDF4F7':'#FAFCFD';
 });
 const sum=names.length+7;
 overview.getCell(sum-1,0).values=[['主体记录合计']];
 overview.getRange('B'+sum+':O'+sum).formulas=[Array.from('BCDEFGHIJKLMNO',c=>'=SUM('+c+'7:'+c+(sum-1)+')')];
 overview.getRange('A'+sum+':O'+sum).format.fill='#D2E9E8';overview.getRange('A'+sum+':O'+sum).format.font=font(teal,true);
 overview.getRange('B7:O'+sum).format.horizontalAlignment='center';
 overview.getRange('J7:L'+(sum-1)).conditionalFormats.addCustom('J7>0',{fill:'#FCE3D6',font:{bold:true,color:amber}});
 note(overview,sum+2,'L0 无明显风险    ·    L1 关注    ·    L2 一般    ·    L3 较高    ·    L4 重大。情绪与风险独立判断，负面措辞不等于已发生风险。');
 note(overview,sum+3,'不适用表示与主体无关。待核实表示证据不足。未分析表示未取得合格结果。规则命中仅供比对。');
 const basis={};for(const r of items){let b=Object.values(r.ai)[0].basis;basis[b]=(basis[b]||0)+1;}
 note(overview,sum+4,'分析材料（按篇）   '+Object.entries(basis).map(([k,v])=>k+' '+v).join('    ·    ')+(meta.archive_only?'。含仅由同期存档补入的 '+meta.archive_only+' 篇。':'。')+'仅标题、摘要或摘录需重点复核。');
 overview.freezePanes.freezeRows(6);
 const headers=['监控主体','风险等级','情绪','风险标签','事件摘要','原文引句','原文','关联程度','文本依据','置信度','信息性质','建议核查','相似主题与事件','发布日期','平台','标题','发布者','点赞','阅读','评论','收藏','规则命中','原归类','分析与复核提示','正文摘录','来源网址'];
 const widths=[24,13,14,31,52,56,15,15,17,12,18,36,35,16,12,45,22,11,11,11,11,15,17,23,55,42];
 const arr=x=>{const {r,name,a}=x;return [name,a.level,a.tone||'—',a.tags||'',a.summary||'',a.quote||'',null,a.relation||'—',(a.review?'需复核 · ':'')+a.basis,a.confidence||'—',a.kind||'',a.action||'',(a.topic?a.topic+'（'+a.mentions+'篇） · ':'')+(a.event||''),r.date==='未知'?'待核实':new Date(r.date+'T00:00:00Z'),r.platform,r.title,r.author,r.likes,r.reads,r.comments,r.collects,r.risk||'',r.matches[name],a.review||a.status,r.excerpt,r.url].map(safe)};
 let sources=records;
 if(ev){
   sources=[];
   const groups=ev.groups.map(g=>{
     const members=g.ids.map(i=>records[i]),start=sources.length+5;
     assert(members.length && members.every(x=>x.name===g.name && x.a.code===g.code));
     sources.push(...members);
     const dates=members.map(x=>x.r.date).filter(d=>d!=='未知').sort();
     const authors=[...new Set(members.map(x=>x.r.author).filter(Boolean))];
     const wx=members.filter(x=>x.r.platform==='微信').length;
     const notes=[...new Set(members.flatMap(x=>x.a.review?.split('、')||[]))];
     const title=g.title && !['无','无具体风险事件','无明显风险'].includes(g.title)?g.title:members[0].r.title;
     return [g.name,g.level,title,members.length,g.summary,g.extra||'',null,wx,members.length-wx,
       authors.join('、')||'未获取',dates[0]||'未知',dates.at(-1)||'未知',g.code,
       [...new Set(members.map(x=>x.a.tone||'未分析'))].join('、'),notes.join('、'),
       members[0].r.url].map(safe).concat(start);
   });
   assert.equal(new Set(sources).size,records.length);assert.equal(sources.length,records.length);
   for(const [sh,list,caption,color,table] of [[focus,groups.filter(x=>['L2','L3','L4'].includes(x[1])),'重点风险清单',amber,'Priority'],[detail,groups,'合并明细',teal,'Events']]){
     const end=Math.max(5,4+list.length);
     init(sh,[24,14,37,12,58,49,19,12,13,43,16,16,14,20,24,44],end,'P',caption+'    /    '+list.length+' 项    ·    '+period,'每行是一项合并信息，等级取组内最高值。点“查看来源”跳至原文索引，按相同编号查阅全部发布。转载数不等于独立证实次数。',color);
     header(sh,'A4:P4',['监控主体','最高等级','事项','发布篇数','合并摘要','补充信息与差异','来源明细','微信篇数','小红书篇数','发布账号','最早发布','最近发布','编号','情绪分布类型','复核提示','代表原文网址']);
     if(list.length){
       sh.getRange('A5:P'+end).values=list.map(x=>x.slice(0,16));
       sh.getRange('G5:G'+end).formulas=list.map(x=>["=HYPERLINK(\"#'原文索引'!A"+x[16]+"\",\"查看来源\")"]);
     }else sh.getCell(2,0).values=[['当前无符合条件的记录']];
     const tbl=sh.tables.add('A4:P'+end,true,table);tbl.style='TableStyleLight1';tbl.showFilterButton=true;
     sh.getRange('A5:P'+end).format.wrapText=true;
     list.forEach((x,i)=>{
       const r=sh.getRange('A'+(5+i)+':P'+(5+i));
       r.format.fill=i%2?'#EFF5F8':'#FFFFFF';
       r.format.rowHeight=Math.min(405,Math.max(65,18*Math.max(...[2,4,5,9,14].map(j=>Math.ceil(String(x[j]).length/({2:16,4:25,5:21,9:18,14:10})[j])))+15));
       sh.getCell(i+4,1).format.fill=({L4:'#F8C9C4',L3:'#FFDBBE',L2:'#FFF0C8',L1:'#DDEBF8',L0:'#DDF2ED'})[x[1]]||'#E9EDF2';
     });
     sh.getRange('D5:D'+end).format.font=font(teal,true,12);
     sh.getRange('G5:G'+end).format.font=font('#115F9A',true);
     sh.freezePanes.freezeRows(4);sh.freezePanes.freezeColumns(2);
   }
   headers[12]='合并编号';
 }
 for(const [sh,list,caption,color,table] of (ev?[[all,sources,'原文索引',teal,'Details']]:[[all,records,'全部舆情明细',teal,'Details'],[focus,high,'重点风险清单  /  L2 至 L4',amber,'Priority']])){
   const end=Math.max(5,4+list.length);
   init(sh,widths,end,'Z',caption+'    ·    '+list.length+' 条    /    '+period,'采集'+meta.status+'    |    每行对应一篇文章中的一个主体。先核对文本依据及原文，再判断是否需要跟进。',color);
   if(!list.length){sh.getCell(2,0).values=[['当前无符合条件的记录']];}
   header(sh,'A4:Z4',headers);
   if(list.length){
     sh.getRange('A5:Z'+end).values=list.map(x=>{const row=arr(x);if(ev)row[12]=x.a.code;return row});
     sh.getRange('G5:G'+end).formulas=list.map((_,i)=>['=HYPERLINK(Z'+(i+5)+',"查看原文")']);
   }
   const t=sh.tables.add('A4:Z'+end,true,table);t.style='TableStyleLight1';t.showFilterButton=true;
   const data=sh.getRange('A5:Z'+end);data.format.wrapText=true;data.format.rowHeight=96;data.format.verticalAlignment='center';
   sh.getRange('N5:N'+end).setNumberFormat('yyyy-mm-dd');
   sh.getRange('G5:G'+end).format.font=font('#115F9A',true);
   sh.getRange('R5:U'+end).setNumberFormat('#,##0');
   list.forEach(({a},j)=>{
     const l=j+5;
     sh.getRange('A'+l+':Z'+l).format.fill=j%2?'#EFF5F8':'#FFFFFF';
     const cell=sh.getCell(l-1,1);
     cell.format.fill=({L4:'#F8C9C4',L3:'#FFDBBE',L2:'#FFF0C8',L1:'#DDEBF8',L0:'#DDF2ED'})[a.level]||'#E9EDF2';
     cell.format.font=font(['L4','L3','L2'].includes(a.level)?amber:ink,true);
   });
   sh.freezePanes.freezeRows(4);sh.freezePanes.freezeColumns(2);
 }
 wb.recalculate();
 const totals=overview.getRange('B'+sum+':O'+sum).values[0];
 assert.equal(totals[0],records.length);
 assert.equal(totals.slice(8,11).reduce((a,b)=>a+b,0),high.length);
 assert.equal(totals.slice(6).reduce((a,b)=>a+b,0),records.length);
 console.log('主体统计',totals);
 await (await SpreadsheetFile.exportXlsx(wb)).save(output);
}
