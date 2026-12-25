/* Parley's screens in French, Thai, Greek, Arabic and Chinese (roadmap item 57.7).
   The page is written in English; when a person chooses another language, the text of the page is translated as
   it is drawn, from a catalogue per language (/i18n/<code>.json: English text → translation, with {0}, {1}… for
   the parts that vary). Data is never translated: message payloads, code, values in fields, anything marked
   translate="no" or class mono stays as it is. Arabic turns the page right to left. */
(function(){
  const SKIP = new Set(["SCRIPT","STYLE","PRE","CODE","TEXTAREA","INPUT","SELECT_NO"]);
  // Every node remembers the English it was drawn with, so switching from one language to another (or back to
  // English) always translates from the English, never from the language shown before.
  const I = window.PARLEY_I18N = {lang:"en", dict:null, pats:[], rec:new WeakMap()};
  function esc(s){ return s.replace(/[.*+?^${}()|[\]\\]/g,"\\$&"); }
  function compile(dict){
    const pats=[];
    for(const k in dict){ if(k.indexOf("{0}")<0) continue;
      const parts=k.split(/\{(\d+)\}/); let rx="^", order=[];
      for(let i=0;i<parts.length;i++){ if(i%2) { rx+="(.+?)"; order.push(+parts[i]); } else rx+=esc(parts[i]); }
      pats.push({rx:new RegExp(rx+"$"), order, out:dict[k], lit:parts.filter((_,i)=>i%2===0).join("").length}); }
    return pats.sort((a,b)=>b.lit-a.lit);
  }
  function tr(s){
    if(!I.dict || !s) return s;
    const lead=s.match(/^\s*/)[0], trail=s.match(/\s*$/)[0], core=s.trim();
    if(!core || !/[A-Za-z]{2}/.test(core)) return s;
    let t=I.dict[core];
    if(t===undefined){ const n=core.replace(/\s+/g," "); t=I.dict[n];
      if(t===undefined) for(const p of I.pats){ const m=n.match(p.rx); if(m){ t=p.out.replace(/\{(\d+)\}/g,(_,i)=>{ const j=p.order.indexOf(+i); return j>=0?m[j+1]:""; }); break; } } }
    if(t===undefined){   // "+ New", "Partners…", "Needs my action (3)", "No failures in this period. 🎉", "Done ✓"
      const m=core.match(/^([+•→←·*\-–\s]*)(.*?)((?:\s*\(\d+\))?[\s:…✓✔🎉!]*)$/u);
      if(m && (m[1]||m[3]) && m[2]){ const u=I.dict[m[2]]; if(u!==undefined) t=m[1]+u+m[3]; } }
    return t===undefined ? s : lead+t+trail;
  }
  function blocked(el){
    for(let e=el; e && e!==document.body; e=e.parentElement){
      if(SKIP.has(e.tagName) || e.getAttribute && (e.getAttribute("translate")==="no" || e.classList.contains("mono") || e.isContentEditable)) return true; }
    return false;
  }
  function walk(root){
    if(!root) return;
    if(root.nodeType===3){ text(root); return; }
    if(root.nodeType!==1 || blocked(root)) return;
    attrs(root);
    const w=document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT|NodeFilter.SHOW_TEXT, {acceptNode(n){
      if(n.nodeType===1) return (SKIP.has(n.tagName)||n.getAttribute("translate")==="no"||n.classList.contains("mono"))?NodeFilter.FILTER_REJECT:NodeFilter.FILTER_ACCEPT;
      return NodeFilter.FILTER_ACCEPT; }});
    let n; while((n=w.nextNode())){ if(n.nodeType===3) text(n); else attrs(n); }
  }
  // One value of a node (its text, or an attribute): the English it came with, what is shown, and in which language.
  function redo(key, holder, v, set){
    if(!v) return;
    let m=I.rec.get(holder); if(!m){ m={}; I.rec.set(holder,m); }
    const r=m[key];
    if(r && r.shown===v && r.lang===I.lang) return;              // already in this language
    const src=(r && r.shown===v) ? r.src : v;                    // ours: translate from its English; else new English
    const t=I.dict ? tr(src) : src;
    if(t!==v) set(t);
    m[key]={src, shown:t, lang:I.lang};
  }
  function text(n){
    if(n.parentElement && blocked(n.parentElement)) return;
    redo("#text", n, n.nodeValue, t=>{ n.nodeValue=t; });
  }
  function attrs(el){
    if(!el.getAttribute) return;
    for(const a of ["placeholder","title","aria-label","alt"]) redo(a, el, el.getAttribute(a), t=>el.setAttribute(a,t));
    if(el.tagName==="INPUT" && (el.type==="button"||el.type==="submit")) redo("value", el, el.value, t=>{ el.value=t; });
  }
  let queued=[];
  const mo=new MutationObserver(ms=>{ for(const m of ms){ if(m.type==="characterData") queued.push(m.target); else if(m.type==="attributes") queued.push(m.target); else m.addedNodes.forEach(x=>queued.push(x)); }
    if(queued.length===1||queued.length%200===1) requestAnimationFrame(flush); });
  function flush(){ const q=queued; queued=[]; q.forEach(walk); }
  I.tr = tr;
  I.apply = async function(lang){
    lang = lang || "en";
    I.lang = lang;
    document.documentElement.lang = lang;
    document.documentElement.dir = lang==="ar" ? "rtl" : "ltr";
    document.documentElement.classList.toggle("rtl", lang==="ar");
    try{ localStorage.setItem("parley-lang", lang); }catch(e){}
    let dict=null;
    if(lang!=="en"){
      try{ const r=await fetch("/i18n/"+encodeURIComponent(lang)+".json"); if(r.ok) dict=await r.json(); }catch(e){}
      if(!dict){ console.warn("Parley: no screen catalogue for", lang); }
    }
    if(I.lang!==lang) return;                                      // another choice was made meanwhile
    I.dict=dict; I.pats=dict?compile(dict):[];
    walk(document.body);                                           // English again when there is no catalogue
    if(!I.watching){ I.watching=true;
      mo.observe(document.body,{childList:true,subtree:true,characterData:true,attributes:true,attributeFilter:["placeholder","title","aria-label","alt"]});
      const oc=window.confirm, oa=window.alert, op=window.prompt;
      window.confirm=m=>oc.call(window,tr(String(m))); window.alert=m=>oa.call(window,tr(String(m)));
      window.prompt=(m,d)=>op.call(window,tr(String(m)),d); }
  };
  I.stored = function(){ try{ return localStorage.getItem("parley-lang")||"en"; }catch(e){ return "en"; } };
})();
