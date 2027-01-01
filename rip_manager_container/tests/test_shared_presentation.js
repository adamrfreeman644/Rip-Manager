const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path');
const read = name => fs.readFileSync(path.join(__dirname,'../app/static',name),'utf8');
const routes=['dashboard','progress','library','disc-queue','mover','local-ai','downloads','assistant','stats','settings'];
for(const name of ['index.html','progress.html','disc-queue.html','assistant.html','local-ai.html']){
 const html=read(name);
 assert.match(html,/rip-shell\.css/);
 assert.match(html,/class="v02-header"/);
 assert.match(html,/data-nav-group="workflow"/);
 assert.match(html,/data-nav-group="tools"/);
 for(const route of routes)assert.ok(html.includes((name==='index.html'?'data-mobile-action':'data-shell-route')+'="'+route+'"'),name+' missing '+route);
 assert.equal([...html.matchAll(/id="mobileNavMenu"/g)].length,1);
 if(name!=='index.html')assert.match(html,/rip-shell\.js/);
}
for(const [file,ids] of Object.entries({'disc-queue.html':['add','bulkAdd','prev','next'],'assistant.html':['composer','send','confirm','cancel','save-model','save-discord'],'local-ai.html':['save','test','episode-load','episode-preview','episode-publish','tv-preview','tv-publish','tmdb-save'],'progress.html':['stages','search','refresh','status']})){
 const html=read(file);for(const id of ids)assert.ok(html.includes('id="'+id+'"'),file+' missing '+id);
}
assert.match(read('index.html'),/class="hidden" type="button" data-mobile-action="disc-queue"/);
assert.match(read('rip-shell.js'),/d\.enabled!==true/);
assert.ok(!/method\s*:\s*['"](?:POST|PUT|DELETE|PATCH)/.test(read('rip-shell.js')));
console.log('Shared presentation and navigation contract passed.');
