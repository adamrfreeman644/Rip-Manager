(function(root){
'use strict';
const stages=[
 ['queued','Queued','Discs waiting in the optional stack','/disc-queue'],
 ['assigned','Ready to rip','Details loaded or awaiting the disc','/'],
 ['ripping','Ripping','Reading the disc','/'],
 ['verifying','Verifying','Checking the rip files','/'],
 ['waiting','Waiting to move','Rip finished; waiting for transfer','/mover'],
 ['moving','Moving to array','Copying, checking or publishing files','/mover'],
 ['naming','Naming & organising','Verified files awaiting AI or episode review','/local-ai'],
 ['attention','Needs attention','A rip, transfer or review needs help','/mover'],
 ['finished','Finished','Verified transfer or independently confirmed library coverage','/mover'],
 ['skipped','Skipped','Removed from the active disc queue','/disc-queue']
];
const text=v=>String(v??'').trim();
const clean=v=>text(v).toLowerCase().replace(/^the\s+/,'').replace(/\s+/g,' ');
const time=r=>Number(r.started_at||r.created_at||r.updated_at||0);
function metadata(r){const d=text(r.destination_dir);const s=d.match(/\/Season\s+(\d+)(?:\/|$)/i),n=d.match(/\/(?:Disk|Disc)\s+(\d+)(?:\/|$)/i);return {...r,season:r.season??(s?Number(s[1]):null),disc:r.disc??(n?Number(n[1]):null)}}
function key(r){return JSON.stringify([clean(r.title)||('unknown:'+text(r.manager_job_id||r.id)),r.year??'',r.media_type??'',r.season??'',r.disc??''])}
function label(r){return (text(r.title)||text(r.display_title)||'Unknown disc')+(r.year?' ('+r.year+')':'')+(r.season!=null?' · Season '+r.season:'')+(r.disc!=null?' · Disc '+r.disc:'')}
function display(r,stage,detail){return {stage,title:label(r),detail,drive:r.drive&&r.drive!=='INTAKE'&&r.drive!=='RECOVERY'?String(r.drive):'',time:time(r)}}
function fromJob(j,t){
 const s=text(j.state).toLowerCase(),ts=text(t?.state).toLowerCase(),as=text(t?.ai_state).toLowerCase(),err=text(t?.error),ae=text(t?.ai_error);
 if(s==='verifying')return display(j,'verifying','Checking rip files');
 if(['starting','ripping','cancelling'].includes(s))return display(j,'ripping',s==='ripping'?'Rip in progress':s);
 if(t){
   if(['queued'].includes(ts))return display(j,'waiting',err||'Waiting for mover');
   if(['copying','verifying','publishing'].includes(ts))return display(j,'moving',ts+' · '+(t.files_copied??0)+'/'+(t.files_total??0)+' files');
   if(['failed','cancelled'].includes(ts))return display(j,'attention',err||'Transfer '+ts);
   if(ts==='complete'){
     if(as==='needs_attention')return display(j,'attention',ae||err||'AI review needs attention');
     if(['queued','analysing'].includes(as))return display(j,'naming',as==='queued'?'Waiting for AI organisation':'AI analysis in progress');
     if(err&&/episode|held in intake\/review|naming|publication interrupted/i.test(err))return display(j,'naming',err);
     if(err)return display(j,'attention',err);
     return display(j,'finished','Transfer verified · '+(t.files_copied??0)+' files');
   }
 }
 if(s==='complete'){
   // A local coverage audit is separate from rip and mover verification.
   const audit=j.verification?.library_audit;
   if(audit?.source==='local-library-audit'&&audit.checked_at&&typeof audit.detail==='string'){
     const stagesByStatus={library_present:'finished',stored_unorganised:'naming',missing_or_partial:'attention',source_waiting:'waiting'};
     const stage=stagesByStatus[audit.status];
     if(stage)return display(j,stage,audit.detail);
   }
   return display(j,'waiting','Rip complete; no verified mover record yet');
 }
 return display(j,'attention',text(j.last_message)||'Rip '+(s||'status unknown'));
}
function classify(jobs,transfers,pending,queue){
 const map=new Map(), tm=new Map(), jm=new Map(jobs.map(j=>[j.manager_job_id,j]));
 for(const t of transfers){const old=tm.get(t.manager_job_id);if(!old||Number(t.id)>Number(old.id))tm.set(t.manager_job_id,t)}
 const real=r=>r.node_id!=='simulator'&&!String(r.node_id??'').toLowerCase().includes('simulator');
 const put=(r,value,rank)=>{const k=key(r),old=map.get(k);if(!old||rank>old.rank||rank===old.rank&&value.time>=old.time)map.set(k,{...value,rank})};
 for(const j0 of jobs){if(!real(j0))continue;const j=metadata(j0),t=tm.get(j.manager_job_id);put(j,fromJob(j,t),2)}
 for(const t of tm.values()){if(jm.has(t.manager_job_id)||!real(t))continue;const j=metadata(t);put(j,fromJob({...j,state:'complete'},t),2)}
 for(const p0 of pending){if(!real(p0))continue;const p=metadata(p0);put(p,display(p,p.exhausted?'attention':'assigned',p.last_error||'Waiting for disc'),3)}
 for(const q of queue){const r=metadata({...q,...q.media});if(!real(r))continue;const st=q.state,stage=st==='queued'?'queued':st==='loaded'?'assigned':st==='skipped'?'skipped':['failed','attention'].includes(st)?'attention':st==='complete'?'waiting':'assigned';const detail=st==='loaded'?'Details loaded into form; rip not confirmed':st==='queued'?'Waiting in disc queue':st==='complete'?'Previous queue completion; verify actual rip':st==='skipped'?'Skipped in queue':text(q.error)||'Previous queue status: '+st;
 // Actual rip records override old queue entries, but a newly re-queued item
 // remains visible when it was deliberately queued after the last attempt.
 const old=map.get(key(r));if(!old||st==='queued'&&old.stage==='attention'&&Number(q.updated_at||0)>old.time)put(r,display(r,stage,detail),old?4:1)
 }
 const out=Object.fromEntries(stages.map(s=>[s[0],[]]));
 for(const row of map.values())out[row.stage].push(row);
 for(const list of Object.values(out))list.sort((a,b)=>b.time-a.time||a.title.localeCompare(b.title));
 return out
}
const api={stages,classify};
if(typeof module!=='undefined')module.exports=api;else root.progressView=api;
})(typeof window==='undefined'?globalThis:window);
