/* FP256: Spotify-style now-playing bar on other Kaivor pages.
   Reads the light snapshot Encore writes (no audio/feed URLs).
   Audio cannot survive a full page navigation, so this bar is
   paused presence: tap it to return to Encore, where the same
   bar resumes playback. Close clears the snapshot. */
(function(){
 var b=null;try{b=JSON.parse(localStorage.getItem('pod_now_bar'))}catch(e){}
 if(!b||!b.key||!b.title)return;
 if(Date.now()-(b.at||0)>7*24*3600*1000)return;
 var fmt=function(s){s=Math.max(0,Math.floor(s||0));var h=Math.floor(s/3600),m=Math.floor(s%3600/60),x=s%60;
  return (h?h+':'+String(m).padStart(2,'0'):m)+':'+String(x).padStart(2,'0')};
 var esc=function(t){var d=document.createElement('div');d.textContent=t||'';return d.innerHTML};
 var pct=b.duration>0?Math.min(100,(b.position||0)/b.duration*100):0;
 var bar=document.createElement('div');
 bar.setAttribute('role','region');bar.setAttribute('aria-label','Podcast paused');
 bar.style.cssText='position:fixed;left:10px;right:10px;bottom:calc(76px + env(safe-area-inset-bottom));z-index:1001;background:rgba(24,24,30,.98);border:1px solid #33333d;border-radius:18px;padding:8px 10px;display:flex;gap:10px;align-items:center;box-shadow:0 8px 28px rgba(0,0,0,.5);color:#fff;font-family:system-ui,sans-serif;overflow:hidden;cursor:pointer';
 bar.innerHTML=(b.artwork?'<img src="'+esc(b.artwork.replace(/^http:\/\//,'https://'))+'" alt="" referrerpolicy="no-referrer" style="width:46px;height:46px;border-radius:12px;object-fit:cover;background:#1f1f26;flex-shrink:0">':'')
  +'<div style="flex:1;min-width:0"><b style="display:block;font-size:.84rem;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">'+esc(b.title)+'</b>'
  +'<span style="color:#a1a1aa;font-size:.72rem">'+esc(b.show_title||'')+' \u00b7 '+fmt(b.position)+' \u00b7 paused in Encore</span></div>'
  +'<span aria-hidden="true" style="height:44px;min-width:48px;border-radius:999px;background:#fff;color:#000;font-weight:800;display:grid;place-items:center">\u25b6</span>'
  +'<button aria-label="Dismiss podcast bar" style="height:44px;min-width:44px;border-radius:999px;border:none;background:none;color:#a1a1aa;font-size:1rem;cursor:pointer">\u2715</button>'
  +'<div style="position:absolute;left:0;right:0;bottom:0;height:3px;background:rgba(255,255,255,.18)"><i style="display:block;height:100%;background:#fff;width:'+pct+'%"></i></div>';
 bar.addEventListener('click',function(e){
  if(e.target.closest('button')){try{localStorage.removeItem('pod_now_bar')}catch(err){}
   bar.remove();document.body.style.paddingBottom='';return}
  location.href='/media?podcasts=1'});
 document.body.appendChild(bar);
 var cur=parseInt(getComputedStyle(document.body).paddingBottom)||0;
 if(cur<150)document.body.style.paddingBottom='150px';
})();
