/* Navigation appearance and display theme for independent Rip Manager pages.
   Core page scripts continue to own their actions and requests. */
(function(){
 const q=id=>document.getElementById(id),menu=q('mobileNavMenu'),toggle=q('mobileNavToggle'),back=q('mobileNavBackdrop');
 if(!menu||!toggle||!back)return;
 const route=({"/":'dashboard',"/library":'library',"/physical-media":'library',"/mover":'mover',"/downloads":'downloads',"/stats":'stats',"/preferences":'settings',"/disc-queue":'disc-queue',"/local-ai":'local-ai',"/assistant":'assistant',"/static/progress.html":'progress'})[location.pathname];
 menu.querySelectorAll('[data-shell-route]').forEach(a=>{if(a.dataset.shellRoute===route){a.classList.add('current-page');a.setAttribute('aria-current','page')}});
 let epoch=0;
 async function loadQueue(){const id=++epoch;try{const r=await fetch('/disc-queue/api?limit=1',{cache:'no-store'});if(!r.ok)throw Error();const d=await r.json();if(id===epoch)menu.querySelector('[data-shell-route="disc-queue"]').classList.toggle('hidden',d.enabled!==true)}catch(_){if(id===epoch)menu.querySelector('[data-shell-route="disc-queue"]').classList.add('hidden')}}
 function show(open){menu.classList.toggle('hidden',!open);back.classList.toggle('hidden',!open);toggle.textContent=open?'×':'☰';toggle.setAttribute('aria-expanded',String(open));toggle.setAttribute('aria-label',open?'Close menu':'Open menu');if(open)void loadQueue()}
 toggle.addEventListener('click',()=>show(toggle.getAttribute('aria-expanded')!=='true'));back.addEventListener('click',()=>show(false));document.addEventListener('click',e=>{if(!e.target.closest('.mobile-nav-wrap'))show(false)});
 document.addEventListener('keydown',e=>{if(e.key==='Escape'&&toggle.getAttribute('aria-expanded')==='true'){show(false);toggle.focus()}});
 fetch('/api/info',{cache:'no-store'}).then(r=>r.ok?r.json():null).then(d=>{if(d?.version)q('shellVersion').textContent='v'+String(d.version).replace(/^v/,'')}).catch(()=>{});
 fetch('/settings',{cache:'no-store'}).then(r=>r.ok?r.json():null).then(d=>{if(['light','dark','system'].includes(d?.theme)){document.documentElement.dataset.theme=d.theme;try{localStorage.theme=d.theme}catch(_){}}}).catch(()=>{});
})()
