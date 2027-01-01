const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),http=require('node:http');
const {chromium}=require('playwright');
const root=path.join(__dirname,'../app/static');
(async()=>{
 const server=http.createServer((req,res)=>{
   const p=new URL(req.url,'http://localhost').pathname;
   const file=p.startsWith('/static/')?path.join(root,p.slice(8)):path.join(root,'index.html');
   try{res.setHeader('Content-Type',file.endsWith('.js')?'text/javascript':file.endsWith('.css')?'text/css':'text/html');res.end(fs.readFileSync(file))}
   catch{res.writeHead(404);res.end()}
 });
 await new Promise(r=>server.listen(0,'127.0.0.1',r));let browser;
 const media={title:'Current failed disc',year:2005,season:3,disc:3,media_type:'tv'};
 const next={title:'Different next disc',year:2005,season:3,disc:4,media_type:'tv'};
 const failed={id:1,state:'failed',label:'Current failed disc · Season 3 · Disc 3',node_id:'fixture',drive:'A',media,error:'Failed to open disc · Exit code 11'};
 const reserved={id:2,state:'reserved',label:'Different next disc · Season 3 · Disc 4',node_id:'fixture',drive:'B',media:next};
 const drive=(name,extra)=>({name,node_id:'fixture',node_name:'Test node',node_online:true,exists:true,device:'/dev/sr0',...extra});
 const settings={theme:'dark',dashboard_columns:1,dashboard_rows:3,dashboard_tiles:[],drive_preferences:{},nodes:[{id:'fixture',name:'Test node',enabled:true}]};
 try{
  browser=await chromium.launch({headless:true,...(process.env.CHROMIUM_PATH?{executablePath:process.env.CHROMIUM_PATH}:{}),args:['--no-sandbox']});
  for(const viewport of [{width:360,height:740},{width:1280,height:800}]){
   const page=await browser.newPage({viewport}),errors=[],requests=[];
   page.on('pageerror',e=>errors.push(e.message));
   const drives=[drive('A',{tray:'disc',media:{present:true,label:'PRISON_BREAK_SEASON_3'},queue_pending:failed}),
     drive('B',{tray:'open',media:{present:false},queue_pending:reserved}),
     drive('EXTERNAL',{tray:'disc',active_job:{id:'active',state:'ripping',title:'Active rip',progress:20}})];
   const jobs=[{node_id:'fixture',node_job_id:'old',drive:'A',state:'failed',title:media.title,year:2005,season:3,disc:3,media_type:'tv',last_message:'Failed to open disc'},
     {node_id:'fixture',node_job_id:'complete',drive:'B',state:'complete',title:'Previous finished disc'},
     {node_id:'fixture',node_job_id:'active',drive:'EXTERNAL',state:'ripping',title:'Active rip',progress:20}];
   await page.route('**/*',async route=>{
    const req=route.request(),p=new URL(req.url()).pathname;
    if(p.startsWith('/static/')||p==='/')return route.continue();
    requests.push({p,method:req.method(),body:req.postDataJSON()});
    let data=[];
    if(p==='/auth/status')data={authenticated:true};
    else if(p==='/api/info')data={version:'fixture'};
    else if(p==='/settings')data=settings;
    else if(p==='/overview')data={nodes:[],settings};
    else if(p==='/drives')data=drives;
    else if(p==='/jobs')data=jobs;
    else if(p.endsWith('/retry-check'))data={assignment:failed.label,label:'PRISON_BREAK_SEASON_3',job_id:'old',failure:failed.error};
    else if(p.endsWith('/confirm'))data={ok:true,job_id:'new'};
    return route.fulfill({json:data});
   });
   await page.goto('http://127.0.0.1:'+server.address().port+'/');
   await page.waitForSelector('button[data-queue-index]');
   assert.equal(await page.locator('button.drive').count(),3);
   assert.equal(await page.getByRole('button',{name:'NEXT DISC IN QUEUE'}).count(),1);
   assert.equal(await page.getByRole('button',{name:'RETRY QUEUED DISC'}).count(),1);
   assert.equal(await page.locator('button.drive button').count(),0,'queue button must be independent, not nested');
   async function assertSheet(type){
    const geometry=await page.locator('#genericModal .modal').evaluate(el=>{const r=el.getBoundingClientRect(); return {bottom:r.bottom,top:r.top,right:r.right,left:r.left,width:r.width,height:r.height,h:innerHeight,w:innerWidth,scroll:el.scrollWidth,client:el.clientWidth,sheet:el.parentElement.dataset.sheet}});
    assert.equal(geometry.sheet,type);
    if(viewport.width===360)assert(Math.abs(geometry.bottom-geometry.h)<3,'phone popup must sit at the bottom edge');
    else {assert(geometry.width<=480,'desktop popup is compact');assert(Math.abs((geometry.top+geometry.bottom)/2-geometry.h/2)<4,'desktop popup is centred');}
    assert(geometry.left>=-1&&geometry.right<=geometry.w+1&&geometry.scroll<=geometry.client+1,'sheet does not horizontally overflow');
   }
   let visible=await page.locator('button[data-queue-index]').evaluateAll(es=>es.every(e=>{let r=e.getBoundingClientRect();return r.bottom<=innerHeight&&r.right<=innerWidth&&r.height>=30}));
   assert(visible,'separate buttons must remain accessible on phone');
   await page.locator('button.drive[data-index="1"]').click();
   await page.waitForSelector('#genericModal:not(.hidden)');
   await assertSheet('drive');
   assert.equal(await page.locator('.sheet-details').evaluate(e=>e.open),false,'technical details are collapsed');
   assert(await page.locator('.sheet-title').isVisible());
   const actual=await page.locator('#genericModalBody').innerText();
   assert(!actual.includes('Different next disc'),'current drive popup must not reveal next assignment');
   assert(!actual.includes('Estimated total'),'irrelevant active timing omitted');
   await page.locator('.sheet-details summary').click();
   assert(await page.locator('.sheet-details').evaluate(e=>e.open));
   await page.locator('[data-drive-action="close"]').click();
   await page.getByRole('button',{name:'NEXT DISC IN QUEUE'}).click();
   await assertSheet('queue');
   assert(await page.locator('#queueStart').evaluate(e=>e.getBoundingClientRect().height>=54));
   assert(await page.locator('#genericModalBody').getByText('Different next disc · Season 3 · Disc 4').isVisible());
   await page.locator('#queueClose').click();
   await page.locator('button.drive[data-index="2"]').click();
   await assertSheet('drive');
   assert.equal(await page.locator('.sheet-title').innerText(),'Active rip');
   assert(await page.locator('#genericModal .rip-progress-stack').isVisible());
   assert(await page.locator('[data-drive-action="cancel"]').isVisible());
   await page.locator('.sheet-details summary').click();
   await page.evaluate(()=>refresh());
   assert(await page.locator('.sheet-details').evaluate(e=>e.open),'live refresh retains opened details');
   drives[2].active_job=null;
   jobs[2].state='complete';
   await page.evaluate(()=>refresh());
   assert.equal(await page.locator('.sheet-status').innerText(),'Complete','open sheet follows a completed rip');
   assert.equal(await page.locator('[data-drive-action="cancel"]').count(),0);
   assert(await page.locator('[data-drive-action="intake"]').isVisible());
   await page.locator('[data-drive-action="close"]').click();
   await page.locator('button.drive[data-index="0"]').click();
   assert(await page.locator('#genericModalBody').getByText('Failed to open disc').isVisible());
   assert.equal(await page.locator('[data-drive-action="retry"]').count(),0,'queue retry must not bypass queue confirmation');
   await page.locator('[data-drive-action="close"]').click();
   await page.getByRole('button',{name:'RETRY QUEUED DISC'}).click();
   await assertSheet('queue');
   await page.evaluate(()=>refresh());
   assert(await page.locator('#queueStart').isVisible(),'refresh cannot replace queue confirmation with a current-drive sheet');
   assert.equal(await page.locator('.sheet-attention').innerText(),'Failed to open disc · Exit code 11');
   await page.evaluate(()=>{window.confirmAction=async message=>{window.__retryConfirm=message;return true}});
   await page.locator('#queueStart').click();
   await page.waitForFunction(()=>window.__retryConfirm?.includes('PRISON_BREAK_SEASON_3'));
   await page.waitForFunction(()=>document.querySelector('#genericModal').classList.contains('hidden'));
   const retry=requests.find(x=>x.p.endsWith('/confirm'));
   assert.deepEqual(retry.body,{node_id:'fixture',drive:'A',confirmed:true,retry_failed:true,confirmed_label:'PRISON_BREAK_SEASON_3'});
   drives[1].queue_pending=null;
   await page.evaluate(()=>refresh());
   await page.locator('button.drive[data-index="1"]').click();
   assert(await page.locator('#intakeModal').isVisible(),'manual idle shortcut still opens original scan popup');
   assert(await page.locator('#genericModal').evaluate(e=>e.classList.contains('hidden')));
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'avoid horizontal overflow');
   assert.deepEqual(errors,[]);
   await page.close();
  }
  console.log('Dashboard current-disc and separate queue controls passed phone and desktop browser fixtures');
 }finally{if(browser)await browser.close();server.close()}
})().catch(e=>{console.error(e);process.exit(1)});
