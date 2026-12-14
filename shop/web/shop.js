const $ = selector => document.querySelector(selector);
const paths = {
 search:'M20.5 20.5 16 16 M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0',
 bag:'M4 7h16l1 14H3L4 7Zm4 2V6a4 4 0 0 1 8 0v3',
 heart:'M20.5 5.8a5.6 5.6 0 0 0-8.5.5 5.6 5.6 0 0 0-8.5-.5C-.8 11 5.4 16.6 12 21c6.6-4.4 12.8-10 8.5-15.2Z',
 add:'M5 12h14M12 5v14', minus:'M5 12h14', close:'M6 6l12 12M18 6 6 18',
 arrow:'M4 12h16m-6-6 6 6-6 6', up:'M12 20V4M5 11l7-7 7 7', next:'M9 6l6 6-6 6',
 edit:'M11 4H6a3 3 0 0 0-3 3v11a3 3 0 0 0 3 3h11a3 3 0 0 0 3-3v-5M10 14l.5-4L18 2.5a2.1 2.1 0 0 1 3 3L13.5 13 10 14Z',
 spark:'M10 4C9 10 8 12 2 13c6 1 7 3 8 9 1-6 2-8 8-9-6-1-7-3-8-9ZM19 2v6M16 5h6',
 headset:'M3 15v-3a9 9 0 0 1 18 0v3M3 13a2 2 0 0 1 2-2h2v9H5a2 2 0 0 1-2-2Zm18 0a2 2 0 0 0-2-2h-2v9h2a2 2 0 0 0 2-2Z',
 truck:'M3 17H2V5h12v12H8m6-9h4l4 5v4h-2m-6 0h2M8 18a2 2 0 1 1-4 0 2 2 0 0 1 4 0m12 0a2 2 0 1 1-4 0 2 2 0 0 1 4 0',
 back:'M9 5 3 11l6 6M3 11h12a6 6 0 0 1 6 6v2', box:'M3 7l9-5 9 5v10l-9 5-9-5ZM3 7l9 5 9-5m-9 5v10M7.5 4.5l9 5',
 zap:'M14 2 4 14h7l-1 8 10-12h-7l1-8Z', check:'M5 12l5 5 9-10', compare:'M3 8h17l-4-4m5 12H4l4 4',
 pin:'M19 10c0 5-7 12-7 12S5 15 5 10a7 7 0 1 1 14 0Zm-5 0a2 2 0 1 1-4 0 2 2 0 0 1 4 0'
};
const icon = k => `<svg aria-hidden="true" viewBox="0 0 24 24"><path d="${paths[k]}"/></svg>`;
document.querySelectorAll('[data-icon]').forEach(el=>el.innerHTML=icon(el.dataset.icon));
const escapeHTML = text => String(text).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
let state, page='home', kind='全部', busy=false, orderFilter='全部', timer, activeProduct=null;
const likesKey='soundbay.likes';
let saved=new Set();
function refreshLikes(){
 try{
  const ids=JSON.parse(localStorage.getItem(likesKey)||'[]');
  saved=new Set(state.products.map(p=>p.id).filter(id=>Array.isArray(ids)&&ids.includes(id)));
 }catch{ /* If storage is unavailable, retain this tab's current selection. */ }
}
function sameLikes(ids){
 return Array.isArray(ids)&&ids.length===saved.size&&ids.every(id=>saved.has(id));
}
window.addEventListener('storage',e=>{
 if(!state||(e.key!==likesKey&&e.key!==null))return;
 refreshLikes();renderMain();if(!busy)renderChat();
});
const product = id => state.products.find(p=>p.id===id);
const qty = id => state.cart.find(item=>item.id===id)?.qty||0;
const label = p => p.kind==='音箱' ? '蓝牙音箱' : p.kind+'耳机';
const modal=$('#modal'), input=$('#question'), mobile=matchMedia('(max-width: 940px)');
const image = p => {
 const n=Number(p.id.slice(1))-1;
 return `<div class="photo"><div style="background-position:${n%3*50}% ${Math.floor(n/3)*50}%"></div></div>`;
};
function notify(text) {
 if(modal.open){
  let msg=modal.querySelector('[role="status"]');
  if(!msg){msg=document.createElement('p');msg.setAttribute('role','status');modal.append(msg)}
  msg.textContent=text;msg.scrollIntoView({block:'nearest'});
 }
 clearTimeout(timer); $('#toast').textContent=text; $('#toast').hidden=false;
 timer=setTimeout(()=>$('#toast').hidden=true,2800);
}
function navigate(where) {
 page=where; kind='全部'; orderFilter='全部'; $('#search').value='';
 modal.close(); document.body.classList.remove('chat-open'); renderMain(); window.scrollTo(0,0);
}
const labels={dec:'减少数量',inc:'增加数量',remove:'移出购物车'};
const button=(doWhat,text,id='',cls='')=>{
 const aria=labels[doWhat]?` aria-label="${labels[doWhat]} ${product(id).name}"`:'';
 return `<button class="${cls}" data-do="${doWhat}" data-id="${escapeHTML(id)}"${aria}>${text}</button>`;
};
function heart(p,mini=false){
 const liked=saved.has(p.id);
 return `<button class="heart ic ${liked?'liked':''}" aria-pressed="${liked}" aria-label="${liked?'取消收藏':'收藏'} ${p.name}${mini?'（客服卡片）':''}" data-do="heart" data-id="${p.id}">${icon('heart')}</button>`;
}
function card(p) {
 return `<article class="card">
 <button class="item" data-do="detail" data-id="${p.id}">${image(p)}
 <div class="name">${p.name}</div><div class="sub">${label(p)} · ${p.color}</div>
 <strong class="price"><small>¥</small>${p.price}</strong></button>
 ${heart(p)}
 <button class="quick ic" title="加入购物车" aria-label="加购 ${p.name}" data-do="add" data-id="${p.id}">${icon('add')}</button></article>`;
}
const hero=`<section class="hero">
<div class="eyebrow">AERO MAX<span></span>新品上市</div>
<h1>把世界调小一点</h1><p>自适应降噪 · 60 小时续航 · 云雾蓝</p>
${button('detail','探索新品 '+icon('arrow'),'p4','dark')}</section>`;
function tabs(items,selected,action) {
 return `<div class="tabs">${items.map(k=>button(action,k,k,k===selected?'active':'')).join('')}</div>`;
}
function empty(text) {
 return `<div class="empty">${icon('bag')}<p>${text}</p>${button('home','去逛逛','','primary')}</div>`;
}
function renderMain() {
 $('#count').textContent=state.cart.reduce((n,item)=>n+item.qty,0);
 document.querySelectorAll('nav button').forEach(b=>b.classList.toggle('here',b.dataset.do===page));
 if(page==='orders') return renderOrders();
 const q=$('#search').value.toLowerCase().replace(/\s/g,'');
 const list=state.products.filter(p=>(page==='home'||saved.has(p.id))&&(kind==='全部'||p.kind===kind)&&
  [p.name,p.color,p.desc,label(p),...p.tags].join('').toLowerCase().replace(/\s/g,'').includes(q));
 const title=page==='likes'?'我的收藏':q?'搜索结果':'精选商品';
 const likesBar=page==='likes'&&state.favorites_enabled&&list.length&&kind==='全部'&&!q?
  `<div class="row likes-bar"><span>${icon('heart')}已收藏 ${list.length} 件 · 合计 ¥${list.reduce((n,p)=>n+p.price,0)}</span>
  ${button('review-likes','一起加购','','soft')}</div>`:'';
 $('#main').innerHTML=(!q&&page==='home'?hero:'')+`<div class="section-title"><h2>${title}</h2>
 ${tabs(['全部','头戴式','入耳式','开放式','音箱'],kind,'filter')}</div>`+likesBar+
 (list.length?`<div class="grid">${list.map(card).join('')}</div>`:empty(page==='likes'&&!saved.size?'还没有收藏，点商品上的爱心试试':'没有匹配的商品，换个关键词试试'))+footer();
}
function footer(){
 return `<footer>声屿 · 模拟商城 &nbsp; / &nbsp; 无真实交易 ${button('reset','重置体验')}</footer>`;
}
function renderOrders(){
 const orders=state.orders.filter(o=>orderFilter==='全部'||o.status===orderFilter||(orderFilter==='售后'&&o.status.includes('退货')));
 $('#main').innerHTML=`<div class="section-title"><h2>我的订单</h2>${tabs(['全部','运输中','已签收','售后'],orderFilter,'order-filter')}</div>`+
 (orders.map(o=>`<section class="order"><div class="row"><b>${o.status}</b><span>${o.date} · ${o.id}</span></div>
 ${o.lines.map(l=>line(l, l.receipt?`<span class="done">已退 · ${l.receipt.slice(0,10).toUpperCase()}</span>`:
 l.eligible?button('refund','申请退货',l.line_id,'soft'):o.status!=='运输中'?'<small>已过退货期</small>':'')).join('')}
 <div class="row"><span>${icon('pin')}${escapeHTML(o.place)} · 共 ${o.lines.reduce((n,l)=>n+l.qty,0)} 件</span>
 <b>合计 ¥${o.total}</b>${o.status==='运输中'?button('receive','模拟签收',o.id,'primary'):''}</div></section>`).join('')||empty('这里还没有订单'))+footer();
}
function line(l,tail=''){
 const p=product(l.id);
 return `<div class="line"><button aria-label="查看 ${p.name}" data-do="detail" data-id="${p.id}">${image(p)}</button>
 <div><b>${p.name}</b><p>${p.color} · ¥${p.price} × ${l.qty}</p></div>${tail}</div>`;
}
function dialog(title,content) {
 modal.innerHTML=`<div class="dialog-head"><h2 id="dialog-title">${title}</h2><button class="ic" aria-label="关闭" data-do="dismiss">${icon('close')}</button></div>${content}`;
 if(!modal.open)modal.showModal();
 modal.scrollTop=0;
}
function detail(p) {
 dialog(p.name,`<div class="product-view">${image(p)}<div><div class="row"><b>${label(p)} · ${p.color}</b><strong class="price">¥${p.price}</strong></div>
 <p>${p.desc}</p><div class="specs"><span>${p.battery} h<small>最长续航</small></span><span>${p.weight} g<small>${['开放式','入耳式'].includes(p.kind)?'单耳':'机身'}重量</small></span><span>${p.anc?'支持':'不支持'}<small>主动降噪</small></span></div>
 <div class="actions">${button('ask-product',icon('spark')+' 咨询客服',p.id,'soft')+button('add','加入购物车',p.id,'primary')}</div></div></div>`);
}
function cart(checkout=false) {
 const items=state.cart;
 const total=items.reduce((sum,l)=>sum+product(l.id).price*l.qty,0);
 dialog(checkout?'确认订单':'购物车',!items.length?empty('购物车还是空的'):items.map(l=>line(l,
 checkout?'':`<div class="stepper">${button('dec',icon('minus'),l.id)}<b>${l.qty}</b>${button('inc',icon('add'),l.id)}</div>${button('remove',icon('close'),l.id,'ic')}`)).join('')+
 (checkout?`<div class="place">送到哪里？ <label><input type="radio" name="place" value="学校" checked>学校</label><label><input type="radio" name="place" value="家里">家里</label></div><p>仅演示购物流程，不会扣款或真实发货。</p>`:'')+
 `<div class="row total"><strong>合计 ¥${total}</strong>${checkout?button('place','模拟下单','','primary'):button('checkout','去结算','','primary')}</div>`);
}
function refund(id){
 const order=state.orders.find(o=>o.lines.some(l=>l.line_id===id));
 const item=order?.lines.find(l=>l.line_id===id);
 if(!item?.eligible)return notify('这项订单当前不可退，请查看订单');
 dialog('核对退货商品',line(item)+`<p>${order.date} · 送到${escapeHTML(order.place)}<br>订单 ${order.id}</p>
 <p>将退回以上全部 ${item.qty} 件商品，模拟退款 ¥${item.qty*product(item.id).price}。</p>
 <div class="actions">${button('dismiss','暂不办理','','soft')+button('approve','确认退货',id,'primary')}</div>`);
}
const sample='帮我退之前的耳机，再推荐两款500元以内的降噪耳机';
const welcome=`<div class="intro"><img src="/assets/isle.svg" alt="">
<h2>你好，我是小屿</h2><p>选购、查单、办退货，都可以问我。</p></div>
<div class="suggestions">${[['headset','推荐两款 500 元内的降噪耳机'],['truck','我的快递到哪了？'],['back','我想退之前买的耳机'],['compare','退掉旧耳机，再推荐两款新品']].map(([i,t])=>
 button('suggest',icon(i)+t+icon('next'),t,'suggest')).join('')}</div>`;
