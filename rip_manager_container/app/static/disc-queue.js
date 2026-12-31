"use strict";
const $q = id=>document.getElementById(id);
const qp='/disc-queue/api';
let offset=0, current=null, busy=false;
const limit=50;
function tell(message,error=false){$q('message').textContent=message;$q('message').classList.toggle('error',error)}
async function call(path='',options={}){
  const r=await fetch(qp+path,{...options,headers:{'Content-Type':'application/json'}});
  if(r.status===401){throw Error('Session expired. Open Dashboard and unlock Rip Manager.')}
  const d=await r.json();if(!r.ok)throw Error(typeof d.detail==='string'?d.detail:'Invalid or incomplete disc details');return d;
}
function el(tag,text,cls){let x=document.createElement(tag);if(text!=null)x.textContent=text;if(cls)x.className=cls;return x}
function button(text,fn,cls){let b=el('button',text,cls);b.type='button';b.onclick=()=>act(fn);return b}
async function act(fn){if(busy)return;busy=true;try{await fn();await load();}catch(e){tell(e.message,true)}finally{busy=false}}
function post(path,body){return call(path,{method:'POST',body:JSON.stringify(body??{})})}
function driveName(d){return d==='EXTERNAL'?'Ex':d}
const stateLabels={queued:'Queued',reserved:'Insert next disc',starting:'Starting',ripping:'Ripping',complete:'Rip complete (sorting separate)',failed:'Rip failed',attention:'Check previous start',skipped:'Skipped'};
function render(data){
 current=data;$q('enabled').checked=data.enabled;
 const c=data.counts;
 $q('counts').textContent=`${c.reserved||0} ready to swap • ${c.ripping||0} ripping • ${c.queued||0} queued • ${c.complete||0} ripped`;
 const list=$q('assignments');list.replaceChildren();
 for(const row of data.items){
   const wrap=el('article',null,'queue-item '+row.state);const info=el('div');
   const status=el('span',(row.drive?'Drive '+driveName(row.drive)+' · ':'')+(stateLabels[row.state]||row.state),'badge');
   info.append(status,el('h3',row.label));
   if(row.media.barcode)info.append(el('p','Barcode: '+row.media.barcode,'small'));
   if(row.expected_label)info.append(el('p','Expected disc label: '+row.expected_label,'small'));
   if(row.error)info.append(el('p',row.error,'error'));
   if(row.state==='reserved')info.append(el('p','Insert this disc, close the tray, wait for detection, then confirm.','small'));
   const actions=el('div',null,'actions');
   if(['reserved','failed'].includes(row.state)&&data.enabled){
     const retry=row.state==='failed';
     actions.append(button(retry?'Confirm & retry':'Confirm & start',async()=>{
       const body={node_id:row.node_id,drive:row.drive,confirmed:true};
       if(retry){
         const check=await call('/'+row.id+'/retry-check');
         if(!confirm('Retry '+check.assignment+' in drive '+driveName(row.drive)+'? Detected label: '+check.label+'.'+(check.historical?' Previous terminal failure retained in history after restart.':'')+' Check the actual disc number, as the label may cover an entire season.'))return;
         body.retry_failed=true;body.confirmed_label=check.label;
       }else if(!confirm('Is '+row.label+' physically in drive '+driveName(row.drive)+'?'))return;
       await post('/'+row.id+'/confirm',body);tell(retry?'Rip retry started on '+driveName(row.drive)+'.':'Rip started on '+driveName(row.drive)+'.')
     },'primary'));
   }
   if(['reserved','failed','queued'].includes(row.state)){
     if(row.state==='queued')actions.append(button('Move to front',async()=>{await post('/'+row.id+'/first');tell('Moved to front of the stack.')}));
     else actions.append(button('Return to end',async()=>{await post('/'+row.id+'/release');tell('Returned to end of stack. Remove the old disc before confirming another.')}));
     actions.append(button('Skip',async()=>{if(confirm('Skip '+row.label+'? No files will be deleted.')){await post('/'+row.id+'/skip');tell('Disc skipped.')}},'danger'));
   }
   if(row.state==='attention')actions.append(button('Resolve after eject',async()=>{if(confirm('The previous start was uncertain. Have you ejected the disc and checked that no rip is active?')){await post('/'+row.id+'/resolve');tell('Returned to queue.')}}));
   wrap.append(info,actions);list.append(wrap);
 }
 if(!data.items.length)list.append(el('p','No discs yet. Add your stack below.'));
 $q('page').textContent=data.total? `${offset+1}–${Math.min(offset+limit,data.total)} of ${data.total}`:'0 discs';
 $q('prev').disabled=!offset;$q('next').disabled=offset+limit>=data.total;
}
async function load(){try{const d=await call('?offset='+offset+'&limit='+limit);render(d)}catch(e){tell(e.message,true)}}
function expand(value,type){
 let text=String(value||'').trim();
 if(!text&&type==='movie')return [null];if(!text)throw Error('Enter the disc number(s)');
 const out=[];
 for(const part of text.split(',')){
   const m=part.trim().match(/^(\d+)(?:\s*[-–]\s*(\d+))?$/);if(!m)throw Error('Disc numbers must be like 1-6 or 1,3,4');
   const a=Number(m[1]), b=m[2]?Number(m[2]):a;
   if(a<1||b<a||b>999||b-a>499)throw Error('Invalid disc number range');
   for(let n=a;n<=b;n++)if(!out.includes(n))out.push(n);
 }return out;
}
function records(title,year,type,season,discs,episodes='',barcode='',label='',creator='',narrator=''){
 if(!title.trim()||!/^\d{4}$/.test(String(year))||!['tv','movie','music','audiobook'].includes(type))throw Error('Each row needs a title, four-digit year and media type');
 let d=expand(discs,type);if(d.length>1&&(episodes||label))throw Error('Episode ranges and exact labels require individual disc rows.');
 if(type==='tv'&&!/^\d+$/.test(String(season)))throw Error('TV discs need a season');
 return d.map(disc=>({title:title.trim(),year:Number(year),media_type:type,season:type==='tv'?Number(season):null,disc,episodes,barcode:barcode||null,expected_label:label,creator:creator||null,narrator:narrator||null}));
}
$q('enabled').onchange=()=>act(async()=>{let enabled=$q('enabled').checked;await call('/enabled',{method:'PUT',body:JSON.stringify({enabled})});tell(enabled?'Queue enabled. Existing active rips are untouched.':'Queue paused. Manual ripping is available; unconfirmed reservations returned to the stack.')});
$q('add').onsubmit=e=>{e.preventDefault();act(async()=>{let val=id=>$q(id).value.trim();const discs=records(val('title'),val('year'),val('type'),val('season'),val('discs'),val('episodes'),val('barcode'),val('expected'),val('creator'),val('narrator'));await post('/batch',{discs});tell(discs.length+' disc(s) added.');$q('episodes').value='';$q('expected').value='';offset=0;})};
$q('bulkAdd').onclick=()=>act(async()=>{let discs=[];for(const line of $q('bulk').value.trim().split(/\r?\n/).filter(x=>x.trim())){const fields=line.split(line.includes('\t')?'\t':'|').map(x=>x.trim());if(fields[0].toLowerCase()==='title')continue;if(fields.length<5||fields.length>10)throw Error('Each row needs at least five fields');discs.push(...records(...fields));if(discs.length>500)throw Error('Use batches of 500 discs or fewer. Your total stack can be larger.')}if(!discs.length)throw Error('No discs entered');await post('/batch',{discs});tell(discs.length+' discs added.');$q('bulk').value='';offset=0});
$q('prev').onclick=()=>{offset=Math.max(0,offset-limit);load()};$q('next').onclick=()=>{offset+=limit;load()};
load();setInterval(()=>{if(!busy&&!document.hidden)load()},3000);
