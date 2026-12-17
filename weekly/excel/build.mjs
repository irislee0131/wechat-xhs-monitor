import fs from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';
import {Workbook, SpreadsheetFile} from '@oai/artifact-tool';

const [dir, output] = process.argv.slice(2);
if (!dir || !output) throw Error('需要本次报告目录和 .xlsx 输出路径');
const read = async name => JSON.parse(await fs.readFile(path.join(dir, name), 'utf8'));
const report = await read('report.json');
const status = await read('status.json');
const {items, ...meta} = report;
assert.deepEqual(meta, status);
const {sources, start, end_exclusive, min_likes, total} = status;
const through = new Date(Date.parse(end_exclusive) - 86400000).toISOString().slice(0,10);
const names = Object.keys(sources['微信'].keywords);
const groups = ['相关','商业体/项目','疑似官方','待复核'];
const group = item => groups.find(g => Object.values(item.matches).includes(g));
const safe = value => {
  if (typeof value !== 'string') return value;
  const clean = value.replace(/[\u0000-\u001F]+/g,' ').trim();
  return clean.startsWith('=') ? "'" + clean : clean;
};
assert.equal(items.length, total);
assert.equal(new Set(items.map(i=>i.url)).size, total);
for (const [name, source] of Object.entries(sources)) {
  assert.deepEqual(Object.keys(source.keywords), names);
  assert.equal(source.count, items.filter(i=>i.platform===name).length);
  assert.equal(source.searches, Object.values(source.keywords).reduce((n,k)=>n+k['搜索成功'],0));
  assert.equal(source.planned, Object.values(source.keywords).reduce((n,k)=>n+k['计划'],0));
}
for (const g of groups) assert.equal(items.filter(row=>group(row)===g).length, status.counts[g]||0);
for (const item of items) {
  const url = new URL(item.url);
  assert.equal(url.protocol,'https:');
  assert.equal(url.host, {'微信':'mp.weixin.qq.com','小红书':'www.xiaohongshu.com'}[item.platform]);
  assert(!url.username && !url.password && !/[<>"\r\n]|xsec_token|access_token/i.test(item.url));
  assert(item.date === '未知' ? group(item)==='待复核' : item.date>=start && item.date<end_exclusive);
  assert(item.likes==null || item.likes>=min_likes);
  assert(group(item) && Object.keys(item.matches).every(name=>names.includes(name)));
}
if(status.semantic){
  const {semanticBook}=await import('./semantic.mjs');
  await semanticBook(items,status,names,through,output,safe);
} else {
const rows = items.map(i => [
  i.date==='未知' ? '待核实' : new Date(i.date+'T00:00:00Z'), i.platform,
  Object.keys(i.matches).join('、'), i.title || i.excerpt?.slice(0,32) || '无标题',
  group(i), i.risk||null, i.author||'—', null, i.likes, i.reads, i.comments, i.collects,
  i.excerpt||'', Object.entries(i.matches).map(([n,t])=>n+'（'+t+'）').join('、'), i.url
].map(safe));
const wb=Workbook.create(), sheet=wb.worksheets.add('监控明细');
console.log('准备表格',rows.length);
sheet.showGridLines=false;
sheet.tabColor='#193A61';
const range=a=>sheet.getRange(a);
const top=7, first=8, last=Math.max(first,top+rows.length);
const navy='#173556', blue='#235D87', grey='#50677E';
const font=(color=navy,bold=false,size=10)=>({name:'Microsoft YaHei',size,color,bold});
const set=(a,v)=>{range(a).values=[[v]]};
const val=(a,f)=>{range(a).formulas=[[f]]};
const wh=[117,94,186,356,116,102,170,104,78,84,78,78,525,255,425];
const all=range('A1:O'+last);
all.format.font=font();
all.format.verticalAlignment='center';
all.format.rowHeight=21;
wh.forEach((px,i)=>sheet.getCell(0,i).format.columnWidth=Math.ceil(px/7));
range('A1:O1').format.rowHeight=8;
range('A2:O2').format.rowHeight=30;
set('A2','微信公众号与小红书舆情周报');
range('A2').format.font=font(navy,true,15);
set('D2',start+' 至 '+through+'  北京时间');
range('D2').format.font=font(blue,true,11);
set('E2','采集'+status.status);
range('E2').format.font=font(status.status==='完成'?'#08665E':'#A3431C',true,11);
range('A2:O2').format.borders={bottom:{style:'medium',color:blue}};
set('A3','微信');set('A4','小红书');set('A5','合计');
const cols='B'+first+':B'+last;
for (const [r,platform] of [[3,'微信'],[4,'小红书']]) {
  const source=sources[platform],d=source.details;
  val('B'+r,'=COUNTIFS('+cols+',A'+r+')');
  set('C'+r,'搜索完成 '+source.searches+' / '+source.planned+' 次');
  set('D'+r,'详情核验 '+d['成功']+' / '+d['候选']+' 篇，失败 '+d['失败']+' 篇，跳过 '+d['跳过']+' 篇');
  set('E'+r,r===3?'待复核':'疑似官方');
  val('F'+r,'=COUNTIFS(E'+first+':E'+last+',E'+r+')');
}
val('B5','=SUM(B3:B4)');
set('C5',names.length+' 个监控主体');
set('D5','按平台去重，同一条内容可涉及多个主体。');
set('E5','含风险词');val('F5','=COUNTA(F'+first+':F'+last+')');
range('A3:F5').format.fill='#EFF5FA';
range('A3:A5').format.font=font(navy,true);
range('C3:D5').format.font=font(grey);
for (const c of ['B','F']) {
  range(c+'3:'+c+'5').setNumberFormat('#,##0" 条"');
  range(c+'3:'+c+'5').format.font=font(blue,true);
  range(c+'3:'+c+'5').format.horizontalAlignment='center';
}
range('A5:F5').format.borders={top:{style:'thin',color:'#C8D9E5'}};
const missing = Object.values(sources).some(s=>s.status!=='完成');
set('A6',(missing?'采集有缺口，零命中需复查。':'')+'已知点赞数至少 '+min_likes+'。互动数据留空表示未获取。风险词仅提示核查，请结合原文判断。');
range('A6').format.font=font(missing?'#9F411F':grey,missing);
const branches=names.filter(n=>/^浦发银行.+分行$/.test(n));
const others=names.filter(n=>!branches.includes(n));
set('G3',branches.length?'浦发银行分行':'监控主体');
range('G3').format.font=font(navy,true);
set('H3',branches.length?branches.map(n=>n.slice(4,-2)).join('、'):names.join('、'));
range('H3').format.font=font(grey);
set('G4',branches.length?'其他监控主体':'原文核查');
set('H4',branches.length?(others.join('、')||'无'):'点击“查看原文”打开文章或笔记。');
range('H4').format.font=font(grey);
const gaps = Object.entries(sources).flatMap(([platform,src])=>Object.entries(src.keywords)
  .filter(([,n])=>n['搜索成功']<n['计划']).map(([name])=>platform+' '+name));
set('G5', gaps.length ? '查询缺口' : '查询覆盖');
set('H5', gaps.length ? gaps.join('、') : '已执行全部计划查询');
range('H5').format.font=font(gaps.length?'#9F411F':grey);
range('G4:G5').format.font=font(navy,true);
range('A6:O6').format.rowHeight=25;
range('A7:O7').values=[['发布日期','平台','监控主体','标题','归类','风险词','发布者','原文','点赞','阅读','评论','收藏','正文摘录','各主体归类','来源网址']];
if(rows.length) {
  range('A8:O'+last).values=rows;
  range('H8:H'+last).formulas=rows.map((_,k)=>['=HYPERLINK(O'+(k+8)+',"查看原文")']);
}
const table=sheet.tables.add('A7:O'+last,true,'Mentions');
console.log('已写入明细');
table.style='TableStyleLight1';
table.showFilterButton=true;
const head=range('A7:O7');
head.format={fill:navy,font:font('#FFFFFF',true),horizontalAlignment:'center',verticalAlignment:'center',rowHeight:26};
head.format.borders={insideVertical:{style:'thin',color:'#FFFFFF'}};
const data=range('A8:O'+last);
data.format.wrapText=true;
data.format.verticalAlignment='center';
data.format.font=font('#1F3447');
range('A8:A'+last).setNumberFormat('yyyy-mm-dd');
range('I8:L'+last).setNumberFormat('#,##0');
for(const c of ['B','E','F','H']) range(c+'8:'+c+last).format.horizontalAlignment='center';
range('H8:H'+last).format.font=font('#1163B0',true);
range('M8:O'+last).format.font=font(grey);
const units = s=>Array.from(String(s??'')).reduce((n,c)=>n+(c.charCodeAt(0)>255?1:0.57),0);
rows.forEach((row,i)=>{
  const r=range('A'+(i+8)+':O'+(i+8));
  const lines=Math.max(2,...[2,3,6,12,13,14].map(j=>Math.ceil(units(row[j])*14.6/(wh[j]-18))));
  r.format.rowHeight=Math.min(400,lines*16+9);
  r.format.fill=i%2===0?'#FFFFFF':'#F4F8FC';
});
range('E8:E'+last).conditionalFormats.add('containsText',{text:'待复核',format:{fill:'#FFF0D2',font:{bold:true,color:'#8C490B'}}});
range('F8:F'+last).conditionalFormats.addCustom('LEN(F8)>0',{fill:'#FCE7DF',font:{bold:true,color:'#9F3618'}});
sheet.freezePanes.freezeRows(7);
sheet.freezePanes.freezeColumns(2);
console.log('开始重算');
wb.recalculate();
console.log('核对统计');
const actual=range('B3:B5').values.flat();
assert.deepEqual(actual,[sources['微信'].count,sources['小红书'].count,total]);
assert.deepEqual(range('F3:F5').values.flat(),[status.counts['待复核']||0,status.counts['疑似官方']||0,items.filter(i=>i.risk).length]);
const check=await wb.inspect({kind:'table',sheetId:sheet.name,range:'A3:F5',include:'values,formulas',tableMaxRows:3,tableMaxCols:6,maxChars:600});
console.log(check.ndjson);
const errors=await wb.inspect({kind:'match',searchTerm:'#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A|#NUM!|#NULL!',options:{useRegex:true,maxResults:5},maxChars:320});
console.log(errors.ndjson);
await fs.mkdir(path.dirname(output),{recursive:true});
await (await SpreadsheetFile.exportXlsx(wb)).save(output);
console.log('已核对', total, '条，输出',output);
}