function message(m,latest){
 const changed=latest&&m.favorite_ids&&!m.favorite_status&&!sameLikes(m.favorite_ids);
 const ops=latest?m.actions.filter(a=>!(changed&&a.type==='add_favorites')&&(a.type!=='refund'||state.orders.some(o=>o.lines.some(l=>l.line_id===a.id&&l.eligible)))):[];
 const status=changed?'收藏已变化，请重新核对。':m.favorite_status;
 const done=status?.startsWith('已加入购物车');
 const follow=latest&&status?(done?button('cart','查看购物车','','soft'):button('suggest','重新核对收藏','查看我的收藏','soft')):'';
 const cards=m.products.map((id,i)=>{
  const p=product(id);
  const item=button('detail',image(p)+`<span>${p.name}<small>${p.color} · ¥${p.price}</small></span>`+icon('next'),id,'mini');
  return state.favorites_enabled?`<div class="mini-row">${item}${heart(p,true)}</div>`:item;
 }).join('');
 const routeLabel={faq:'常见问题 · 0 次模型调用',lookup:'本地查询 · 0 次模型调用',preference:'偏好确认 · 0 次模型调用',favorites:'我的收藏 · 0 次模型调用'}[m.route];
 const headline=routeLabel||(m.steps.length>1?m.steps.slice(1).map(s=>s.role).join(' + ')+' · 处理过程':'处理过程');
 const filters=Array.isArray(m.filters)&&m.filters.length?
  `<div class="chat-filters"><b>本次筛选</b>${m.filters.map(f=>`<span>${escapeHTML(f)}</span>`).join('')}</div>`:'';
 const steps=`<details><summary>${icon('spark')} ${escapeHTML(headline)} ${icon('next')}</summary>
 ${m.steps.map(s=>`<div><b>${escapeHTML(s.role)}</b> ${s.source==='model'||(!s.source&&state.online&&!s.detail.includes('离线接管'))?'DeepSeek · ':''}${escapeHTML(s.detail)}</div>`).join('')}${filters}</details>`;
 return `<div class="question">${m.focus?'<small>'+escapeHTML(product(m.focus)?.name||'')+'</small>':''}${escapeHTML(m.question)}</div>
 <div class="answer">${steps}<p>${escapeHTML(m.text)}</p>${cards}
 ${status?`<p class="like-status">${done?icon('check'):''}${escapeHTML(status)}</p>`:''}
 ${ops.length||follow?`<div class="actions">${ops.map(a=>button(a.type,escapeHTML(a.label),a.id,a.type==='add_favorites'?'primary':'soft')).join('')}${follow}</div>`:''}</div>`;
}
function renderChat(){
 const feed=$('#messages'), list=state.messages;
 const fallback=list.at(-1)?.steps.some(s=>s.detail.includes('离线接管'));
 $('#mode').textContent=state.online?(fallback?'本轮有离线接管':'DeepSeek'):'本地演示';
 feed.innerHTML=list.length?list.map((m,i)=>message(m,i===list.length-1)).join(''):welcome;
 const last=list.at(-1);
 const tips=last?.text.includes('还是家里')?['学校那副','家里那副']:last?.products.length>=2?['对比这两款','第二款加入购物车']:list.length?['查物流','推荐耳机','我要退货']:['退货期限是几天？','你能做什么？'];
 if(state.favorites_enabled&&saved.size&&!last?.text.includes('还是家里')){
  if(last?.route==='favorites'){
   tips.splice(0,tips.length,'查看我的收藏','查看购物车');
   if(!last.favorite_ids&&last.products.length&&last.products.every(id=>saved.has(id)))tips.unshift('这些都加购');
  }else tips.unshift('查看我的收藏');
 }
 $('#shortcuts').innerHTML=activeProduct?button('remove-focus',escapeHTML(product(activeProduct).name)+' '+icon('close'),'','soft'):tips.map(t=>button('suggest',t,t)).join('');
 feed.scrollTop=feed.scrollHeight;
}
function showChat() {
 document.body.classList.remove('collapsed');document.body.classList.add('chat-open');
 $('#messages').scrollTop=$('#messages').scrollHeight;
}
async function apply(op,data={}){
 if(busy)return false;
 busy=true;
 $('#send').disabled=true;
 try{
  if(state.favorites_enabled&&(op==='chat'||op==='add_favorites')){
   refreshLikes();
   data.favorites=[...saved];
  }
  const response=await fetch('/api/command',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({op,revision:state.revision,...data})});
  const result=await response.json();
  if(!response.ok){
   if(response.status===409){
    modal.close();state=await (await fetch('/api/state')).json();renderMain();
   }
   notify(result.error||'请检查所填写的内容');return false;
  }
  state=result;
  if(op!=='chat')renderMain();
  if(result.notice)notify(result.notice);
  return true;
 }catch{notify('未能连接本机服务，请检查服务状态')}
 finally{busy=false;$('#send').disabled=false;renderChat()}
 return false;
}
async function send(text){
 if(!text.trim()||busy)return;
 showChat();
 const id=activeProduct||'';activeProduct=null;
 input.value='';
 const feed=$('#messages');
 if(!state.messages.length)feed.innerHTML='';
 feed.insertAdjacentHTML('beforeend',`<div class="question">${escapeHTML(text)}</div><p class="working">小屿正在处理…</p>`);
 feed.scrollTop=feed.scrollHeight;
 if(!await apply('chat',{text:text.trim(),id})) {input.value=text;activeProduct=id||null;renderChat()}
}
function confirmReset(reset){
 dialog(reset?'重置体验':'开始新对话',`<p>${reset?'清除本服务共享的模拟订单、购物车、所有会话记录和本浏览器收藏，恢复三笔示例订单。':'清空当前聊天和待确认的建议。已有订单及购物车将保留。'}</p><div class="actions">${button('dismiss','取消','','soft')+button(reset?'reset-yes':'clear-yes','确定','','primary')}</div>`);
}
function about(){
 dialog('关于智能客服',`<p>${state.online?'本次使用 DeepSeek Flash 识别意图，按实际调用计费。请勿输入个人信息。单个角色调用失败时由本地规则接管。':'当前是本地演示，由规则识别常见说法，无需 API 或网络。启动时可选 DeepSeek 模式。'}</p>
 <p>常见问题直接回答，查物流和购物车读取当前记录。复杂请求由主控分配给咨询、购物和售后。购物和咨询可看到候选商品参数。展开每条回复可查看分工。</p>
 <p>展开推荐的处理过程可查看本次筛选条件。想调整颜色，可以说“换成白色”或“颜色不限”。</p>
 ${state.favorites_enabled?'<p>点商品爱心后可以问“查看我的收藏”或“把我喜欢的两件加入购物车”。客服在本地核对收藏，点击确认后每款加 1 件。</p>':''}
 <p>不同浏览器的对话分开保存，模拟订单和购物车共享。</p>
 <p>试着同时退旧耳机、选两款新品。接着说“学校那副”，再说“第二款加入购物车，之前那个继续退”。</p>
 ${button('sample','开始体验','','primary')}`);
}
document.addEventListener('click',async e=>{
 const b=e.target.closest('button[data-do]');if(!b||!state)return;
 const {do:action,id}=b.dataset;
 if(busy&&!['collapse','open-chat','dismiss'].includes(action))return notify('请等当前操作完成');
 switch(action){
 case 'home':case 'orders':case 'likes':return navigate(action);
 case 'filter':kind=id;return renderMain();
 case 'order-filter':orderFilter=id;return renderMain();
 case 'detail':return detail(product(id));
 case 'heart':
  refreshLikes();
  if(saved.has(id))saved.delete(id);else saved.add(id);
  try{localStorage.setItem(likesKey,JSON.stringify([...saved]))}catch{notify('当前浏览器无法保存收藏，仅在此页面有效')}
  renderMain();return renderChat();
 case 'review-likes':activeProduct=null;return send('把我的收藏全部加入购物车');
 case 'add_favorites':return apply('add_favorites',{id});
 case 'checkout':case 'cart':return cart(action==='checkout');
 case 'inc':case 'add':case 'remove':case 'dec':{
  const value=action==='remove'?0:qty(id)+(action==='dec'?-1:1);
  if(value>9)return notify('每款最多可选 9 件');
  if(await apply('cart',{id,qty:value})){
   if(action==='add'){modal.close();notify(product(id).name+' 已加入购物车')}
   else cart();
  }return;
 }
 case 'place':if(await apply('checkout',{place:$('input[name=place]:checked').value}))navigate('orders');return;
 case 'receive':return apply('receive',{id});
 case 'refund':return refund(id);
 case 'approve':
  if(await apply('refund',{id})){modal.close();if(!mobile.matches||!document.body.classList.contains('chat-open'))navigate('orders');else dialog('已登记退货','<p>本次为模拟退货，不涉及真实退款。</p>'+button('orders','查看订单','','primary'))}return;
 case 'dismiss':return modal.close();
 case 'collapse':document.body.classList.remove('chat-open');document.body.classList.add('collapsed');return;
 case 'open-chat':return showChat();
 case 'about':return about();
 case 'sample':modal.close();activeProduct=null;return send(sample);
 case 'suggest':return send(id);
 case 'ask-product':modal.close();activeProduct=id;return send('这款商品的参数怎么样？');
 case 'remove-focus':activeProduct=null;return renderChat();
 case 'clear':case 'reset':return confirmReset(action==='reset');
 case 'clear-yes':case 'reset-yes':{
  const reset=action==='reset-yes';
  if(await apply(reset?'reset':'clear')){
   modal.close();input.value='';activeProduct=null;
   if(reset){saved.clear();localStorage.removeItem(likesKey);navigate('home');renderChat()}
  }return;
 }
 }
});
modal.addEventListener('click',e=>{
 const r=modal.getBoundingClientRect();
 if(e.target===modal&&(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom))modal.close();
});
$('#ask').onsubmit=e=>{e.preventDefault();send(input.value)};
input.addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();send(input.value)}});
$('#search').oninput=()=>{if(!state)return;page='home';kind='全部';renderMain();window.scrollTo(0,0)};
async function init(){
 try{
  const r=await fetch('/api/state');if(!r.ok)throw Error();state=await r.json();refreshLikes();renderMain();renderChat();
 }catch{ $('#main').innerHTML='<p>商城未能加载，请启动本机服务后刷新页面。</p>' }
}
init();
