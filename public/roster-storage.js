'use strict';
// 入力条件・作業中の結果・明示的に保存した表の寿命を分ける。
const RosterStorage=(()=>{
  const copy=value=>JSON.parse(JSON.stringify(value));
  const hasTable=s=>Object.values(s.assignments||{}).some(row=>Object.keys(row||{}).length);
  function periodParts(period){
    if(!/^\d{4}-(0[1-9]|1[0-2])$/.test(period))throw Error('保存した表の対象期間を確認してください。');
    return period.split('-').map(Number);
  }
  // 表には未指定の連勤上限も、作成当時の実際の日数で記録する。
  function snapshotStaff(staff,legacy=false){return copy(staff).map(st=>({...st,maxConsecutive:st.maxConsecutive||(legacy?(st.type!=='part'&&(st.nightShiftType||'none')!=='none'?2:5):3)}));}
  function capture(data,period,name,id,createdAt=new Date().toISOString(),legacy=false){
    const schedule=copy(data.schedules[period]);
    for(const field of ['previous','retryLong','workSnapshot','adjustmentDraft'])delete schedule[field];
    return {id,name,period,createdAt,staff:snapshotStaff(data.staff,legacy),preferences:copy(data.preferences),schedule};
  }
  function clearResult(schedule){
    schedule.assignments={};
    for(const field of ['workSnapshot','manualOverrides','meta','previous','workSignature','adjustmentOrigin','nightGapSpacing','retryLong','selectedQuota','autoDetails','autoReason','autoReferenceActualOff','creationMode'])delete schedule[field];
  }
  function persisted(data){
    const out=copy(data);out.schemaVersion=4;out.savedTables??=[];
    for(const schedule of Object.values(out.schedules))clearResult(schedule);
    delete out.autoSchedules;
    delete out.autoHolidayPolicy;
    return out;
  }
  function prepare(raw,validate){
    const data=validate(copy(raw));
    if(raw.schemaVersion!==undefined&&raw.schemaVersion!==4)throw Error('このバックアップの形式には対応していません。');
    if(raw.schemaVersion===4)data.savedTables=readSavedTables(raw,validate);
    else migrateLegacyTables(data,validate);
    for(const s of Object.values(data.schedules))clearResult(s);
    data.schemaVersion=4;return data;
  }
  // 形式4と、形式5の入力部分。保存当時の職員と勤務条件を表ごとに検査する。
  function readSavedTables(raw,validate){
    if(!Array.isArray(raw.savedTables))throw Error('保存した表の一覧を確認してください。');
    const ids=new Set();
    // 終了したおまかせの保存表は引き継がず、通常の保存表だけを残す。
    return raw.savedTables.filter(record=>record?.creationMode!=='auto').map(record=>{
      if(!record||typeof record.id!=='string'||!record.id||ids.has(record.id)||typeof record.name!=='string'||!record.name.trim()||record.name.length>80||typeof record.createdAt!=='string'||Number.isNaN(Date.parse(record.createdAt)))throw Error('保存した表の情報を確認してください。');
      ids.add(record.id);periodParts(record.period);
      if(record.creationMode!==undefined&&record.creationMode!=='normal')throw Error('保存した表の作成方式を確認してください。');
      const checked=validate(copy({staff:record.staff,preferences:record.preferences,schedules:{[record.period]:record.schedule}}));
      const {assignments,manualOverrides}=checked.schedules[record.period];
      if(manualOverrides!==undefined){
        const fail=()=>{throw Error('手直しの例外を確認してください。');};
        const [year,month]=periodParts(record.period),days=new Date(Date.UTC(year,month,0)).getUTCDate();
        if(!manualOverrides||typeof manualOverrides!=='object'||Array.isArray(manualOverrides))fail();
        for(const [id,row] of Object.entries(manualOverrides)){
          if(!row||typeof row!=='object'||Array.isArray(row)||!checked.staff.some(st=>st.id===id))fail();
          for(const [day,shift] of Object.entries(row)){
            if(!/^[1-9]\d?$/.test(day)||Number(day)>days||!['early','late','overtime','night'].includes(shift)||
              assignments[id]?.[day]!==shift)fail();
          }
        }
      }
      if(!hasTable(checked.schedules[record.period]))throw Error('保存した表の勤務を確認してください。');
      return {...copy(record),staff:snapshotStaff(checked.staff,true),preferences:checked.preferences,schedule:checked.schedules[record.period]};
    });
  }
  function previousPeriod(period){
    const [y,m]=periodParts(period),date=new Date(Date.UTC(y,m-2,1));
    const previousKey=date.getUTCFullYear()+'-'+String(date.getUTCMonth()+1).padStart(2,'0');
    return {previousKey,n:new Date(Date.UTC(y,m-1,0)).getUTCDate()};
  }
  // 形式番号のない旧入力。全期間の勤務を参照し終えるまで clearResult しない。
  function migrateLegacyTables(data,validate){
    data.savedTables=[];
    // 移行前に参照していた前期7日間だけを確定し、手入力は常に優先する。
    for(const [period,s] of Object.entries(data.schedules)){
      const {previousKey,n}=previousPeriod(period),previous=data.schedules[previousKey];
      for(const st of data.staff){
        if(s.history?.[st.id]!==undefined||s.excludedStaff?.includes(st.id)||previous?.excludedStaff?.includes(st.id))continue;
        const row=previous?.assignments?.[st.id],history=Array.from({length:7},(_,i)=>row?.[n-6+i]);
        if(history.every(v=>['early','late','night','nightOff','off','overtime','part'].includes(v))){s.history??={};s.history[st.id]=history;}
      }
    }
    for(const [period,s] of Object.entries(data.schedules)){
      if(hasTable(s))data.savedTables.push(capture(data,period,period+'（移行した表）','legacy-'+period+'-current',undefined,true));
      if(s.previous&&hasTable(s.previous)){
        const record=capture(data,period,period+'（移行したひとつ前の表）','legacy-'+period+'-previous',undefined,true);
        record.schedule={...record.schedule,...copy(s.previous)};delete record.schedule.previous;
        data.savedTables.push(record);
      }
    }
    for(const record of data.savedTables){
      const checked=validate(copy({staff:record.staff,preferences:record.preferences,schedules:{[record.period]:record.schedule}}));
      // 旧形式の「ひとつ前の表」にも検査済みの日付を引き継ぐ。
      record.schedule=checked.schedules[record.period];
    }
  }
  // 端末の入力は従来どおり版4。作業表付きファイルだけ版5にして旧画面での部分読込を防ぐ。
  function backup(data,work){
    const out=persisted(data);
    if(Object.keys(work.schedules).length){
      out.schemaVersion=5;
      out.work=work;
    }
    out.exportDate=new Date().toISOString();
    return out;
  }
  function prepareFile(raw,validate,shifts){
    if(raw?.schemaVersion!==5){
      if(raw?.work!==undefined)throw Error('作業表付きバックアップの形式を確認してください。');
      return {data:prepare(raw,validate)};
    }
    const {work,...input}=raw;
    const isMap=v=>v&&typeof v==='object'&&!Array.isArray(v);
    if(work?.version!==2||!isMap(work.schedules)||!Object.keys(work.schedules).length)
      throw Error('バックアップに作業表がありません。');
    periodParts(work.activePeriod);
    const data=prepare({...input,schemaVersion:4},validate);
    // 一部の期間を飛ばして切り替えない。全期間の検査後に呼び出し元がまとめて保存する。
    for(const [period,w] of Object.entries(work.schedules)){
      const [year,month]=periodParts(period),days=new Date(Date.UTC(year,month,0)).getUTCDate();
      const schedule=data.schedules[period];
      const invalid=()=>{throw Error(period+' の作業表を確認してください。読み込みを中止しました。');};
      if(!schedule||!isMap(w)||typeof w.workSignature!=='string'||!w.workSignature||
         !isMap(w.assignments)||!hasTable(w)||w.meta!=null&&!isMap(w.meta))invalid();
      let snapshot;
      if(w.workSnapshot!==undefined){
        const record=w.workSnapshot;
        if(record?.period!==period||record.creationMode==='auto')invalid();
        snapshot=prepare({schemaVersion:4,staff:[],schedules:{},savedTables:[record]},validate).savedTables[0];
        if(JSON.stringify(snapshot.schedule.assignments)!==JSON.stringify(w.assignments))invalid();
      }
      const staffIds=new Set((snapshot||data).staff.map(st=>st.id));
      for(const [id,row] of Object.entries(w.assignments)){
        if(!staffIds.has(id)||!isMap(row))invalid();
        for(const [day,shift] of Object.entries(row)){
          if(!/^[1-9]\d?$/.test(day)||Number(day)>days||typeof shift!=='string'||!Object.hasOwn(shifts,shift))invalid();
        }
      }
      schedule.assignments=w.assignments;
      schedule.workSignature=w.workSignature;
      if(snapshot){
        schedule.workSnapshot=snapshot;
        if(snapshot.schedule.manualOverrides)schedule.manualOverrides=copy(snapshot.schedule.manualOverrides);
      }
      if(w.meta)schedule.meta=w.meta;
      if(typeof w.adjustmentOrigin==='string')schedule.adjustmentOrigin=w.adjustmentOrigin;
      if(w.nightGapSpacing===false)schedule.nightGapSpacing=false;
    }
    return {data,activePeriod:work.activePeriod};
  }
  // 手入力済みの人を上書きせず、指定した保存表から不足する前期履歴だけを取り込む。
  function takeHistory(record,period,staff,manual,shiftNames){
    const {previousKey,n}=previousPeriod(period);
    if(record.period!==previousKey)throw Error('直前の期間の表を選んでください。');
    const out=copy(manual||{});let added=0;
    for(const st of staff){
      if(out[st.id]!==undefined||record.schedule.excludedStaff?.includes(st.id))continue;
      const row=record.schedule.assignments[st.id],values=Array.from({length:7},(_,i)=>row?.[n-6+i]);
      if(values.every(v=>Object.hasOwn(shiftNames,v))){out[st.id]=values;added++;}
    }
    return {history:out,added};
  }
  return {prepare,backup,prepareFile,persisted,capture,clearResult,takeHistory,periodParts,snapshotStaff};
})();
if(typeof module!=='undefined'&&module.exports)module.exports=RosterStorage;
