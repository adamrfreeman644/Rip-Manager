const assert=require('node:assert/strict');
const fs=require('node:fs'), path=require('node:path'), http=require('node:http');
const {chromium}=require('playwright');
const root=path.join(__dirname,'../app/static');
(async()=>{
 const server=http.createServer((req,res)=>{
  let p=new URL(req.url,'http://localhost').pathname;
  let file=p.startsWith('/static/')?path.join(root,p.slice(8)):path.join(root,'disc-queue.html');
  try{res.setHeader('Content-Type',file.endsWith('.js')?'text/javascript':'text/html');res.end(fs.readFileSync(file))}catch{res.writeHead(404);res.end()}
 });
 await new Promise(r=>server.listen(0,'127.0.0.1',r));let browser;
 try{
  browser=await chromium.launch({headless:true,...(process.env.CHROMIUM_PATH?{executablePath:process.env.CHROMIUM_PATH}:{}),args:['--no-sandbox']});
  for(const viewport of [{width:360,height:720},{width:1280,height:800}]){
   let enabled=false,items=[],requests=[],errors=[];
   const page=await browser.newPage({viewport});
   page.on('pageerror',e=>errors.push(e.message));
   page.on('dialog',d=>d.accept());
   await page.route('**/disc-queue/api**',async route=>{
    const req=route.request(),p=new URL(req.url()).pathname;
    if(req.method()==='GET'){
     if(p.endsWith('/retry-check'))return route.fulfill({json:{label:'PRISON_BREAK_SEASON_3',assignment:items[0].label,job_id:'test',failure:'Failed to open disc · Exit code 11'}});
     const counts={};items.forEach(x=>counts[x.state]=(counts[x.state]||0)+1);
     return route.fulfill({json:{enabled,counts,total:items.length,items}});
    }
    const body=req.postDataJSON();requests.push({p,body});
    if(p.endsWith('/enabled')){enabled=body.enabled;return route.fulfill({json:{enabled}})}
    if(p.endsWith('/batch')){
     body.discs.forEach(d=>items.push({id:items.length+1,media:d,episodes:d.episodes,expected_label:d.expected_label,label:d.title+' · Season '+d.season+' · Disc '+d.disc,state:items.length?'queued':'reserved',node_id:'fixture',drive:items.length?null:'EXTERNAL'}));
     return route.fulfill({json:{ids:items.map(x=>x.id)}});
    }
    if(p.endsWith('/confirm')){items[0].state='ripping';return route.fulfill({json:{ok:true,job_id:'test'}})}
    return route.fulfill({json:{ok:true}});
   });
   await page.goto('http://127.0.0.1:'+server.address().port+'/disc-queue');
   await page.waitForFunction(()=>document.querySelector('#counts').textContent.includes('0 ready'));
   assert.equal(await page.locator('#enabled').isChecked(),false);
   await page.locator('#enabled').check();
   await page.waitForFunction(()=>document.querySelector('#message').textContent.includes('Queue enabled'));
   await page.fill('#title','Prison Break');await page.fill('#year','2005');await page.fill('#season','3');await page.fill('#discs','3-4');
   await page.getByRole('button',{name:'Add to stack'}).click();
   await page.waitForSelector('.queue-item.reserved');
   assert.deepEqual(requests.find(x=>x.p.endsWith('/batch')).body.discs.map(d=>d.disc),[3,4]);
   assert(await page.getByText('Drive Ex · Insert next disc').isVisible());
   await page.getByRole('button',{name:'Confirm & start'}).click();
   await page.waitForFunction(()=>document.querySelector('#message').textContent.includes('Rip started'));
   assert.deepEqual(requests.find(x=>x.p.endsWith('/confirm')).body,{node_id:'fixture',drive:'EXTERNAL',confirmed:true});
   items[0].state='failed';items[0].error='Failed to open disc · Exit code 11';
   await page.reload();await page.waitForSelector('.queue-item.failed');
   assert(await page.getByText('Failed to open disc · Exit code 11').isVisible());
   await page.getByRole('button',{name:'Confirm & retry'}).click();
   await page.waitForFunction(()=>document.querySelector('#message').textContent.includes('Rip retry started'));
   assert.deepEqual(requests.filter(x=>x.p.endsWith('/confirm')).at(-1).body,
      {node_id:'fixture',drive:'EXTERNAL',confirmed:true,retry_failed:true,confirmed_label:'PRISON_BREAK_SEASON_3'});
   await page.getByText('Bulk add multiple series / seasons').click();
   await page.fill('#bulk','House M.D. | 2004 | tv | 1 | 5-6\nPrison Break | 2005 | tv | 4 | 1 | 1–4');
   await page.getByRole('button',{name:'Add rows to queue'}).click();
   await page.waitForFunction(()=>document.querySelector('#message').textContent.includes('3 discs added'));
   assert.equal(items.length,5);assert.equal(items[4].episodes,'1–4');
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Avoid horizontal overflow');
   assert.deepEqual(errors,[]);
   await page.close();
  }
  console.log('Disc queue mobile and desktop browser fixtures passed');
 }finally{if(browser)await browser.close();server.close()}
})().catch(e=>{console.error(e);process.exit(1)});
