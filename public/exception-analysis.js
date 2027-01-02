'use strict';
// 保存表の描画中だけ有効な条件と職員対応を保持し、診断はボタンを押したときだけ実行する。
const ExceptionAnalysis=(()=>{
 const cache=new Map();
 function context(){
  const {p,map}=inputData(),s=schedule();
  const people=Object.fromEntries(data.staff.map(st=>[st.id,st.name]));
  if(s.nightGapSpacing===false)delete p.nightGapSpacing;
  const ids=new Map(Object.entries(map).map(([remote,local])=>[local,remote]));
  return {p,map,ids,people,rows:toRemote(s.assignments,map),manual:manualEntries(),paid:s.paidLeave||{}};
 }
 function controls(ctx,e){
  const root=el('div',undefined,'inspection screen-only'),output=el('div',undefined,'inspection-output');
  const actions=el('div',undefined,'inspection-actions');
  output.setAttribute('aria-live','polite');
  const {p,map,people,rows}=ctx;
  const issue={code:e.code,staff:e.staff??undefined,day:e.day??undefined,time:e.time??undefined};
  const who=sid=>people[map[sid]]||'職員';
  function explain(text){
   // 有給の区別や職員名は、この表を開いた端末内だけで補う。
   return text.replace(/【(s\d+)】の(\d+月\d+日)の希望休/g,(match,id,label)=>{
    const paid=ctx.paid[map[id]]||[];
    return paid.some(day=>{
     const dt=dateAt(day,p.year,p.month);
     return label===dt.getUTCMonth()+1+'月'+dt.getUTCDate()+'日';
    })?match.replace('希望休','有給の希望'):match;
   }).replace(/【(s\d+)】/g,(_,id)=>who(id));
  }
  let running=null;
  const start=button('詳しく調べる',()=>{},'secondary');
  const stop=button('中止',()=>{
   running?.abort();
   running=null;
   message('調査を中止しました。表と設定は変わりません。');
   actions.replaceChildren(start,close);
  },'plain');
  const more=button('2つの条件を組み合わせて調べる（最大60秒）',()=>{},'secondary');
  const close=button('詳細を閉じる',()=>{
   output.replaceChildren();
   actions.replaceChildren(start);
   start.focus();
  },'plain');
  function message(text){
   const status=el('p',text,'small');
   output.append(status);
   return status;
  }
  function render(result){
   for(const text of result.notes)message(explain(text));
   if(result.trials.length){
    const details=el('details');
    details.open=result.trials.length<=3;
    details.append(el('summary','試した条件と結果（'+result.trials.length+'件）'));
    for(const t of result.trials)details.append(el('p',explain(t.label)+' … '+
      (t.outcome==='INFEASIBLE'?'今回の調査条件では両立しません':'時間内に確認できませんでした'),'small'));
    output.append(details);
   }
   for(const option of result.options){
    const card=el('div',undefined,'inspection-option');
    card.append(el('strong','全員の勤務を検査済みの案'),el('p',explain(option.label)+(option.label==='今の条件のまま'?'':'場合')));
    const list=el(option.changes.length>4?'details':'div');
    if(option.changes.length>4)list.append(el('summary','変更する勤務 '+option.changes.length+'マス'));
    for(const c of option.changes){
     const dt=dateAt(c.day,p.year,p.month);
     list.append(el('p',`${dt.getUTCMonth()+1}月${dt.getUTCDate()}日　${who(c.staff)}　${LONG[c.before]} → ${LONG[c.after]}`,'small'));
    }
    card.append(list);
    if(option.effects.length){
     const effects=el(option.effects.length>6?'details':'div');
     if(option.effects.length>6){
      for(const effect of option.effects.filter(t=>t.startsWith('残業合計')||t.startsWith('人数超過')))card.append(el('p',effect,'small'));
      effects.append(el('summary','ほかへの影響を表示'));
     }
     for(const effect of option.effects){
      if(option.effects.length>6&&(effect.startsWith('残業合計')||effect.startsWith('人数超過')))continue;
      effects.append(el('p',explain(effect),'small'));
     }
     card.append(effects);
    }
    output.append(card);
   }
  }
  async function run(extra){
   if(state.busy||running)return;
   if(!extra)output.replaceChildren();
   if(ctx.manual.length){
    for(const {st,day,shift} of ctx.manual){
     if(e.code==='manual'&&(ctx.ids.get(st.id)!==e.staff||day!==e.day))continue;
     const rule=shift==='overtime'?'残業不可':shift==='night'?(st.nightShiftType==='none'?'夜勤不可':'夜勤の曜日制限'):DAYTYPE[st.dayShiftType];
     const dt=dateAt(day,p.year,p.month);
     message(`${st.name}は「${rule}」ですが、${dt.getUTCMonth()+1}月${dt.getUTCDate()}日に手直しで${LONG[shift]}が指定されています。`);
    }
    message('手直しの例外は自動調整に引き継げません。該当する勤務を戻すと、組み替えを調べられます。');
    actions.replaceChildren(close);
    return;
   }
   const body={action:'inspect',input:p,assignments:rows,issue};
   const key=JSON.stringify([map,body,extra]);
   const finish=expand=>actions.replaceChildren(...(expand?[more,close]:[close]));
   const scope='全員の勤務を対象に、人数不足をなくし、ほかの勤務条件の例外は職員・種類ごとの元の件数以内に抑えます。残業回数は確定分を除き再配分できます。';
   if(cache.has(key)){
    const completed=cache.get(key);
    for(const part of completed.parts){
     if(part.scope)message(scope);
     render(part);
    }
    message(completed.summary);
    finish(completed.expand);
    return;
   }
   const ctrl=new AbortController();
   running=ctrl;
   actions.replaceChildren(stop);
   const parts=[];
   let pending,found=0,expand=false,limited=false,done=false;
   try{
    for(const stage of extra?['pairs']:['quick','search']){
     const end=Date.now()+({quick:5,search:30,pairs:60}[stage])*1000;
     let cursor=0,again=false;
     if(stage!=='quick')message(scope);
     do{
      if(root.isConnected===false||ctrl.signal.aborted)return;
      if(state.busy)throw Error('表の計算中のため調査を中止しました。');
      pending=message(({quick:'関係する勤務と設定を確認中…',search:'全員の勤務を確認中（最大30秒）…',pairs:'2条件ずつ確認中（最大60秒）…'})[stage]);
      const r=await api({...body,stage,cursor},15000,ctrl);
      if(ctrl.signal.aborted||root.isConnected===false)return;
      pending.remove?.();
      pending.textContent='';
      if(r.status!=='INSPECTED')throw Error('この表の条件では調査できませんでした。表を再確認してください。');
      parts.push({...r,scope:stage!=='quick'&&!cursor});
      render(r);
      found+=r.options.length;
      done=!!r.done;
      expand=!!r.more;
      if(stage==='quick'&&!r.more)break;
      again=Number.isInteger(r.next)&&r.next>cursor&&found<2;
      cursor=r.next;
      if(again&&Date.now()+5000>end){limited=true;break;}
     }while(again);
     if(stage==='quick'&&!expand)break;
    }
    const summary=(done?'現在の配分を確認しました。':found?'表や設定は変更していません。':
       '調べた範囲で解消案を確認できませんでした。ほかの組み合わせは未確認です。')+
       (limited?'時間の上限に達しました。':'');
    message(summary);
    const completed={parts,summary,expand:expand&&!extra};
    if(cache.size>=20)cache.delete(cache.keys().next().value);
    cache.set(key,completed);
    finish(completed.expand);
   }catch(err){
    if(running!==ctrl)return;
    if(pending)pending.textContent='';
    message(err.message||'調査できませんでした。もう一度お試しください。');
    actions.replaceChildren(start,close);
   }finally{
    if(running===ctrl)running=null;
   }
  }
  start.onclick=()=>run(false);
  more.onclick=()=>run(true);
  actions.append(start);
  root.append(output,actions);
  return root;
 }
 function surplusPanel(){
  if(!completeCurrentTable())return null;
  const items=[];
  for(let day=1;day<=days();day++){
   const counts=countsAt(day),needs=needsAt(day);
   for(let i=0;i<3;i++)if(counts[i]>needs[i])
    items.push({code:'surplus',day,time:[420,600,1065][i],label:['朝7:00','昼10:00','夕17:45'][i],actual:counts[i],required:needs[i]});
  }
  if(!items.length)return null;
  const ctx=context(),box=resultReport('人数超過の例外：'+items.length+'件','warning','要確認'),list=el('ul');
  const rest=el('details'),tail=el('ul');
  items.forEach((e,i)=>{
   const row=el('li',`${dateLabel(e.day)} ${e.label}　必要${e.required}人 ／ 実際${e.actual}人（${e.actual-e.required}人超過）`);
   row.append(controls(ctx,e));
   (i<5?list:tail).append(row);
  });
  box.append(list);
  if(items.length>5){rest.append(el('summary','残り'+(items.length-5)+'件を表示'),tail);box.append(rest);}
  return box;
 }
 return {context,controls,surplusPanel};
})();
