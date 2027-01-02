'use strict';
// 旧版の保存キーは上書きせず、新しい保存領域へ引き継ぐ。
const STORAGE = 'koukyu_v4_data',
  WORK_STORAGE = 'koukyu_v4_work',
  SHIFT = { early: 'A', late: 'B', night: 'S', nightOff: 'ー', off: '公', overtime: '残', part: 'P' };
const LONG = {
  early: 'A（早出）',
  late: 'B（遅出）',
  night: 'S（夜勤）',
  nightOff: 'ー（明け）',
  off: '公（公休）',
  overtime: '残（通し）',
  part: 'パート'
};
const OPTIMIZATION_POLICY = OvertimePreference.POLICY,
  REMAINDER_POLICY = 'quality-first-28',
  NIGHT_DISTRIBUTION_POLICY = 'rolling-night-gap-2';
const DAYTYPE = { both: 'A・B両方', early: 'Aのみ（早出）', late: 'Bのみ（遅出）' };
const $ = id => document.getElementById(id),
  clone = x => JSON.parse(JSON.stringify(x));
function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}
function button(text, fn, cls = '') {
  const b = el('button', text, cls);
  b.type = 'button';
  b.onclick = () => {
    if (!state.busy) fn();
  };
  return b;
}
function option(v, t) {
  const e = el('option', t);
  e.value = v;
  return e;
}
// まとめの数字を強調する行。文字は従来の1行と同じに保つ。
function statLine(label, value, rest) {
  const p = el('p', undefined, 'stat-line');
  p.append(el('span', label), el('b', value), el('span', rest));
  return p;
}
// 作成結果の報告は、見出し・状態・本文を同じ形で表示する。
function resultReportHeading(title, status) {
  const row = el('div', undefined, 'result-report-heading');
  row.append(el('strong', title, 'result-report-title'));
  if (status) row.append(el('span', status, 'result-report-status'));
  return row;
}
function resultReport(title, tone = 'info', status = '') {
  const box = el('section', undefined, 'result-report result-' + tone);
  box.append(resultReportHeading(title, status));
  return box;
}
function foldReport(title, content) {
  const fold = el('details', undefined, 'report-fold');
  fold.append(el('summary', title), content);
  if (content.children[0]) content.children[0].hidden = true;
  return fold;
}
// 解説の各行に同じ形の印を付ける。名前や説明文そのものは変更しない。
function decorateRosterExplanations(root, tone = 'info') {
  const classes = (root.className || '').split(' '),
    kind = classes.includes('ok-line')
      ? 'success'
      : classes.some(c => ['danger', 'result-error'].includes(c))
        ? 'error'
        : classes.includes('result-warning')
          ? 'warning'
          : tone;
  if (['TABLE', 'BUTTON'].includes(root.tagName)) return;
  for (const child of Array.from(root.children)) decorateRosterExplanations(child, kind);
  const title =
    classes.some(c => ['result-report-title', 'result-section-title'].includes(c)) ||
    (root.tagName === 'STRONG' &&
      Array.from(root.children).some(c => (c.className || '').split(' ').includes('result-report-status')));
  if ((['P', 'LI', 'SUMMARY'].includes(root.tagName) || title) && !classes.includes('explanation-line')) {
    root.className = [...classes.filter(Boolean), 'explanation-line'].join(' ');
    const icon = el('span', undefined, 'explanation-icon explanation-' + kind);
    icon.setAttribute('aria-hidden', 'true');
    root.prepend(icon);
  }
  if (root.tagName === 'UL' && !classes.includes('explanation-list'))
    root.className = [...classes.filter(Boolean), 'explanation-list'].join(' ');
}
// 最初は現在の期間の1期先を選び、次に作る公休表を表示する。
const now = new Date(),
  nextPeriod = new Date(Date.UTC(now.getFullYear(), now.getMonth() + (now.getDate() >= 16 ? 1 : 0), 1)),
  y = nextPeriod.getUTCFullYear(),
  m = nextPeriod.getUTCMonth() + 1;
const state = {
  year: y,
  month: m,
  tab: 'schedule',
  mode: 'normal',
  day: 1,
  reqStaff: null,
  requestType: 'off',
  busy: false,
  error: null,
  loadError: false,
  storageError: null,
  progressStart: 0,
  failure: null,
  creationFailure: null
};
let data = {
    schemaVersion: 4,
    savedTables: [],
    staff: [],
    schedules: {},
    preferences: { maxExtraOffSpread: 1, staffing: { requiredStaff: [4, 4, 4], maxReducedSundays: 3 } }
  },
  timer = null,
  toastTimer = null,
  closeGuard = null;
const INCOMPLETE_TABLE = '勤務表が不完全です。対象職員と全日分の勤務を確認してください。';
const UNCHECKED_TABLE = 'この表の条件確認は未完了です';
let tableCheck = null,
  tableCheckTimer = null,
  adjustmentUndo = null;
function checkTeam(value) {
  if (value === undefined) return '';
  if (typeof value !== 'string' || value.trim().length > 40)
    throw Error('チーム名は40文字以内で入力してください。');
  return value.trim();
}
const TEAM_GROUPS = [
  ['A', 'A（緑）'],
  ['B', 'B（黄）'],
  ['C', 'C（紫）']
];
function checkTeamGroup(value) {
  if (value !== undefined && !['', 'A', 'B', 'C'].includes(value))
    throw Error('チームは未設定・A・B・Cから選んでください。');
  return value;
}
// 旧版の名前付きチームは同じ所属を保ってA/B/Cへ読み替える。元の名前も残す。
function legacyTeamCodes(staff) {
  const codes = TEAM_GROUPS.map(([code]) => code),
    reserved = new Set(staff.filter(s => s.type !== 'part' && codes.includes(s.team)).map(s => s.team)),
    available = codes.filter(code => !reserved.has(code)),
    names = [
      ...new Set(staff.filter(s => s.type !== 'part' && s.team && !codes.includes(s.team)).map(s => s.team))
    ];
  return new Map([...codes.map(code => [code, code]), ...names.map((name, i) => [name, available[i] || ''])]);
}
function normalizeStaffTeams(staff) {
  const normalized = staff.map(normalizeStaff),
    legacy = legacyTeamCodes(normalized);
  return normalized.map(st => ({
    ...st,
    teamGroup: checkTeamGroup(st.teamGroup) ?? legacy.get(st.team) ?? ''
  }));
}
function staffTeamGroup(st) {
  return st.teamGroup ?? legacyTeamCodes(data.staff).get(st.team) ?? '';
}
// 保存時の勤務条件は保ち、同じ職員IDのチーム区分だけ現在の設定を使う。
function staffWithCurrentTeams(staff) {
  const teams = new Map(data.staff.map(st => [st.id, staffTeamGroup(st)]));
  return staff.map(st => (teams.has(st.id) ? { ...st, teamGroup: teams.get(st.id) } : { ...st }));
}
function normalizeStaff(s) {
  return {
    ...s,
    team: checkTeam(s.team),
    type: s.type === 'fulltime' ? 'full' : s.type,
    dayShiftType: s.dayShiftType ?? 'both',
    nightShiftType: s.nightShiftType || (s.canNightShift ? 'all' : 'none'),
    monthlyDaysOff: s.monthlyDaysOff ?? 9,
    excludeNightFromConsecutive: s.excludeNightFromConsecutive ?? false,
    avoidIsolatedWork: s.avoidIsolatedWork ?? false,
    noThreeEarly: s.noThreeEarly ?? false,
    fixedDaysOff: s.fixedDaysOff ?? false,
    minConsecutiveRest: ConsecutiveRest.check(s.minConsecutiveRest),
    noConsecutiveRest: ConsecutiveRest.checkNone(s.noConsecutiveRest, s.minConsecutiveRest),
    nightRemainderPriority: !!s.nightRemainderPriority,
    overtimePreference: OvertimePreference.check(s.overtimePreference),
    overtimeExact: OvertimePreference.checkExact(s.overtimeExact),
    maxConsecutive: s.maxConsecutive ?? 0,
    maxDaysPerWeek: s.maxDaysPerWeek ?? 3,
    canOvertime: !!s.canOvertime,
    allowConsecutivePlus1: !!s.allowConsecutivePlus1,
    dayShiftFlexible: !!s.dayShiftFlexible
  };
}
function normalizeStaffing(value = {}) {
  if (!value || typeof value !== 'object' || Array.isArray(value))
    throw Error('必要人数の設定を確認してください。');
  const requiredStaff = value.requiredStaff ?? [4, 4, 4],
    maxReducedSundays = value.maxReducedSundays ?? 3;
  if (
    !Array.isArray(requiredStaff) ||
    requiredStaff.length !== 3 ||
    requiredStaff.some(v => !Number.isInteger(v) || v < 0 || v > 40) ||
    !Number.isInteger(maxReducedSundays) ||
    maxReducedSundays < 0 ||
    maxReducedSundays > 5
  )
    throw Error('必要人数は0〜40人、日曜の日数は0〜5日で入力してください。');
  const slots = value.sundayReductionSlots === undefined ? [0, 1] : value.sundayReductionSlots;
  if (
    !Array.isArray(slots) ||
    !slots.length ||
    slots.some(i => ![0, 1, 2].includes(i)) ||
    new Set(slots).size !== slots.length
  )
    throw Error('日曜に減らせる時間帯を選んでください。');
  const result = { requiredStaff: [...requiredStaff], maxReducedSundays };
  if ([...slots].sort().join() !== '0,1') result.sundayReductionSlots = [...slots].sort();
  return result;
}
// 有給は公休の希望に含め、表示の区別だけを別に保持する。
function validatePaidLeave(s, period) {
  if (s.paidLeave === undefined) return;
  const n = new Date(Number(period.slice(0, 4)), Number(period.slice(5)), 0).getDate();
  if (!s.paidLeave || typeof s.paidLeave !== 'object' || Array.isArray(s.paidLeave))
    throw Error('有給のデータを確認してください。');
  for (const [id, list] of Object.entries(s.paidLeave))
    if (
      !Array.isArray(list) ||
      new Set(list).size !== list.length ||
      list.some(
        d =>
          !Number.isInteger(d) ||
          d < 1 ||
          d > n ||
          !(s.requests?.[id] || []).includes(d) ||
          s.shiftRequests?.[id]?.[d]
      )
    )
      throw Error('有給は希望休と同じ日に指定してください。');
}
function paidLeaveAt(id, day, s = schedule()) {
  return (s.paidLeave?.[id] || []).includes(day);
}
function shiftText(id, day, shift, full = false) {
  if (shift === 'off' && paidLeaveAt(id, day)) return full ? '有（有給）' : '有';
  return full ? LONG[shift] || '未入力' : SHIFT[shift] || '・';
}
class LockedDayError extends Error {}
// バックアップのコピー上で旧形式の「04」を「4」にそろえる。重複は入力順で選ばない。
function normalizeLockedDays(locked, period, staff) {
  const n = new Date(Date.UTC(Number(period.slice(0, 4)), Number(period.slice(5)), 0)).getUTCDate();
  for (const [id, row] of Object.entries(locked || {})) {
    if (!row || typeof row !== 'object' || Array.isArray(row)) throw Error('固定勤務を確認してください。');
    const normalized = {};
    for (const [key, shift] of Object.entries(row)) {
      const day = Number(key);
      if (
        !/^[0-9]+$/.test(key) ||
        day < 1 ||
        day > n ||
        typeof shift !== 'string' ||
        !Object.hasOwn(SHIFT, shift)
      )
        throw new LockedDayError(`${period}の固定勤務の日付と勤務を確認してください。`);
      if (Object.hasOwn(normalized, day)) {
        const name = staff.find(st => st.id === id)?.name || '職員';
        throw new LockedDayError(
          `${period} ${name}の${day}日目の固定勤務が重複しています。固定勤務を1件にしてから読み込んでください。`
        );
      }
      normalized[day] = shift;
    }
    locked[id] = normalized;
  }
}
function reportLoadError(error) {
  state.loadError = true;
  state.error =
    (error instanceof LockedDayError ? error.message : '保存データを読み取れませんでした。') +
    '元のデータは消していません。「設定」からバックアップを読み込んでください。';
}
function checkInputBackup(v) {
  if (
    !v ||
    !Array.isArray(v.staff) ||
    v.staff.length > 40 ||
    !v.schedules ||
    typeof v.schedules !== 'object' ||
    Array.isArray(v.schedules)
  )
    throw Error('公休表のバックアップを選んでください。');
  const ids = new Set();
  for (const s of v.staff) {
    if (
      !s ||
      typeof s.id !== 'string' ||
      ids.has(s.id) ||
      typeof s.name !== 'string' ||
      !['full', 'fulltime', 'part'].includes(s.type)
    )
      throw Error('職員のデータを確認してください。');
    checkTeam(s.team);
    checkTeamGroup(s.teamGroup);
    if (s.extensionEndTime !== undefined && !validExtension(s))
      throw Error('パートの延長終了時刻を確認してください。');
    if (s.dayShiftType !== undefined && !Object.hasOwn(DAYTYPE, s.dayShiftType))
      throw Error('日勤の種類はA・B両方、Aのみ、Bのみから選んでください。');
    if (s.dayShiftFlexible !== undefined && typeof s.dayShiftFlexible !== 'boolean')
      throw Error('日勤の種類の例外の設定を確認してください。');
    if (s.excludedByDefault !== undefined && typeof s.excludedByDefault !== 'boolean')
      throw Error('職員の参加設定を確認してください。');
    if (s.excludeNightFromConsecutive !== undefined && typeof s.excludeNightFromConsecutive !== 'boolean')
      throw Error('夜勤の連勤設定を確認してください。');
    if (s.fixedDaysOff !== undefined && typeof s.fixedDaysOff !== 'boolean')
      throw Error('公休日数を固定する設定を確認してください。');
    if (s.noThreeEarly !== undefined && typeof s.noThreeEarly !== 'boolean')
      throw Error('A・A残の3連続禁止の設定を確認してください。');
    if (s.avoidIsolatedWork !== undefined && typeof s.avoidIsolatedWork !== 'boolean')
      throw Error('1日だけの出勤の設定を確認してください。');
    ConsecutiveRest.check(s.minConsecutiveRest);
    ConsecutiveRest.checkNone(s.noConsecutiveRest, s.minConsecutiveRest);
    if (s.nightRemainderPriority !== undefined && typeof s.nightRemainderPriority !== 'boolean')
      throw Error('夜勤の端数を優先する設定を確認してください。');
    OvertimePreference.check(s.overtimePreference);
    OvertimePreference.checkExact(s.overtimeExact);
    ids.add(s.id);
  }
  for (const [k, s] of Object.entries(v.schedules)) {
    if (
      !/^\d{4}-\d{2}$/.test(k) ||
      !s ||
      typeof s !== 'object' ||
      !s.assignments ||
      typeof s.assignments !== 'object' ||
      Array.isArray(s.assignments) ||
      !s.requests ||
      typeof s.requests !== 'object' ||
      Array.isArray(s.requests)
    )
      throw Error('勤務表のデータを確認してください。');
    if (s.dailyRequiredStaff !== undefined) {
      if (
        !s.dailyRequiredStaff ||
        typeof s.dailyRequiredStaff !== 'object' ||
        Array.isArray(s.dailyRequiredStaff)
      )
        throw Error('日ごとの必要人数を確認してください。');
      const n = new Date(Date.UTC(Number(k.slice(0, 4)), Number(k.slice(5)), 0)).getUTCDate();
      for (const [d, v] of Object.entries(s.dailyRequiredStaff)) {
        if (!/^[1-9]\d?$/.test(d) || Number(d) > n) throw Error('必要人数の日付を確認してください。');
        normalizeStaffing({ requiredStaff: v });
      }
    }
    if (
      s.excludedStaff !== undefined &&
      (!Array.isArray(s.excludedStaff) ||
        s.excludedStaff.some(id => typeof id !== 'string') ||
        new Set(s.excludedStaff).size !== s.excludedStaff.length)
    )
      throw Error('今期に入れる職員の設定を確認してください。');
    if (
      s.nightRestRequiredStaff !== undefined &&
      (!Array.isArray(s.nightRestRequiredStaff) ||
        s.nightRestRequiredStaff.some(id => typeof id !== 'string') ||
        new Set(s.nightRestRequiredStaff).size !== s.nightRestRequiredStaff.length)
    )
      throw Error('希望休を夜勤後にする職員の設定を確認してください。');
    if (
      s.fairnessExcludedStaff !== undefined &&
      (!Array.isArray(s.fairnessExcludedStaff) ||
        s.fairnessExcludedStaff.some(id => typeof id !== 'string') ||
        new Set(s.fairnessExcludedStaff).size !== s.fairnessExcludedStaff.length)
    )
      throw Error('公休を比較しない職員の設定を確認してください。');
    checkExcludedShifts(s, k);
    if (s.shiftRequests !== undefined) {
      if (!s.shiftRequests || typeof s.shiftRequests !== 'object' || Array.isArray(s.shiftRequests))
        throw Error('希望勤務のデータを確認してください。');
      const n = new Date(Date.UTC(Number(k.slice(0, 4)), Number(k.slice(5)), 0)).getUTCDate();
      for (const row of Object.values(s.shiftRequests)) {
        if (!row || typeof row !== 'object' || Array.isArray(row))
          throw Error('希望勤務のデータを確認してください。');
        for (const [d, shift] of Object.entries(row))
          if (
            !/^[1-9]\d?$/.test(d) ||
            Number(d) > n ||
            !['early', 'late', 'overtime', 'night', 'part'].includes(shift)
          )
            throw Error('希望勤務の日付と勤務を確認してください。');
      }
    }
    for (const field of ['adjustments', 'adjustmentDraft'])
      if (s[field] !== undefined) {
        const n = new Date(Date.UTC(Number(k.slice(0, 4)), Number(k.slice(5)), 0)).getUTCDate();
        checkAdjustments(s[field], n);
      }
    for (const field of ['history', 'locked'])
      if (s[field] !== undefined && (!s[field] || typeof s[field] !== 'object' || Array.isArray(s[field])))
        throw Error('前期の勤務と固定勤務を確認してください。');
    if (s.meta != null && (typeof s.meta !== 'object' || Array.isArray(s.meta)))
      throw Error('表の計算結果を確認してください。');
    for (const [id, values] of Object.entries(s.history || {}))
      if (
        !Array.isArray(values) ||
        ![5, 7].includes(values.length) ||
        values.some(v => !Object.hasOwn(SHIFT, v))
      )
        throw Error('前期の勤務5日分（旧データは7日分）を確認してください。');
    normalizeLockedDays(s.locked, k, v.staff);
    if (
      s.requestReviewed !== undefined &&
      (!s.requestReviewed ||
        typeof s.requestReviewed !== 'object' ||
        Array.isArray(s.requestReviewed) ||
        Object.values(s.requestReviewed).some(v => typeof v !== 'boolean'))
    )
      throw Error('希望休の確認状態を確認してください。');
    for (const r of Object.values(s.assignments))
      if (!r || typeof r !== 'object' || Object.values(r).some(v => !Object.hasOwn(SHIFT, v)))
        throw Error('勤務表に不明な記号があります。');
    for (const r of Object.values(s.requests))
      if (!Array.isArray(r) || r.some(d => !Number.isInteger(d) || d < 1 || d > 31))
        throw Error('希望休の日付を確認してください。');
    validatePaidLeave(s, k);
  }
  const lastExport = [v.exportDate, v.lastExport].find(
    x => typeof x === 'string' && !Number.isNaN(Date.parse(x))
  );
  return {
    staff: normalizeStaffTeams(v.staff),
    schedules: v.schedules,
    preferences: {
      maxExtraOffSpread: v.preferences?.maxExtraOffSpread === 0 ? 0 : 1,
      staffing: normalizeStaffing(v.preferences?.staffing)
    },
    ...(lastExport ? { lastExport } : {})
  };
}
function checkBackup(v) {
  return RosterStorage.prepare(v, checkInputBackup);
}
// 読み取った文字列をそのまま照合し、旧版や別の画面による更新も検知する。
let storedInput,
  storedWork,
  editorReady = false,
  storageBlocked = false,
  editorLeft = false,
  releaseEditor;
function stopEditing(message) {
  if (storageBlocked) return false;
  storageBlocked = true;
  editorReady = false;
  state.storageError = message;
  releaseEditor?.();
  notify(message);
  if (document.body) {
    document.body.inert = false;
    const box = el('dialog'),
      reload = el('button', '再読み込み', 'primary wide');
    box.setAttribute('aria-label', '保存データの保護');
    box.addEventListener('cancel', e => e.preventDefault());
    reload.onclick = () => window.location.reload();
    box.append(el('h2', 'この画面では編集できません'), el('p', message), reload);
    document.body.append(box);
    box.showModal();
  }
  return false;
}
function storageCurrent() {
  if (!editorReady || storageBlocked) return false;
  if (localStorage.getItem(STORAGE) === storedInput && localStorage.getItem(WORK_STORAGE) === storedWork)
    return true;
  return stopEditing(
    '別の画面で保存内容が変わったため、上書きを止めました。この画面の未保存の変更は反映されません。最新の内容を再読み込みしてください。'
  );
}
function writeInput(text) {
  localStorage.setItem(STORAGE, text);
  storedInput = text;
}
function writeWork(text) {
  localStorage.setItem(WORK_STORAGE, text);
  storedWork = lastWork = text;
}
try {
  storedInput = localStorage.getItem(STORAGE);
  storedWork = localStorage.getItem(WORK_STORAGE);
  const raw = storedInput || localStorage.getItem('koukyu_v3_data');
  if (raw) data = checkBackup(JSON.parse(raw));
  else {
    const staff = JSON.parse(localStorage.getItem('koukyu_staff') || '[]'),
      schedules = JSON.parse(localStorage.getItem('koukyu_schedules') || '{}');
    data = checkBackup({ staff, schedules });
  }
} catch (e) {
  reportLoadError(e);
}
// 作業中の表は保存一覧とは別のキーに、期間ごとに最新の1つだけ残す（再読み込み対策）。
// 条件が変わっても作成時の条件とともに残す。書き出し時だけ入力と同じファイルにまとめる。
let lastWork = null;
function restoreWork() {
  if (state.loadError) return;
  try {
    const work = JSON.parse(storedWork || 'null');
    if (
      !work ||
      ![1, 2].includes(work.version) ||
      !work.schedules ||
      typeof work.schedules !== 'object' ||
      Array.isArray(work.schedules)
    )
      return;
    for (const [k, w] of Object.entries(work.schedules)) {
      if (
        !/^\d{4}-(0[1-9]|1[0-2])$/.test(k) ||
        !w ||
        typeof w.workSignature !== 'string' ||
        !w.assignments ||
        typeof w.assignments !== 'object' ||
        Array.isArray(w.assignments) ||
        Object.values(w.assignments).some(
          r =>
            !r ||
            typeof r !== 'object' ||
            Array.isArray(r) ||
            Object.values(r).some(v => !Object.hasOwn(SHIFT, v))
        )
      )
        continue;
      const s = (data.schedules[k] ??= { requests: {}, assignments: {} });
      if (Object.values(s.assignments || {}).some(r => Object.keys(r || {}).length)) continue;
      let snapshot;
      try {
        if (w.workSnapshot) {
          snapshot = checkWorkSnapshot(w.workSnapshot, k);
          if (JSON.stringify(snapshot.schedule.assignments) !== JSON.stringify(w.assignments)) continue;
        }
      } catch (e) {
        if (e instanceof LockedDayError) {
          reportLoadError(e);
          return;
        }
        continue;
      }
      s.assignments = w.assignments;
      s.workSignature = w.workSignature;
      if (typeof w.adjustmentOrigin === 'string') s.adjustmentOrigin = w.adjustmentOrigin;
      if (w.nightGapSpacing === false) s.nightGapSpacing = false;
      if (snapshot) {
        s.workSnapshot = snapshot;
        if (snapshot.schedule.manualOverrides) s.manualOverrides = clone(snapshot.schedule.manualOverrides);
      }
      if (w.meta && typeof w.meta === 'object' && !Array.isArray(w.meta)) s.meta = w.meta;
      else delete s.meta;
    }
    if (
      typeof work.activePeriod === 'string' &&
      /^\d{4}-(0[1-9]|1[0-2])$/.test(work.activePeriod) &&
      data.schedules[work.activePeriod]?.workSignature &&
      Object.values(data.schedules[work.activePeriod].assignments || {}).some(
        row => Object.keys(row || {}).length
      )
    )
      [state.year, state.month] = work.activePeriod.split('-').map(Number);
    lastWork = JSON.stringify(work);
  } catch (e) {}
}
// 表示を更新するたびに作業中の表を書き出す。計算中は前の表を残し、保存に失敗しても入力の保存には影響させない。
function workState() {
  const schedules = {};
  for (const [k, s] of Object.entries(data.schedules))
    if (s.workSignature && Object.values(s.assignments || {}).some(r => Object.keys(r || {}).length))
      schedules[k] = {
        assignments: s.assignments,
        workSignature: s.workSignature,
        ...(typeof s.adjustmentOrigin === 'string' ? { adjustmentOrigin: s.adjustmentOrigin } : {}),
        meta: s.meta || null,
        ...(s.nightGapSpacing === false ? { nightGapSpacing: false } : {}),
        ...(s.workSnapshot ? { workSnapshot: s.workSnapshot } : {})
      };
  return { version: 2, activePeriod: key(), schedules };
}
function workStateText() {
  return JSON.stringify(workState());
}
function persistWork() {
  if (state.loadError || state.busy) return false;
  const text = workStateText();
  try {
    if (!storageCurrent()) return false;
    if (text !== lastWork) writeWork(text);
    if (state.workStorageErrors) delete state.workStorageErrors.normal;
    return true;
  } catch (e) {
    state.workStorageErrors ??= {};
    state.workStorageErrors.normal =
      '通常の作業表を一時保存できませんでした。必要な表は「この表を保存」で残してください。';
    return false;
  }
}
// 正本の切替は入力と作業表の両方を保存してから確定する。
function persistOpenedTable(
  failureMessage = 'この端末に保存できないため、表の切り替えを中止しました。元の表を残しています。'
) {
  const previousInput = storedInput;
  let wroteInput = false;
  try {
    const inputText = JSON.stringify(RosterStorage.persisted(data)),
      workText = workStateText();
    if (!storageCurrent()) return false;
    writeInput(inputText);
    wroteInput = true;
    if (!storageCurrent()) return false;
    writeWork(workText);
    state.storageError = null;
    if (state.workStorageErrors) delete state.workStorageErrors.normal;
    return true;
  } catch (e) {
    try {
      if (wroteInput) {
        if (!storageCurrent()) return false;
        if (previousInput === null) {
          localStorage.removeItem(STORAGE);
          storedInput = null;
        } else writeInput(previousInput);
      }
    } catch (rollback) {
      state.storageError =
        '端末への保存と元の入力の復元に失敗しました。画面を閉じずにデータを書き出してください。';
      return false;
    }
    state.storageError = failureMessage;
    return false;
  }
}

restoreWork();
function notify(text) {
  $('notice').textContent = text;
  $('notice').hidden = !text;
}
// 保存の知らせは画面下に重ねて出し、カレンダーなどの位置を動かさない。
function toast(text) {
  const t = $('toast');
  if (!t) return;
  t.textContent = text;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    t.hidden = true;
  }, 1800);
}
function save(silent = false) {
  if (state.loadError) return false;
  try {
    const text = JSON.stringify(RosterStorage.persisted(data));
    if (!storageCurrent()) return false;
    writeInput(text);
    state.storageError = null;
    if (!silent) toast('この端末に保存しました');
    askPersist();
    return true;
  } catch (e) {
    state.storageError = 'この端末に保存できませんでした。「設定」からデータを書き出して保管してください。';
    notify(state.storageError);
    return false;
  }
}
function key(year = state.year, month = state.month) {
  return `${year}-${String(month).padStart(2, '0')}`;
}
function days(year = state.year, month = state.month) {
  return new Date(Date.UTC(year, month, 0)).getUTCDate();
}
function dateAt(day, year = state.year, month = state.month) {
  return new Date(Date.UTC(year, month - 1, 15 + day));
}
function weekendCell(cell, day) {
  const weekday = dateAt(day).getUTCDay();
  if (weekday === 0 || weekday === 6) cell.setAttribute('data-weekday', weekday === 6 ? 'sat' : 'sun');
  return cell;
}
function dateLabel(day) {
  const d = dateAt(day);
  return `${d.getUTCMonth() + 1}月${d.getUTCDate()}日（${'日月火水木金土'[d.getUTCDay()]}）`;
}
function sharedSchedule() {
  const k = key();
  if (!data.schedules[k])
    data.schedules[k] = {
      requests: {},
      assignments: {},
      excludedStaff: data.staff.filter(st => st.excludedByDefault).map(st => st.id)
    };
  return data.schedules[k];
}
function schedule() {
  const shared = sharedSchedule();
  return AutoRosterUI.active() ? AutoHolidayPolicy.schedule(data, key(), shared) : shared;
}
function staffIncluded(id) {
  return !(schedule().excludedStaff || []).includes(id);
}
function activeStaff() {
  return data.staff.filter(st => staffIncluded(st.id));
}
// 並べ替えるのは表示だけ。計算用の職員ID・入力順・勤務は変更しない。
function rosterTeams() {
  const groups = new Map(['A', 'B', 'C', '', 'part'].map(code => [code, []]));
  for (const st of activeStaff()) groups.get(st.type === 'part' ? 'part' : staffTeamGroup(st)).push(st);
  return Array.from(groups, ([code, staff]) => ({ code, staff })).filter(group => group.staff.length);
}
// 対象外は職員の設定として保存し、作成済み期間も含めて手動で戻すまで維持する。
function applyStaffInclusion(id, enabled) {
  for (const s of Object.values(data.schedules)) {
    s.excludedStaff = (s.excludedStaff || []).filter(v => v !== id);
    if (!enabled) s.excludedStaff.push(id);
  }
}
function setStaffIncluded(id, enabled) {
  if (state.busy || !data.staff.some(st => st.id === id)) return false;
  prepareWorkSnapshots();
  const before = clone(data);
  data.staff = data.staff.map(st => (st.id === id ? { ...st, excludedByDefault: !enabled } : st));
  applyStaffInclusion(id, enabled);
  if (!save()) {
    data = before;
    render();
    return false;
  }
  clearTimeout(tableCheckTimer);
  tableCheck = null;
  state.failure = null;
  state.creationFailure = null;
  render();
  return true;
}
function history() {
  const h = {},
    manual = schedule().history || {};
  for (const st of activeStaff()) {
    const values = manual[st.id];
    if (Array.isArray(values) && [5, 7].includes(values.length) && values.every(x => Object.hasOwn(SHIFT, x)))
      h[st.id] = [...values];
  }
  return h;
}
// 職員の設定が同じでも、別人の勤務・証明を同じ条件として扱わない。
function baseInputData() {
  const s = schedule(),
    h = history(),
    p = {
      year: state.year,
      month: state.month,
      maxExtraOffSpread: data.preferences.maxExtraOffSpread,
      fairnessExcludedStaff: [],
      ...normalizeStaffing(data.preferences.staffing),
      dailyRequiredStaff: clone(s.dailyRequiredStaff || {}),
      staff: [],
      requests: {},
      locked: {},
      history: {}
    },
    map = {};
  [...activeStaff()]
    .sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0))
    .forEach((st, i) => {
      const id = `s${i}`;
      map[id] = st.id;
      const out = { id };
      for (const f of [
        'type',
        'nightShiftType',
        'canOvertime',
        'monthlyDaysOff',
        'maxConsecutive',
        'maxDaysPerWeek',
        'allowConsecutivePlus1',
        'startTime',
        'endTime'
      ])
        if (st[f] !== undefined) out[f] = st[f];
      if (st.type !== 'part' && st.dayShiftType && st.dayShiftType !== 'both') {
        out.dayShiftType = st.dayShiftType;
        if (st.dayShiftFlexible) out.dayShiftFlexible = true;
      }
      if (st.noThreeEarly && st.type !== 'part') out.noThreeEarly = true;
      if (st.excludeNightFromConsecutive && st.type !== 'part' && st.nightShiftType !== 'none')
        out.excludeNightFromConsecutive = true;
      if (st.fixedDaysOff && !AutoRosterUI.active() && s.creationMode !== 'auto') out.fixedDaysOff = true;
      if (st.minConsecutiveRest) out.minConsecutiveRest = st.minConsecutiveRest;
      if (st.noConsecutiveRest) out.noConsecutiveRest = true;
      if (st.avoidIsolatedWork && !AutoRosterUI.active() && s.creationMode !== 'auto')
        out.avoidIsolatedWork = true;
      if (
        st.nightRemainderPriority &&
        st.type !== 'part' &&
        st.nightShiftType !== 'none' &&
        !AutoRosterUI.active() &&
        s.creationMode !== 'auto'
      )
        out.nightRemainderPriority = true;
      if (st.type !== 'part' && st.canOvertime && !AutoRosterUI.active() && s.creationMode !== 'auto') {
        if (st.overtimeExact != null) out.overtimeExact = st.overtimeExact;
        else if (st.overtimePreference) out.overtimePreference = st.overtimePreference;
      }
      p.staff.push(out);
      if ((s.fairnessExcludedStaff || []).includes(st.id)) p.fairnessExcludedStaff.push(id);
      p.requests[id] = s.requests[st.id] || [];
      if (s.locked?.[st.id]) p.locked[id] = s.locked[st.id];
      if (h[st.id]) p.history[id] = h[st.id];
    });
  const adjustments = {};
  for (const [r, l] of Object.entries(map))
    if (Object.keys(s.adjustments?.[l] || {}).length) adjustments[r] = clone(s.adjustments[l]);
  if (Object.keys(adjustments).length) p.adjustments = adjustments;
  const wishes = {};
  for (const [r, l] of Object.entries(map))
    if (Object.keys(s.shiftRequests?.[l] || {}).length) wishes[r] = clone(s.shiftRequests[l]);
  if (Object.keys(wishes).length) p.shiftRequests = wishes;
  // 旧表の閲覧・検査では当時の勤務可否を維持。例外のある入力だけ署名を切り替える。
  if (
    (!state.archiveView || (s.workSignature || s.meta?.signature || '').startsWith('rules-3.150:')) &&
    p.staff.some(st =>
      Object.entries(wishes[st.id] || {}).some(([day, kind]) => requestOverride(st, Number(day), kind))
    )
  )
    p.requestOverrides = true;
  const exclusions = {};
  for (const [r, l] of Object.entries(map))
    if (Object.keys(s.excludedShifts?.[l] || {}).length) exclusions[r] = clone(s.excludedShifts[l]);
  if (Object.keys(exclusions).length) p.excludedShifts = exclusions;
  if (!AutoRosterUI.active() && s.creationMode !== 'auto') {
    if (p.staff.some(st => st.minConsecutiveRest)) p.restCountBalance = true;
    p.overtimeSpacing = true;
    if (
      !state.archiveView ||
      (s.workSignature || s.meta?.signature || '').includes('"overtimeGapTiers":true')
    )
      p.overtimeGapTiers = true;
    if (!state.archiveView || (s.workSignature || s.meta?.signature || '').includes('"periodBalance":true'))
      p.periodBalance = true;
    if (
      p.periodBalance &&
      (!state.archiveView ||
        (s.workSignature || s.meta?.signature || '').includes('"periodPreferenceTrade":true'))
    )
      p.periodPreferenceTrade = true;
    p.abDistribution = true;
    p.staffingTargetFirst = true;
    p.overtimeCycleLimit = true;
    p.nightDistribution = true;
    if (
      !state.archiveView ||
      (s.nightGapSpacing !== false && usesNightGapSpacing(s.workSignature || s.meta?.signature))
    )
      p.nightGapSpacing = true;
    p.overtimeDistribution = true;
    p.excludeNightFromConsecutive = true;
    p.partWeeklyLimit = false;
    p.maxConsecutiveOff = 3;
  }
  return {
    p,
    map,
    signature:
      (p.requestOverrides
        ? 'rules-3.150:'
        : p.nightGapSpacing && p.staff.some(st => st.nightRemainderPriority)
          ? 'rules-3.123:'
          : p.sundayReductionSlots
            ? 'rules-3.119:'
            : p.excludedShifts
              ? 'rules-3.118:'
              : p.staff.some(st => st.overtimeExact != null)
                ? 'rules-3.105:'
                : state.archiveView && !p.nightGapSpacing
                  ? 'rules-3.103:'
                  : 'rules-3.104:') +
      JSON.stringify(p) +
      '|staff:' +
      JSON.stringify(Object.values(map))
  };
}
function inputData() {
  return AutoRosterUI.inputData(baseInputData());
}
function toRemote(assignments, map) {
  return Object.fromEntries(Object.entries(map).map(([r, l]) => [r, assignments[l] || {}]));
}
// solver/validator.py の構造検査と同じ範囲。勤務条件の検査は計算側で行う。
function completeAssignments(rows, payload) {
  return completeRows(rows, Object.keys(payload.map), days(payload.p.year, payload.p.month));
}
// 保存表・作業表は表示中の期間と当時の対象職員で照合する。欠けた勤務は補わない。
function completeCurrentTable() {
  return completeRows(
    schedule().assignments,
    activeStaff().map(st => st.id),
    days()
  );
}
function completeRows(rows, ids, n) {
  const record = v => v !== null && typeof v === 'object' && !Array.isArray(v);
  if (!record(rows) || !ids.length || Object.keys(rows).length !== ids.length) return false;
  return ids.every(id => {
    const row = rows[id];
    if (!Object.hasOwn(rows, id) || !record(row) || Object.keys(row).length !== n) return false;
    for (let day = 1; day <= n; day++) {
      if (!Object.hasOwn(row, day) || typeof row[day] !== 'string' || !Object.hasOwn(SHIFT, row[day]))
        return false;
    }
    return true;
  });
}
const tableStatus = r => ['OPTIMAL', 'FEASIBLE', 'DRAFT'].includes(r?.status);
const incompleteResult = '受け取った計算結果が不完全なため、表を更新しませんでした。';
function completeRun(run, payload) {
  if (!run || run.stale || !Array.isArray(run.rounds) || !Number.isFinite(run.seconds) || run.seconds < 0)
    return false;
  if (run.best == null) return !tableStatus(run.last) && !!(run.error || run.last?.status);
  return tableStatus(run.best) && completeAssignments(run.best.assignments, payload);
}
function fromRemote(assignments, map) {
  return Object.fromEntries(Object.entries(map).map(([r, l]) => [l, assignments[r]]));
}
function windowNightSignature(signature) {
  return signature.replace(/^rules-3\.104:/, 'rules-3.103:').replace(',"nightGapSpacing":true', '');
}
function workInputSignature(payload = inputData()) {
  return schedule().nightGapSpacing === false ? windowNightSignature(payload.signature) : payload.signature;
}
function metadata() {
  const s = schedule(),
    m = s.meta;
  if (!m || (!state.archiveView && s.workSignature !== workInputSignature())) return null;
  // 要修正の判定は、旧表に欠けた勤務や検査記録があっても消さない。
  const matches = m.tableSignature === JSON.stringify(s.assignments);
  if (m.status === 'INVALID') {
    if (!matches) return { status: 'INVALID', unverified: true };
    const errors = Array.isArray(m.validationErrors)
      ? m.validationErrors.filter(e => e && typeof e === 'object')
      : [];
    return { ...m, validationErrors: errors, unverified: !completeCurrentTable() };
  }
  if (!matches || (!tableStatus(m) && m.status !== 'VALID') || !completeCurrentTable()) return null;
  return m;
}
function usesNightGapSpacing(signature) {
  if (typeof signature !== 'string') return false;
  const prefix = [
    'rules-3.104:',
    'rules-3.105:',
    'rules-3.118:',
    'rules-3.119:',
    'rules-3.123:',
    'rules-3.150:'
  ].find(v => signature.startsWith(v));
  if (!prefix) return false;
  try {
    const input = JSON.parse(signature.split('|staff:')[0].slice(prefix.length));
    return input?.nightDistribution === true && input?.nightGapSpacing === true;
  } catch (e) {
    return false;
  }
}
function remainderPriorityActive() {
  return activeStaff().some(
    st => st.nightRemainderPriority && st.type !== 'part' && st.nightShiftType !== 'none'
  );
}
function oldRemainderProof(meta) {
  return (
    !!meta &&
    meta.optimizationPolicy !== REMAINDER_POLICY &&
    (remainderPriorityActive() || !!meta.nightRemainder || !!meta.nightRemainderExceptions)
  );
}
function normalProofApplies(meta) {
  if (oldRemainderProof(meta)) return false;
  const s = schedule(),
    gap = s.nightGapSpacing !== false && usesNightGapSpacing(s.workSignature || meta?.signature);
  if (gap)
    return meta?.optimizationPolicy === (remainderPriorityActive() ? REMAINDER_POLICY : OPTIMIZATION_POLICY);
  return (
    state.archiveView &&
    [
      'quality-first-19',
      'quality-first-20',
      'quality-first-21',
      'quality-first-22',
      'quality-first-23',
      'quality-first-24',
      'quality-first-25',
      'quality-first-26'
    ].includes(meta?.optimizationPolicy)
  );
}
function hasTable() {
  return Object.values(schedule().assignments || {}).some(row => Object.keys(row || {}).length);
}
function workChanged() {
  return !state.archiveView && hasTable() && schedule().workSignature !== workInputSignature();
}
function checkWorkSnapshot(record, period) {
  if (record?.period !== period) throw Error('作業表の期間を確認してください。');
  return checkBackup({ schemaVersion: 4, staff: [], preferences: {}, schedules: {}, savedTables: [record] })
    .savedTables[0];
}
// 作業表の旧署名は当時の勤務条件を表示するためだけに照合する。
// 現在の署名・職員の一致判定と、最少証明の適用判定は変更しない。
function previousWorkKind(current, saved, auto) {
  if (typeof saved !== 'string') return null;
  const base = auto ? 'auto-rules-6:' : 'rules-3.104:';
  const legacy = auto ? 'auto-rules-3:' : 'rules-3.31:';
  const previous = auto
    ? [base, 'auto-rules-5:', 'auto-rules-4:']
    : [104, 103, 102, 101, 100, 99, 96, 95, 94, 73, 72, 65, 61, 59, 58, 56, 50, 49, 45, 44, 35].map(
        n => 'rules-3.' + n + ':'
      );
  const without = (text, key) => text.replace(',"' + key + '":true', '');
  const gap = 'overtimeGapTiers',
    period = 'periodBalance',
    trade = 'periodPreferenceTrade';
  // 夜勤間隔を含む世代。職員ID付きの同じ方式に限る。
  const noTrade = without(current, trade),
    noPeriod = without(current, period);
  if (
    [
      noTrade,
      without(noTrade, period),
      without(without(noTrade, period), gap),
      noPeriod,
      without(current, gap),
      without(noPeriod, gap)
    ].includes(saved)
  )
    return 'previous';

  // 夜勤間隔の導入前。新しい条件から順に外し、当時存在した組み合わせだけを照合する。
  const hasOldPrefix = current.startsWith(base);
  const prefix = [legacy, ...previous].find(p => saved.startsWith(p));
  if (hasOldPrefix && !prefix) return null;
  const canUsePrevious = !hasOldPrefix || prefix !== legacy;
  const target = hasOldPrefix ? base + saved.slice(prefix.length) : saved;
  function matches(text) {
    const noGap = without(text, gap),
      noBalance = without(noGap, period);
    return [text, noGap, noBalance, without(noBalance, trade)].some(
      v => v === target || v.split('|staff:')[0] === target
    );
  }
  let text = current;
  for (const key of ['nightGapSpacing', 'overtimeSpacing', 'abDistribution', 'staffingTargetFirst']) {
    text = without(text, key);
    if (canUsePrevious && matches(text)) return 'previous';
  }
  // 末尾の全体設定だけを外し、同名の職員別設定は残す。
  for (const field of [
    ',"maxConsecutiveOff":3',
    ',"partWeeklyLimit":false',
    ',"excludeNightFromConsecutive":true'
  ]) {
    text = withoutLastSetting(text, field);
    if (canUsePrevious && matches(text)) return 'previous';
  }
  for (const key of ['overtimeDistribution', 'nightDistribution', 'restCountBalance']) {
    text = without(text, key);
    if (canUsePrevious && matches(text)) return 'previous';
  }
  text = withoutLastSetting(text, ',"overtimeCycleLimit":true');
  if (!matches(text)) return null;
  // 方式固有の接頭辞で残っている旧入力は、従来と同じ連勤上限で復元する。
  return !hasOldPrefix || prefix === legacy ? 'legacy' : 'previous';
}
function withoutLastSetting(signature, field) {
  const boundary = signature.indexOf('|staff:');
  const end = boundary < 0 ? signature.length : boundary;
  const suffix = field + '}';
  return signature.endsWith(suffix, end)
    ? signature.slice(0, end - suffix.length) + '}' + signature.slice(end)
    : signature;
}
function ensureWorkSnapshot() {
  if (state.archiveView || state.busy || !hasTable()) return;
  const s = schedule(),
    payload = inputData(),
    auto = AutoRosterUI.active(),
    current = payload.signature,
    withoutIdentity = current.split('|staff:')[0],
    ids = Object.values(payload.map).sort(),
    rowIds = Object.keys(s.assignments).sort(),
    sameStaff = ids.length === rowIds.length && ids.every((id, i) => id === rowIds[i]);
  // 端数の優先順だけが変わった旧表は、入力と職員IDが完全一致する場合に限り改善の比較元にできる。
  if (
    sameStaff &&
    current.startsWith('rules-3.123:') &&
    ['3.104', '3.105', '3.118', '3.119'].some(
      v => s.workSignature === current.replace('rules-3.123:', `rules-${v}:`)
    )
  )
    s.workSignature = current;
  // 3.44までの署名は職員IDを含まない。条件と勤務の職員IDが両方一致する場合だけ移行する。
  if (s.workSignature === withoutIdentity && sameStaff) {
    s.workSignature = current;
    if (s.meta) s.meta.signature = current;
  }
  let kind;
  if (workChanged()) {
    if (s.workSnapshot || !sameStaff) return;
    kind = previousWorkKind(current, s.workSignature, auto);
    if (!kind) return;
  }
  const old = s.workSnapshot,
    record = auto
      ? AutoRosterUI.capture('作業中の公休表', 'work-' + key())
      : RosterStorage.capture(data, key(), '作業中の公休表', 'work-' + key());
  if (kind === 'legacy')
    record.staff = RosterStorage.snapshotStaff(data.staff, true).map(st => ({
      ...st,
      monthlyDaysOff: record.staff.find(v => v.id === st.id).monthlyDaysOff
    }));
  record.createdAt = old?.createdAt || record.createdAt;
  s.workSnapshot = record;
}
function withWorkingTable(fn) {
  return workChanged() && schedule().workSnapshot ? withSavedTable(schedule().workSnapshot, fn) : fn();
}
function prepareWorkSnapshots() {
  const before = { year: state.year, month: state.month, mode: state.mode };
  try {
    for (const [mode, tables] of [
      ['normal', data.schedules],
      ['auto', data.autoSchedules || {}]
    ])
      for (const period of Object.keys(tables)) {
        [state.year, state.month] = period.split('-').map(Number);
        state.mode = mode;
        ensureWorkSnapshot();
      }
  } finally {
    Object.assign(state, before);
  }
}
function ready() {
  const meta = metadata();
  return meta && ['OPTIMAL', 'FEASIBLE', 'VALID'].includes(meta.status);
}
function card(title) {
  const e = el('article', undefined, 'card');
  if (title) e.append(el('h2', title));
  return e;
}
function banner(text, kind = '') {
  return el('div', text, `banner ${kind}`);
}
function helpDetails(title, ...paragraphs) {
  const box = el('details');
  box.append(el('summary', title), ...paragraphs.map(text => el('p', text, 'small')));
  return box;
}
function field(text, control) {
  const label = el('label', text, 'field');
  label.append(control);
  return label;
}
function input(type, value, attrs = {}) {
  const e = el('input');
  e.type = type;
  e.value = value;
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  return e;
}
function select(entries, value) {
  const e = el('select');
  for (const [v, t] of entries) e.append(option(v, t));
  e.value = value;
  return e;
}
function modal(title) {
  $('dialog').setAttribute('aria-label', title);
  $('dialog').classList.remove('staff-dialog-shell', 'landscape-dialog');
  const d = $('dialog-body');
  d.replaceChildren();
  d.className = '';
  closeGuard = null;
  const row = el('div', undefined, 'dialog-heading');
  row.append(
    el('h2', title),
    button('閉じる', () => {
      if (!closeGuard || closeGuard()) $('dialog').close();
    })
  );
  d.append(row);
  if (!$('dialog').open) $('dialog').showModal();
  return d;
}
function setTab(t) {
  if (t !== 'schedule') savedUndo = null;
  if (t === 'schedule' || t === 'auto') state.mode = t === 'auto' ? 'auto' : 'normal';
  state.tab = t;
  state.reorder = false;
  state.error = null;
  render();
}
function render() {
  const s = schedule();
  ensureWorkSnapshot();
  if (s.workSignature && workChanged()) {
    if (!s.workSnapshot) RosterStorage.clearResult(s);
    clearTimeout(tableCheckTimer);
    tableCheck = null;
  }
  if (adjustmentUndo) canUndoAdjustment();
  // 完成表（作成時の条件を含む）が端末に残ってから、サーバーからの再受け取りを終了する。
  if (persistWork() && state.receivedJob) {
    BackgroundJob.clear(state.receivedJob);
    state.receivedJob = null;
  }
  const n = days();
  state.day = Math.min(n, Math.max(1, state.day));
  $('month').value = key();
  $('period-label').textContent = `${dateLabel(1).split('（')[0]} 〜 ${dateLabel(n).split('（')[0]}`;
  document.querySelector('.period').hidden = state.tab === 'saved';
  $('period-label').hidden = state.tab === 'saved';
  for (const b of document.querySelectorAll('[data-tab]')) {
    b.onclick = () => {
      if (!state.busy) setTab(b.dataset.tab);
    };
    if (b.dataset.tab === state.tab) b.setAttribute('aria-current', 'page');
    else b.removeAttribute('aria-current');
  }
  const view = $('view');
  view.replaceChildren();
  if (state.tab === 'staff') renderStaff(view);
  else if (state.tab === 'requests') renderRequests(view);
  else if (state.tab === 'saved') renderSaved(view);
  else if (state.tab === 'auto') AutoRosterUI.render(view);
  else renderSchedule(view);
  for (const e of document.querySelectorAll('button,input,select'))
    if (state.busy) e.disabled = e.id !== 'cancel-generation';
  notify(
    [state.storageError, ...Object.values(state.workStorageErrors || {}), state.error]
      .filter(Boolean)
      .join('／')
  );
}
function renderStaff(view) {
  const c = card('職員');
  c.classList.add('staff-card');
  const row = el('div', undefined, 'row staff-heading');
  row.append(
    el('p', `今期：${activeStaff().length}人 ／ 登録：${data.staff.length}人`, 'muted'),
    button('＋ 職員を追加', () => editStaff(), 'secondary')
  );
  c.append(row);
  if (!data.staff.length)
    c.append(el('p', 'まず職員を登録するか、以前のデータを読み込んでください。', 'muted'));
  for (const [i, st] of data.staff.entries()) {
    const r = el('div', undefined, 'staff-row staff-setting-row'),
      identity = el('div', undefined, 'staff-identity'),
      controls = el('div', undefined, 'staff-controls'),
      tools = el('div', undefined, 'staff-tools');
    if (!staffIncluded(st.id)) r.classList.add('not-in-period');
    const name = el('strong');
    name.append(el('span', st.name, 'staff-name-text'));
    identity.append(name);
    if (!staffIncluded(st.id)) identity.append(el('span', '対象外', 'badge participation-badge'));
    const offSetting = el('span', undefined, 'staff-days-off');
    offSetting.append(
      el('span', `公休${st.monthlyDaysOff}日`),
      el(
        'span',
        st.fixedDaysOff ? '固定' : '以上',
        `staff-days-off-mode ${st.fixedDaysOff ? 'staff-days-off-fixed' : 'staff-days-off-minimum'}`
      )
    );
    r.append(identity, offSetting);
    if (state.reorder) {
      const up = button('↑', () => moveStaff(i, -1), 'move'),
        down = button('↓', () => moveStaff(i, 1), 'move');
      up.setAttribute('aria-label', `${st.name}を上へ`);
      down.setAttribute('aria-label', `${st.name}を下へ`);
      up.disabled = i === 0;
      down.disabled = i === data.staff.length - 1;
      tools.append(up, down);
    } else tools.append(button('変更', () => editStaff(st)));
    controls.append(tools);
    r.append(controls);
    c.append(r);
  }
  if (data.staff.length > 1) {
    if (state.reorder)
      c.append(
        el(
          'p',
          '↑↓で、同じ区分内の並び順を変えられます。表ではA・B・C、未設定、パートの順にまとめます。',
          'muted'
        )
      );
    c.append(
      button(
        state.reorder ? '並び替えを終える' : '並び順を変える',
        () => {
          state.reorder = !state.reorder;
          render();
        },
        state.reorder ? 'primary wide' : 'wide'
      )
    );
  }
  view.append(c);
  if (!data.staff.length) view.append(button('以前のデータを読み込む', () => $('import').click(), 'wide'));
}
function moveStaff(i, delta) {
  const j = i + delta;
  if (j < 0 || j >= data.staff.length) return;
  const a = [...data.staff];
  [a[i], a[j]] = [a[j], a[i]];
  data.staff = a;
  save();
  render();
  const target = document
    .querySelectorAll('.staff-row')
    [j]?.querySelector(delta < 0 ? '.move' : '.move:nth-child(2)');
  if (target && !target.disabled) target.focus();
}
function editStaff(old) {
  const d = modal(old ? old.name : '職員を追加');
  d.classList.add('staff-edit-dialog', 'staff-settings');
  $('dialog').classList.add('staff-dialog-shell');
  const form = el('form'),
    st = old || {
      type: 'full',
      nightShiftType: 'none',
      monthlyDaysOff: 9,
      fixedDaysOff: true,
      maxConsecutive: 0,
      maxDaysPerWeek: 3
    };
  d.append(form);
  function group(title, ...controls) {
    const section = el('section', undefined, 'staff-group');
    section.append(el('h3', title), ...controls);
    form.append(section);
    return section;
  }
  function check(text, control, checked) {
    const label = el('label', text, 'check');
    control.checked = !!checked;
    label.prepend(control);
    return label;
  }
  const basics = el('details', undefined, 'staff-basics');
  basics.open = !old;
  const name = input('text', st.name || '', { required: '', maxlength: 40, autocomplete: 'off' });
  const type = select(
    [
      ['full', 'フルタイム'],
      ['part', 'パート']
    ],
    st.type
  );
  const team = select([['', '未設定'], ...TEAM_GROUPS], old ? staffTeamGroup(st) : ''),
    teamField = field('チーム（色）', team);
  const participation = input('checkbox', ''),
    start = input('time', st.startTime || '09:00'),
    end = input('time', st.endTime || '17:00');
  const hours = el('div', undefined, 'staff-hours');
  const extend = input('checkbox', ''),
    until = input('time', st.extensionEndTime || '16:00'),
    untilField = field('延長終了', until);
  hours.append(
    field('勤務開始', start),
    field('勤務終了', end),
    check('昼の必要人数を下回る時間帯は延長勤務', extend, st.extensionEndTime),
    untilField
  );
  basics.append(
    el('summary', '基本情報'),
    field('名前', name),
    field('勤務形態', type),
    teamField,
    hours,
    check('公休表に入れる', participation, !old || staffIncluded(st.id))
  );
  basics.addEventListener(
    'invalid',
    () => {
      basics.open = true;
    },
    true
  );
  form.append(basics);

  const off = input('number', st.monthlyDaysOff, { min: 0, max: 28, required: '' });
  const offMode = select(
    [
      ['minimum', '以上'],
      ['fixed', '固定']
    ],
    st.fixedDaysOff ? 'fixed' : 'minimum'
  );
  offMode.setAttribute('aria-label', '公休の扱い');
  const daysOff = el('div', undefined, 'staff-days');
  daysOff.append(field('公休日数', off), el('span', '日'), offMode);
  const rest = select(
    [
      ['0', '指定なし'],
      ['none', '連休なし'],
      ['1', '月1回以上'],
      ['2', '月2回以上']
    ],
    st.noConsecutiveRest ? 'none' : String(st.minConsecutiveRest || 0)
  );
  group('休み', daysOff, field('連休', rest));

  const dayType = select(Object.entries(DAYTYPE), st.dayShiftType || 'both');
  const night = select(
    [
      ['none', 'なし'],
      ['all', 'いつでも可'],
      ['weekday', '月〜木のみ可']
    ],
    st.nightShiftType
  );
  const flex = input('checkbox', ''),
    remainder = input('checkbox', '');
  const flexLabel = check('作成困難時は逆の日勤も可', flex, st.dayShiftFlexible);
  const remainderLabel = check('夜勤の端数を優先', remainder, st.nightRemainderPriority);
  const shifts = group('勤務の可否', field('日勤', dayType), flexLabel, field('夜勤', night), remainderLabel);

  const ot = select(
    [
      ['yes', '可'],
      ['no', '不可']
    ],
    st.canOvertime ? 'yes' : 'no'
  );
  const otMode = select(
    [
      ['guide', '目安で配分'],
      ['exact', '回数を指定']
    ],
    st.overtimeExact == null ? 'guide' : 'exact'
  );
  const otPreference = select(OvertimePreference.choices(), String(st.overtimePreference || 0));
  const otExact = select(
    Array.from({ length: 7 }, (_, i) => [String(i), i + '回ちょうど']),
    String(st.overtimeExact ?? 0)
  );
  const modeField = field('月の回数', otMode),
    guideField = field('配分', otPreference),
    exactField = field('指定回数', otExact);
  guideField.classList.add('staff-guide');
  const overtime = group('残業', field('残（通し）', ot), modeField, guideField, exactField);

  const cons = input('number', st.maxConsecutive || '', { min: 1, max: 6, placeholder: '自動（3日）' });
  const plus = input('checkbox', ''),
    single = input('checkbox', ''),
    noThreeEarly = input('checkbox', '');
  const noThreeEarlyLabel = check('A・A残の3連続を禁止', noThreeEarly, st.noThreeEarly);
  const limit = el('label', undefined, 'field'),
    limitTitle = el('span', '連勤上限');
  limitTitle.append(el('small', '夜勤除く'));
  limit.append(limitTitle, cons);
  group(
    '連勤',
    limit,
    check('月1回だけ上限＋1日', plus, st.allowConsecutivePlus1),
    check('1日だけの出勤を避ける', single, st.avoidIsolatedWork),
    noThreeEarlyLabel
  );

  const actions = el('div', undefined, 'dialog-save'),
    error = el('p', '', 'danger'),
    submit = el('button', '保存する', 'primary wide');
  error.setAttribute('role', 'alert');
  submit.type = 'submit';
  actions.append(error, submit);
  form.append(actions);
  function showError(message) {
    error.textContent = message;
  }
  function switchType() {
    const part = type.value === 'part';
    teamField.hidden = shifts.hidden = overtime.hidden = noThreeEarlyLabel.hidden = part;
    hours.hidden = start.disabled = end.disabled = extend.disabled = !part;
    untilField.hidden = until.disabled = !part || !extend.checked;
    flexLabel.hidden = dayType.value === 'both';
    remainderLabel.hidden = night.value === 'none';
    modeField.hidden = otMode.disabled = ot.value !== 'yes' || part;
    exactField.hidden = otExact.disabled = otMode.disabled || otMode.value !== 'exact';
    guideField.hidden = otPreference.disabled = otMode.disabled || otMode.value !== 'guide';
  }
  extend.onchange =
    type.onchange =
    dayType.onchange =
    night.onchange =
    ot.onchange =
    otMode.onchange =
      switchType;
  switchType();
  form.onsubmit = e => {
    e.preventDefault();
    const part = type.value === 'part',
      canOvertime = !part && ot.value === 'yes';
    if (part && (!start.value || !end.value || start.value >= end.value)) {
      basics.open = true;
      start.focus();
      showError('勤務開始と終了の時間を確認してください。');
      return;
    }
    let teamName;
    try {
      teamName = checkTeamGroup(team.value);
      if (teamName === undefined) throw Error('チームを選んでください。');
    } catch (e) {
      basics.open = true;
      showError(e.message);
      return;
    }
    if (part && extend.checked && (!until.value || until.value <= end.value)) {
      basics.open = true;
      until.focus();
      showError('延長終了は勤務終了より後にしてください。');
      return;
    }
    const participationChanged = !!old && participation.checked !== staffIncluded(old.id);
    const record = {
      id: old?.id || `staff_${crypto.randomUUID()}`,
      name: name.value.trim(),
      team: st.team || '',
      teamGroup: teamName,
      excludedByDefault: old && !participationChanged ? !!old.excludedByDefault : !participation.checked,
      type: type.value,
      dayShiftType: part ? 'both' : dayType.value,
      noThreeEarly: !part && noThreeEarly.checked,
      dayShiftFlexible: !part && dayType.value !== 'both' && flex.checked,
      monthlyDaysOff: Number(off.value),
      fixedDaysOff: offMode.value === 'fixed',
      minConsecutiveRest: rest.value === 'none' ? 0 : Number(rest.value),
      noConsecutiveRest: rest.value === 'none',
      avoidIsolatedWork: single.checked,
      nightRemainderPriority: !part && night.value !== 'none' && remainder.checked,
      excludeNightFromConsecutive: !!st.excludeNightFromConsecutive,
      nightShiftType: part ? 'none' : night.value,
      canOvertime,
      overtimeExact: canOvertime && otMode.value === 'exact' ? Number(otExact.value) : null,
      overtimePreference: canOvertime ? Number(otPreference.value) : 0,
      maxConsecutive: Number(cons.value),
      allowConsecutivePlus1: plus.checked,
      maxDaysPerWeek: st.maxDaysPerWeek || 3,
      ...(part && extend.checked ? { extensionEndTime: until.value } : {}),
      ...(part
        ? { startTime: start.value, endTime: end.value }
        : Object.fromEntries(
            ['startTime', 'endTime'].filter(f => old?.[f] !== undefined).map(f => [f, old[f]])
          ))
    };
    if (!record.name) {
      basics.open = true;
      name.focus();
      showError('名前を入力してください。');
      return;
    }
    prepareWorkSnapshots();
    const beforeData = clone(data);
    if (old) data.staff = data.staff.map(s => (s.id === old.id ? record : s));
    else if (data.staff.length < 40) data.staff = [...data.staff, record];
    else {
      showError('登録できる職員は40人までです。');
      return;
    }
    if (participationChanged || (!old && !participation.checked))
      applyStaffInclusion(record.id, participation.checked);
    if (!save()) {
      data = beforeData;
      showError(state.storageError || '保存できませんでした。');
      return;
    }
    $('dialog').close();
    render();
  };
  if (old)
    basics.append(
      button(
        'この職員を削除',
        () => {
          if (confirm(`${old.name}さんを職員一覧から削除しますか？過去のデータは書き出しに残ります。`)) {
            data.staff = data.staff.filter(s => s.id !== old.id);
            save();
            $('dialog').close();
            render();
          }
        },
        'plain wide danger'
      )
    );
}
function calendar(selected, onToggle) {
  const grid = el('div', undefined, 'calendar');
  for (const w of '日月火水木金土') grid.append(el('span', w, 'weekday'));
  for (let i = 0; i < dateAt(1).getUTCDay(); i++) grid.append(el('span'));
  for (let d = 1; d <= days(); d++) {
    const dt = dateAt(d),
      b = button(String(dt.getUTCDate()), () => onToggle(d));
    b.setAttribute('aria-label', dateLabel(d));
    b.setAttribute('aria-pressed', selected.includes(d) ? 'true' : 'false');
    if (d === 1 || dt.getUTCDate() === 1) b.prepend(el('small', `${dt.getUTCMonth() + 1}月`));
    grid.append(b);
  }
  return grid;
}
// 日ごとに通常の希望を一つ、または除外希望を複数保存する。
function checkExcludedShifts(s, period) {
  if (s.excludedShifts === undefined) return;
  const mapping = v => v && typeof v === 'object' && !Array.isArray(v);
  const n = new Date(Date.UTC(Number(period.slice(0, 4)), Number(period.slice(5)), 0)).getUTCDate();
  if (!mapping(s.excludedShifts)) throw Error('除外希望のデータを確認してください。');
  for (const [id, row] of Object.entries(s.excludedShifts)) {
    if (!mapping(row)) throw Error('除外希望の職員を確認してください。');
    for (const [d, list] of Object.entries(row)) {
      if (
        !/^[1-9]\d?$/.test(d) ||
        Number(d) > n ||
        !Array.isArray(list) ||
        !list.length ||
        list.some(k => typeof k !== 'string' || !Object.hasOwn(SHIFT, k)) ||
        new Set(list).size !== list.length ||
        s.requests[id]?.includes(Number(d)) ||
        s.shiftRequests?.[id]?.[d]
      )
        throw Error('除外希望の日付と勤務を確認してください。');
    }
  }
}
function exclusionsAt(id, day, s = schedule()) {
  return s.excludedShifts?.[id]?.[day] || [];
}
function exclusionText(list) {
  return list.map(k => LONG[k]).join('・') + 'にしない';
}
function exclusionChoices(st) {
  const keys =
    st.type === 'part' ? ['part', 'off'] : ['early', 'late', 'overtime', 'night', 'nightOff', 'off'];
  const existing = new Set(Object.values(schedule().excludedShifts?.[st.id] || {}).flat());
  return [...new Set([...keys, ...existing])].map(k => ['exclude-' + k, LONG[k] + 'にしない']);
}
function requestAt(id, day, s = schedule()) {
  return (s.requests[id] || []).includes(day)
    ? paidLeaveAt(id, day, s)
      ? 'paidLeave'
      : 'off'
    : s.shiftRequests?.[id]?.[day];
}
function requestCount(id) {
  return (
    Object.keys(schedule().excludedShifts?.[id] || {}).length +
    (schedule().requests[id] || []).length +
    Object.keys(schedule().shiftRequests?.[id] || {}).length
  );
}
function historyValues(id) {
  const values = schedule().history?.[id];
  return Array.isArray(values) && [5, 7].includes(values.length) && values.every(v => Object.hasOwn(SHIFT, v))
    ? values
    : null;
}
function requestStatus(id) {
  const n = requestCount(id);
  return schedule().requestReviewed?.[id] === true ? (n ? '入力済み' : '希望なし') : '未確認';
}
function requestOverride(st, day, kind) {
  if (st.type === 'part') return false;
  if (kind === 'early') return st.dayShiftType === 'late';
  if (kind === 'late') return st.dayShiftType === 'early';
  if (kind === 'overtime') return !st.canOvertime;
  if (kind === 'night')
    return (
      st.nightShiftType === 'none' ||
      (st.nightShiftType === 'weekday' && day != null && ![1, 2, 3, 4].includes(dateAt(day).getUTCDay()))
    );
  return false;
}
// 手直しの例外は完成表にだけ保持し、希望入力・固定・自動作成には混ぜない。
function manualException(st, day, shift, s) {
  return requestOverride(st, day, shift) && s.shiftRequests?.[st.id]?.[day] !== shift;
}
function manualEntries() {
  const s = schedule(),
    entries = [];
  if (!s.manualOverrides) return entries;
  for (const st of activeStaff()) {
    for (const [key, shift] of Object.entries(s.manualOverrides[st.id] || {})) {
      const day = Number(key);
      if (s.assignments[st.id]?.[day] === shift && manualException(st, day, shift, s))
        entries.push({ st, day, shift });
    }
  }
  return entries;
}
function manualNotice(entries) {
  const box = resultReport('手直しの例外 ' + entries.length + '件', 'warning', '例外');
  const list = el('ul');
  const ctx = ExceptionAnalysis.context();
  for (const { st, day, shift } of entries) {
    const li = el('li', st.name + ' ' + dateLabel(day) + '：' + LONG[shift]);
    li.append(ExceptionAnalysis.controls(ctx, { code: 'manual', staff: ctx.ids.get(st.id), day }));
    list.append(li);
  }
  box.append(list, el('p', 'この表だけの例外です。再作成や自動調整には引き継ぎません。', 'small'));
  return box;
}
function requestChoices(st) {
  const choices = [
    ['off', '希望休'],
    ['paidLeave', '有給（公休日数に含む）']
  ];
  if (st.type === 'part') return [...choices, ['part', '希望出勤：P（設定した勤務時間）']];
  for (const [kind, label] of [
    ['early', '希望出勤：A（早出）'],
    ['late', '希望出勤：B（遅出）'],
    ['overtime', '希望出勤：残（通し）'],
    ['night', '希望夜勤']
  ]) {
    const note = requestOverride(st, null, kind)
      ? ' ※例外'
      : kind === 'night' && st.nightShiftType === 'weekday'
        ? '（金〜日※）'
        : '';
    choices.push([kind, label + note]);
  }
  return choices;
}
// 先に記号を選び、日付を続けて押せる共通の入力ボタン。
function inputButtons(label, entries, selected, onPick, { clearable = true } = {}) {
  const box = el('div', undefined, 'input-buttons');
  box.setAttribute('role', 'group');
  box.setAttribute('aria-label', label);
  const choices = clearable ? [...entries, ['clear', '消す']] : entries;
  for (const [kind, title] of choices) {
    const exclude = kind.startsWith('exclude-'),
      key = exclude ? kind.slice(8) : kind;
    const mark =
      key === 'clear'
        ? '消す'
        : key === 'paidLeave'
          ? '有給'
          : title === '希望休'
            ? '希望休'
            : key === 'nightOff'
              ? '明'
              : key === 'off' && title.startsWith('有（')
                ? '有'
                : SHIFT[key];
    const text = (exclude ? '×' : '') + mark + (title.includes('※') ? '※' : '');
    const b = button(text, () => {
      for (const item of box.children) item.setAttribute('aria-pressed', String(item === b));
      onPick(kind);
    });
    b.value = kind;
    b.setAttribute('aria-label', title);
    b.setAttribute('title', title);
    b.setAttribute('aria-pressed', String(kind === selected));
    if (title.includes('※')) b.setAttribute('data-exception', 'true');
    box.append(b);
  }
  return box;
}
function toggleRequest(id, day, kind) {
  const s = schedule(),
    before = clone(s);
  if (!changeRequest(s, id, day, kind)) return false;
  s.requestReviewed ??= {};
  s.requestReviewed[id] = false;
  if (!save()) {
    data.schedules[key()] = before;
    render();
    return false;
  }
  render();
  return true;
}
function changeRequest(s, id, day, kind) {
  const remove = kind === 'clear' || requestAt(id, day, s) === kind;
  const previous = exclusionsAt(id, day, s);
  const clear = kind === 'clear',
    excluding = kind.startsWith('exclude-');
  if (clear && !previous.length && !requestAt(id, day, s)) return true;
  if (!clear && (excluding ? requestAt(id, day, s) : previous.length)) return false;
  if (excluding || (clear && previous.length)) {
    const shift = kind.slice(8);
    const next = clear
      ? []
      : previous.includes(shift)
        ? previous.filter(k => k !== shift)
        : [...previous, shift].sort();
    if (next.length) {
      s.excludedShifts ??= {};
      s.excludedShifts[id] ??= {};
      s.excludedShifts[id][day] = next;
    } else {
      delete s.excludedShifts[id][day];
      if (!Object.keys(s.excludedShifts[id]).length) delete s.excludedShifts[id];
      if (!Object.keys(s.excludedShifts).length) delete s.excludedShifts;
    }
  } else {
    s.requests[id] = (s.requests[id] || []).filter(d => d !== day);
    if (s.shiftRequests?.[id]) delete s.shiftRequests[id][day];
    if (s.paidLeave?.[id]) {
      const rest = s.paidLeave[id].filter(d => d !== day);
      if (rest.length) s.paidLeave[id] = rest;
      else delete s.paidLeave[id];
      if (!Object.keys(s.paidLeave).length) delete s.paidLeave;
    }
    if (!remove) {
      if (kind === 'off' || kind === 'paidLeave') {
        s.requests[id].push(day);
        if (kind === 'paidLeave') {
          s.paidLeave ??= {};
          s.paidLeave[id] ??= [];
          s.paidLeave[id].push(day);
          s.paidLeave[id].sort((a, b) => a - b);
        }
      } else {
        s.shiftRequests ??= {};
        s.shiftRequests[id] ??= {};
        s.shiftRequests[id][day] = kind;
      }
    }
    s.requests[id].sort((a, b) => a - b);
  }
  return true;
}
function requestCalendar(id, kind, s, onToggle) {
  const st = data.staff.find(s => s.id === id);
  const grid = el('div', undefined, 'calendar request-calendar');
  for (const w of '日月火水木金土') grid.append(el('span', w, 'weekday'));
  for (let i = 0; i < dateAt(1).getUTCDay(); i++) grid.append(el('span'));
  for (let d = 1; d <= days(); d++) {
    const dt = dateAt(d),
      wish = requestAt(id, d, s),
      excluded = exclusionsAt(id, d, s),
      b = button(
        String(dt.getUTCDate()),
        () => onToggle(d),
        excluded.length ? 'wish-excluded' : wish ? 'wish-' + wish : ''
      );
    const exception = requestOverride(st, d, wish);
    const preview = kind === 'night' && st.nightShiftType === 'weekday' && requestOverride(st, d, kind);
    if (exception || preview) b.setAttribute('data-request-exception', exception ? 'entered' : 'preview');
    b.setAttribute(
      'aria-label',
      dateLabel(d) +
        (excluded.length
          ? '：' + exclusionText(excluded)
          : wish
            ? '：' + (wish === 'paidLeave' ? '有給' : wish === 'off' ? '希望休' : LONG[wish])
            : '') +
        (exception ? '（例外勤務）' : preview ? '（例外可）' : '')
    );
    b.setAttribute(
      'aria-pressed',
      wish === kind || (kind.startsWith('exclude-') && excluded.includes(kind.slice(8))) ? 'true' : 'false'
    );
    if (d === 1 || dt.getUTCDate() === 1) b.prepend(el('small', `${dt.getUTCMonth() + 1}月`));
    b.setAttribute('data-request-day', String(d));
    b.append(
      el(
        'span',
        excluded.length
          ? '×' + excluded.map(k => (k === 'nightOff' ? '明' : SHIFT[k])).join('')
          : wish === 'paidLeave'
            ? '有'
            : wish
              ? SHIFT[wish]
              : '・',
        'request-mark'
      )
    );
    if (exception) b.append(el('small', '※', 'request-exception-mark'));
    grid.append(b);
  }
  return grid;
}
// 入力完了までは本人の希望だけを下書きにし、計算条件と保存データに触れない。
function editRequests(id) {
  const st = data.staff.find(s => s.id === id);
  if (!st) return;
  state.reqStaff = id;
  const period = key(),
    choices = requestChoices(st),
    negative = exclusionChoices(st);
  if (!choices.some(([v]) => v === state.requestType)) state.requestType = 'off';
  const d = modal(st.name + 'さんの希望入力');
  d.className = 'staff-edit-dialog request-edit-dialog';
  $('dialog').classList.add('staff-dialog-shell');
  const counts = el('p', '', 'request-counts'),
    mode = el('div'),
    calendarBox = el('div'),
    profile = el('p', '', 'muted'),
    error = el('p', '', 'danger');
  error.setAttribute('role', 'alert');
  const fields = ['requests', 'paidLeave', 'shiftRequests', 'excludedShifts'];
  const draft = { requests: {} },
    source = schedule();
  for (const field of fields)
    if (source[field]?.[id] !== undefined) draft[field] = { [id]: clone(source[field][id]) };
  const initialLeave = (source.fairnessExcludedStaff || []).includes(id);
  let excluding = false,
    onLeave = initialLeave;
  const draftKey = () =>
    JSON.stringify([
      draft.requests[id] || [],
      draft.paidLeave?.[id] || [],
      draft.shiftRequests?.[id] || {},
      draft.excludedShifts?.[id] || {},
      onLeave
    ]);
  const initial = draftKey();
  closeGuard = () =>
    draftKey() === initial || confirm('保存していない入力があります。閉じると入力が消えます。閉じますか？');
  function showButtons() {
    mode.replaceChildren(
      inputButtons(
        excluding ? '除外希望' : '希望勤務',
        excluding ? negative : choices,
        state.requestType,
        kind => {
          if (!valid()) return;
          state.requestType = kind;
          error.textContent = '';
          draw();
        }
      )
    );
  }
  const switchMode = button(
    '除外希望を入力',
    () => {
      if (!valid()) return;
      excluding = !excluding;
      state.requestType = (excluding ? negative : choices)[0][0];
      error.textContent = '';
      showButtons();
      draw();
    },
    'secondary wide'
  );
  const valid = () => {
    if (key() === period && data.staff.some(s => s.id === id)) return true;
    $('dialog').close();
    return false;
  };
  const leave = input('checkbox', ''),
    leaveLabel = el('label', '長期休暇（今期だけ公休の比較から外す）', 'check request-leave');
  leave.setAttribute('aria-label', st.name + 'さん：長期休暇（今期だけ公休の比較から外す）');
  leaveLabel.prepend(leave);
  leave.onchange = () => {
    if (valid()) onLeave = leave.checked;
  };
  const complete = button(
    '入力完了',
    () => {
      if (!valid()) return;
      const before = clone(data);
      prepareWorkSnapshots();
      const s = schedule();
      for (const field of fields) {
        if (draft[field]?.[id] !== undefined) {
          s[field] ??= {};
          s[field][id] = clone(draft[field][id]);
        } else if (s[field]?.[id] !== undefined) {
          delete s[field][id];
          if (field !== 'requests' && !Object.keys(s[field]).length) delete s[field];
        }
      }
      if (onLeave !== initialLeave) {
        s.fairnessExcludedStaff = (s.fairnessExcludedStaff || []).filter(v => v !== id);
        if (onLeave) s.fairnessExcludedStaff.push(id);
      }
      s.requestReviewed ??= {};
      s.requestReviewed[id] = true;
      if (!save()) {
        data = before;
        error.textContent = state.storageError || '保存できませんでした。';
        render();
        return;
      }
      closeGuard = null;
      $('dialog').close();
      render();
      toast(st.name + 'さんの希望を確認しました');
    },
    'primary wide'
  );
  function draw(focusDay) {
    if (!valid()) return;
    const s = draft,
      off = (s.requests[id] || []).length,
      paid = (s.paidLeave?.[id] || []).length,
      work = Object.values(s.shiftRequests?.[id] || {}),
      night = work.filter(v => v === 'night').length;
    leave.checked = onLeave;
    counts.textContent = `希望休：${off - paid}日 ／ 有給：${paid}日 ／ 希望出勤：${work.length - night}日 ／ 希望夜勤：${night}日 ／ 除外：${Object.keys(s.excludedShifts?.[id] || {}).length}日`;
    switchMode.textContent = excluding ? '通常の希望に戻る' : '除外希望を入力';
    const otProfile =
      st.type !== 'part' && (st.canOvertime || work.includes('overtime')) ? overtimeProfile(st, draft) : null;
    profile.hidden = !otProfile?.proportional;
    profile.textContent = otProfile?.proportional
      ? `今期の出勤できる日数は${otProfile.available}日です。残は月${otProfile.cap}回まで。${st.canOvertime ? '残業は出勤日数の比率で比べます。' : ''}`
      : '';
    calendarBox.replaceChildren(
      requestCalendar(id, state.requestType, draft, day => {
        if (!valid()) return;
        if (
          state.requestType !== 'clear' &&
          ((excluding && requestAt(id, day, draft)) || (!excluding && exclusionsAt(id, day, draft).length))
        ) {
          error.textContent =
            dateLabel(day) + 'は' + (excluding ? '通常の希望' : '除外希望') + 'を先に解除してください。';
          return;
        }
        changeRequest(draft, id, day, state.requestType);
        error.textContent = '';
        draw(day);
      })
    );
    if (focusDay)
      calendarBox.querySelector?.(`[data-request-day="${focusDay}"]`)?.focus({ preventScroll: true });
  }
  d.append(counts);
  if (!staffIncluded(id)) d.append(el('p', '今期対象外', 'muted'));
  showButtons();
  d.append(switchMode, mode, error, calendarBox, profile, leaveLabel, complete);
  draw();
}
function renderRequests(view) {
  const c = card('希望・前期');
  c.classList.add('staff-card', 'requests-card');
  if (!data.staff.length) {
    c.append(
      el('p', '職員を登録してから入力します。'),
      button('職員を登録する', () => setTab('staff'), 'primary wide')
    );
    view.append(c);
    return;
  }
  const s = schedule(),
    active = activeStaff(),
    done = active.filter(st => s.requestReviewed?.[st.id] === true).length,
    previousDone = active.filter(st => historyValues(st.id)).length;
  c.append(
    el('p', `希望 ${done}/${active.length}人 ／ 前期 ${previousDone}/${active.length}人`, 'muted'),
    button('前期の表から取り込む', historyImportDialog, 'wide')
  );
  if (historyNightWarnings().length)
    c.append(el('p', '「要」の職員は前期の夜勤・明け・公休の並びを確認してください。', 'danger'));
  for (const st of data.staff) {
    const included = staffIncluded(st.id),
      row = el('div', undefined, 'staff-row' + (included ? '' : ' not-in-period')),
      heading = el('div', undefined, 'request-heading'),
      name = el('strong');
    name.append(el('span', st.name, 'staff-name-text'));
    heading.append(name);
    if (!included) heading.append(el('span', '対象外', 'badge request-status'));
    const controls = el('div', undefined, 'staff-controls'),
      requestDone = s.requestReviewed?.[st.id] === true,
      requestMark = requestDone ? '済' : '未',
      past = historyValues(st.id),
      historyMark = !past ? '未' : historyNightConflicts(past).length ? '要' : '済';
    for (const [kind, title, mark, description, open] of [
      ['requests', '希望', requestMark, requestStatus(st.id), () => editRequests(st.id)],
      [
        'history',
        '前期',
        historyMark,
        historyMark === '要'
          ? '夜勤・明け・公休の並びを要確認'
          : historyMark === '済'
            ? '入力済み'
            : '未入力',
        () => editHistory(st.id)
      ]
    ]) {
      const entry = button('', open, 'request-entry'),
        status = el('span', mark, 'input-state ' + (mark === '済' ? 'input-done' : 'input-pending'));
      status.setAttribute('aria-hidden', 'true');
      entry.append(el('span', title), status);
      entry.setAttribute('data-input-kind', kind);
      entry.setAttribute(
        'aria-label',
        `${st.name}さんの${title}入力：${description}${included ? '' : '（今期対象外）'}`
      );
      controls.append(entry);
    }
    row.append(heading, controls);
    c.append(row);
  }
  view.append(c);
}

function needsAt(day) {
  return schedule().dailyRequiredStaff?.[day] || data.preferences.staffing.requiredStaff;
}
function canReduce(day) {
  return (
    dateAt(day).getUTCDay() === 0 &&
    !Object.hasOwn(schedule().dailyRequiredStaff || {}, day) &&
    data.preferences.staffing.maxReducedSundays > 0
  );
}
function sundaySlots() {
  return data.preferences.staffing.sundayReductionSlots ?? [0, 1];
}
function minimumNeedsAt(day) {
  return needsAt(day).map((v, i) => (canReduce(day) && sundaySlots().includes(i) ? Math.max(0, v - 1) : v));
}
function reducedSundayDays() {
  const list = [];
  for (let d = 1; d <= days(); d++) {
    const c = countsAt(d),
      need = needsAt(d),
      benefit = sundaySlots().filter(i => c[i] < need[i]).length;
    if (canReduce(d) && benefit) list.push({ day: d, benefit });
  }
  return list.sort((a, b) => b.benefit - a.benefit || a.day - b.day).map(v => v.day);
}
function effectiveNeedsAt(day) {
  return reducedSundayDays().slice(0, data.preferences.staffing.maxReducedSundays).includes(day)
    ? minimumNeedsAt(day)
    : needsAt(day);
}
function staffingReference() {
  const table = el('table'),
    head = el('tr');
  ['日付', '朝7:00', '昼10:00', '夕17:45'].forEach(t => head.append(el('th', t)));
  table.append(head);
  for (let d = 1; d <= days(); d++) {
    const row = el('tr'),
      need = needsAt(d),
      low = minimumNeedsAt(d);
    row.append(el('th', dateLabel(d)));
    need.forEach((v, i) => row.append(el('td', low[i] === v ? `${v}人` : `${low[i]}〜${v}人`)));
    table.append(row);
  }
  const sc = el('div', undefined, 'scroll');
  sc.append(table);
  return sc;
}
function editStaffing(focusDay) {
  const box = modal('必要人数の確認・変更'),
    form = el('form'),
    cfg = normalizeStaffing(data.preferences.staffing),
    draft = clone(schedule().dailyRequiredStaff || {}),
    regular = cfg.requiredStaff.map(v => input('number', v, { min: 0, max: 40, required: '' })),
    budget = input('number', cfg.maxReducedSundays, { min: 0, max: 5, required: '' }),
    error = el('p', '', 'danger');
  error.setAttribute('role', 'alert');
  box.append(form);
  form.append(el('p', '通常の人数は全期間に共通です。日付ごとの変更は今期だけです。', 'muted'));
  ['朝7:00', '昼10:00', '夕17:45'].forEach((t, i) => form.append(field(`${t}の必要人数`, regular[i])));
  form.append(field('人数を減らせる日曜の上限（0〜5日）', budget));
  const group = el('fieldset', undefined, 'sunday-slots');
  group.append(el('legend', '日曜に1人減らせる時間帯'));
  const checks = ['朝 7:00', '昼 10:00', '夕 17:45'].map((title, i) => {
    const check = input('checkbox', ''),
      label = el('label', title, 'check');
    check.checked = (cfg.sundayReductionSlots ?? [0, 1]).includes(i);
    label.prepend(check);
    group.append(label);
    return check;
  });
  group.append(
    el('p', '複数選択できます。同じ日曜に何枠減らしても1日と数えます。上限が0日なら減らしません。', 'muted')
  );
  function syncSundaySlots() {
    group.disabled = Number(budget.value) === 0;
  }
  budget.oninput = syncSundaySlots;
  syncSundaySlots();
  form.append(group);
  const special = el('details'),
    dates = select(
      Array.from({ length: days() }, (_, i) => [String(i + 1), dateLabel(i + 1)]),
      String(state.day)
    ),
    enabled = input('checkbox', ''),
    label = el('label', 'この日だけ人数を変える', 'check'),
    daily = cfg.requiredStaff.map(v => input('number', v, { min: 0, max: 40, required: '' }));
  label.prepend(enabled);
  special.append(el('summary', '日付ごとに人数を変える'), field('日付', dates), label);
  ['朝', '昼', '夕'].forEach((t, i) => special.append(field(`${t}の必要人数`, daily[i])));
  special.append(el('p', 'この日に設定した人数はそのまま必要です。日曜の自動緩和は使いません。', 'muted'));
  function sync() {
    enabled.checked = Object.hasOwn(draft, dates.value);
    const row = draft[dates.value] || regular.map(e => Number(e.value));
    daily.forEach((e, i) => {
      e.value = row[i];
      e.disabled = !enabled.checked;
    });
  }
  if (Number.isInteger(focusDay)) {
    special.open = true;
    dates.value = String(focusDay);
  }
  dates.onchange = sync;
  enabled.onchange = () => {
    if (enabled.checked) draft[dates.value] = regular.map(e => Number(e.value));
    else delete draft[dates.value];
    sync();
  };
  daily.forEach(
    e =>
      (e.oninput = () => {
        draft[dates.value] = daily.map(v => Number(v.value));
      })
  );
  sync();
  form.append(special, error);
  const submit = el('button', '保存する', 'primary wide');
  submit.type = 'submit';
  form.append(submit);
  form.onsubmit = e => {
    e.preventDefault();
    try {
      const next = normalizeStaffing({
        requiredStaff: regular.map(v => Number(v.value)),
        maxReducedSundays: Number(budget.value),
        sundayReductionSlots:
          Number(budget.value) === 0 && !checks.some(c => c.checked)
            ? cfg.sundayReductionSlots
            : checks.flatMap((c, i) => (c.checked ? [i] : []))
      });
      for (const row of Object.values(draft)) normalizeStaffing({ requiredStaff: row });
      const oldCfg = data.preferences.staffing,
        s = schedule(),
        oldDaily = s.dailyRequiredStaff;
      data.preferences.staffing = next;
      s.dailyRequiredStaff = draft;
      if (!save()) {
        data.preferences.staffing = oldCfg;
        if (oldDaily === undefined) delete s.dailyRequiredStaff;
        else s.dailyRequiredStaff = oldDaily;
        error.textContent = state.storageError;
        return;
      }
      $('dialog').close();
      render();
    } catch (e) {
      error.textContent = e.message;
    }
  };
  const ref = el('details');
  ref.append(
    el('summary', '今期の日ごとの必要人数を見る'),
    el(
      'p',
      '範囲表示の日曜は、設定した日数まで少ない人数を選べます。保存前の変更はここには反映されません。',
      'muted'
    ),
    staffingReference()
  );
  box.append(ref);
  if (Number.isInteger(focusDay)) dates.focus();
}
const SHIFT_SPANS = {
  early: [420, 960],
  late: [570, 1110],
  overtime: [420, 1110],
  night: [1020, 1440],
  nightOff: [0, 540]
};
function timeMinutes(value) {
  const [h, m] = value.split(':').map(Number);
  return h * 60 + m;
}
function regularSpan(st, shift) {
  if (shift === 'part' && st.type === 'part' && st.startTime && st.endTime)
    return [timeMinutes(st.startTime), timeMinutes(st.endTime)];
  return SHIFT_SPANS[shift];
}
function countsAt(day) {
  const counts = [0, 0, 0],
    rows = schedule().assignments;
  for (const st of activeStaff()) {
    const span = regularSpan(st, rows[st.id]?.[day]);
    if (span) [420, 600, 1065].forEach((t, i) => (counts[i] += Number(span[0] <= t && t < span[1])));
  }
  return counts;
}
// 連続する日付をまとめて「9月18日（金）〜9月20日（日）」のように示す。
function daySpans(list) {
  const out = [];
  let a = null,
    b = null;
  for (const d of [...list].sort((x, y) => x - y)) {
    if (b !== null && d === b + 1) b = d;
    else {
      if (a !== null) out.push(a === b ? dateLabel(a) : `${dateLabel(a)}〜${dateLabel(b)}`);
      a = b = d;
    }
  }
  if (a !== null) out.push(a === b ? dateLabel(a) : `${dateLabel(a)}〜${dateLabel(b)}`);
  return out.join('、');
}
// 夜勤の未配置日は診断候補の一例。最少日数を証明しても日付ごとの可否は分からない。
function diagnosisIssues(d, map) {
  if (d?.status !== 'EXPLAINED') return null;
  const name = id => data.staff.find(st => st.id === map[id])?.name || '職員',
    kind = {
      excludeShift: w => '除外希望「' + exclusionText([w.shift]) + '」',
      request: w => (paidLeaveAt(map[w.staff], w.day) ? '有給' : '希望休'),
      shiftRequest: w => `希望勤務「${LONG[w.shift] || w.shift}」`,
      locked: w => `固定した勤務「${LONG[w.shift] || w.shift}」`
    },
    nights = d.missingNights || [],
    wishes = d.droppedWishes || [],
    rests = d.restShortfalls || [],
    items = [];
  if (nights.length) {
    items.push(
      `この候補で夜勤が未配置の日：${daySpans(nights)}。配置を変えると、未配置の日が変わる場合があります。`
    );
    if (wishes.length) items.push(`この候補で外した希望・固定は次の${wishes.length}件です。`);
  }
  for (const w of wishes) items.push(`${name(w.staff)} ${dateLabel(w.day)}の${kind[w.kind]?.(w) || '希望'}`);
  for (const r of rests)
    items.push(
      `${name(r.staff)}：連休${r.required}回必要ですが、希望・固定を優先した確認では${r.actual}回（${r.missing}回不足）。連休の回数や希望・固定を見直してください。`
    );
  if (!items.length) return null;
  const lead = nights.length
    ? d.proven === true
      ? `今回の診断条件では、夜勤の不足は最少で${nights.length}日です。`
      : `診断候補では夜勤が${nights.length}日不足しています。不足日数をさらに減らせるかは未確認です。`
    : rests.length
      ? '希望・固定・夜勤・連休の条件がぶつかっています。' +
        (d.proven ? 'この優先順での不足回数の最少を確認しました。' : '不足をさらに減らせるかは未確認です。')
      : `診断候補では次の${wishes.length}件を外しました${d.proven ? '（診断条件で最少）' : ''}。人数不足まで解消するとは限りません。`;
  return { lead, items };
}
// 中間ルールの例外を1件ずつ説明する。
function exceptionText(e, map) {
  const name = data.staff.find(s => s.id === map[e.staff])?.name || '職員';
  if (e.code === 'rest_streak')
    return `${name} ${dateLabel(e.start)}〜${dateLabel(e.end)}：${e.end - e.start + 1}連休（3日まで・自動配置を含む上限超え${e.count}日分）`;
  if (e.code === 'isolated_work')
    return `${name} ${dateLabel(e.workDay ?? e.day)}：1日だけの出勤（公→出勤→公${e.workDay === 0 ? '、翌日は今期の初日' : ''}）`;
  if (e.code === 'consecutive')
    return `${name} ${dateLabel(e.day)}：${e.actual}連勤目（上限${e.limit}日${e.plusOne ? '＋1日' : ''}）`;
  if (e.code === 'consecutive_plus_one') return `${name}：上限＋1日の連勤が${e.actual}回（許可は月1回）`;
  if (e.code === 'day_shift_eligibility')
    return `${name} ${dateLabel(e.day)}：${DAYTYPE[e.allowed] || '日勤の種類'}の設定ですが「${LONG[e.actual] || e.actual}」`;
  if (e.code === 'night_remainder')
    return `${name}：夜勤${e.actual}回（${e.priority ? '端数を優先しても目安は' : '端数を優先する人ではないため目安は'}${e.fair}回）`;
  if (e.code === 'no_consecutive_rest')
    return `${name} ${e.start >= 1 ? dateLabel(e.start) : '前期の最終日'}〜${dateLabel(e.end)}：連休（連休なしの設定）`;
  if (e.code === 'rest_balance')
    return `連休の回数の差が${e.high - e.low}回（${Object.entries(e.counts || {})
      .filter(([, n]) => n === e.high || n === e.low)
      .map(([r, n]) => `${data.staff.find(s => s.id === map[r])?.name || '職員'} ${n}回`)
      .join('・')}）`;
  return errorsText([e], map);
}
// 例外の種類ごとに最少が確認済みか。連休なしは最初に最少回数を証明してから入れる。
function exceptionsProven(meta) {
  if (oldRemainderProof(meta)) return false;
  const kinds = [
    [meta.exceptionCount, meta.exceptionsProvenMinimum],
    [meta.restExceptionCount, meta.restExceptionsProvenMinimum],
    [meta.nightRemainderExceptions, meta.nightRemainder?.proven],
    [meta.restBalanceExceptions, meta.restBalance?.proven],
    [meta.isolatedWorkExceptions ?? meta.isolatedWork?.count, meta.isolatedWork?.proven],
    [meta.restStreakExceptions ?? meta.restStreak?.count, meta.restStreak?.proven]
  ].filter(([n]) => n > 0);
  return kinds.length ? kinds.every(([, proven]) => !!proven) : !!meta.exceptionsProvenMinimum;
}
function reportIssueKey(issue) {
  return JSON.stringify(issue, (_key, value) =>
    value && typeof value === 'object' && !Array.isArray(value)
      ? Object.fromEntries(Object.entries(value).sort(([a], [b]) => a.localeCompare(b)))
      : value
  );
}
function visibleRuleExceptions(meta) {
  const oldRest =
    state.archiveView &&
    meta?.optimizationPolicy !== OPTIMIZATION_POLICY &&
    !(
      typeof meta?.signature === 'string' &&
      [
        'rules-3.50:',
        'rules-3.56:',
        'rules-3.58:',
        'rules-3.59:',
        'rules-3.61:',
        'rules-3.65:',
        'rules-3.72:',
        'rules-3.73:',
        'rules-3.94:',
        'rules-3.95:',
        'rules-3.96:',
        'rules-3.99:',
        'rules-3.100:',
        'rules-3.101:',
        'rules-3.102:',
        'rules-3.103:',
        'rules-3.104:',
        'rules-3.105:',
        'rules-3.118:',
        'rules-3.119:',
        'rules-3.123:'
      ].some(prefix => meta.signature.startsWith(prefix))
    );
  return (meta?.ruleExceptions || []).filter(e => !(oldRest && e.code === 'rest_balance'));
}
function exceptionItem(e, map, ctx) {
  const item = el('li', exceptionText(e, map));
  item.append(ExceptionAnalysis.controls(ctx, e));
  return item;
}
function exceptionPanel(meta, { landscape = false } = {}) {
  const list = visibleRuleExceptions(meta);
  if (!list.length) return null;
  const ctx = ExceptionAnalysis.context();
  const title =
    landscape || list.some(e => ['isolated_work', 'rest_streak'].includes(e.code))
      ? '勤務条件の例外'
      : '連勤・連休・夜勤の端数・日勤の種類の例外';
  const box = resultReport(`${title}：${list.length}件`, 'warning', '要確認');
  box.append(
    el(
      'p',
      exceptionsProven(meta)
        ? 'この表の優先順で、例外の件数は最少を確認済みです。'
        : '例外の最少件数は未確認です。',
      'small'
    )
  );
  const ul = el('ul');
  for (const e of list.slice(0, landscape ? list.length : 8)) ul.append(exceptionItem(e, ctx.map, ctx));
  box.append(ul);
  if (!landscape && list.length > 8) {
    const more = el('details'),
      rest = el('ul');
    for (const e of list.slice(8)) rest.append(exceptionItem(e, ctx.map, ctx));
    more.append(el('summary', `残り${list.length - 8}件を表示`), rest);
    box.append(more);
  }
  return box;
}
// 人数不足が最少か、理論上あとどれだけ減る可能性があるか。
function shortfallRoom(meta) {
  if (oldRemainderProof(meta)) return '現在の優先順での人数不足の最少は未確認です。';
  const total = meta.staffingShortfallTotal,
    bound = meta.shortfallLowerBound;
  if (meta.shortfallProvenMinimum || (Number.isInteger(bound) && bound >= total))
    return 'この計算の条件の範囲で、不足の合計が最少であることを確認しました。';
  if (Number.isInteger(bound) && Number.isInteger(total))
    return `理論上、あと最大${total - bound}か所減る可能性があります（${bound}か所未満にはできません）。`;
  return 'この不足が避けられないかは、まだ確認できていません。';
}
// 計算中の途中経過：最初の結果からの変化と、いま調整している段階。
function progressText(first, r) {
  if (r.search?.reason === 'rest_streak_unconfirmed')
    return '3連休までのルールを守れるか確認しています。まだ不可能とは判定していません。';
  if (r.search?.reason === 'isolated_work_unconfirmed')
    return '1日だけの出勤を避けられるか確認しています。まだ不可能とは判定していません。';
  const stage =
      {
        conditions: '人数と夜勤',
        overtime: '必要人数の超過と残業の合計',
        overtime_fairness: r.allocation?.overtimePreferred ? '残業の希望に合わせた配分' : '残業回数の公平さ',
        placement: '配置のバランス'
      }[r.search?.resume?.stage] || '配置',
    change = (a, b, unit) => (a === b ? `${b}${unit}` : `${a}→${b}${unit}`),
    parts = [],
    short = x =>
      Number.isInteger(x?.staffingShortfallTotal) ? x.staffingShortfallTotal : x?.assignments ? 0 : null;
  const exceptionFields = [
      'exceptionCount',
      'restExceptionCount',
      'nightRemainderExceptions',
      'restBalanceExceptions',
      'isolatedWorkExceptions',
      'restStreakExceptions'
    ],
    totalExceptions = x => exceptionFields.reduce((n, k) => n + (x[k] || 0), 0);
  if (exceptionFields.some(k => Number.isInteger(r[k]) || Number.isInteger(first[k])))
    parts.push('例外 ' + change(totalExceptions(first), totalExceptions(r), '件'));
  if (short(r) !== null) parts.push('人数不足 ' + change(short(first) ?? short(r), short(r), 'か所'));
  if (Number.isInteger(r.allocation?.overtimeTotal))
    parts.push(
      '残 ' +
        change(
          first.allocation?.overtimeTotal ?? r.allocation.overtimeTotal,
          r.allocation.overtimeTotal,
          '回'
        )
    );
  if (!r.allocation?.overtimePreferred && Number.isInteger(r.allocation?.overtimeSpread))
    parts.push(
      '残業の差 ' +
        change(
          first.allocation?.overtimeSpread ?? r.allocation.overtimeSpread,
          r.allocation.overtimeSpread,
          '回'
        )
    );
  return `続きを計算しています。いまは${stage}を調整中${parts.length ? `（${parts.join('・')}）` : ''}。`;
}
// 計算で不成立になったときの説明。計算で得た条件だけを示し、希望休の人数などから原因を推測しない。
function solverIssues(groups, map) {
  const names = Object.keys(map).map(r => activeStaff().find(st => st.id === map[r])?.name || '');
  const tidy = g =>
    String(g)
      .replaceAll('A残', '残')
      .replace(/職員(\d+)/g, (m, i) => names[i - 1] || m)
      .replace(/(\d{4})-(\d{2})-(\d{2})/g, (m, y, mo, d) => {
        const t = new Date(Date.UTC(+y, +mo - 1, +d));
        return `${+mo}月${+d}日（${'日月火水木金土'[t.getUTCDay()]}）`;
      });
  if (groups.length)
    return {
      lead: '次の条件が同時には成り立ちません（関係の薄い条件が混ざることがあります）。',
      items: groups.map(tidy)
    };
  return { lead: '今回の計算では、表を作れない原因を特定できませんでした。', items: [] };
}
function gapMinimumNote(ids, map) {
  if (!Array.isArray(ids) || !ids.length) return '';
  const staff = activeStaff(),
    names = ids.map(id => staff.find(st => st.id === map[id])?.name).filter(Boolean);
  return names.length
    ? names.join('、') +
        'は中1日の残業が決まっているため、月4回以上が必要です。ほかの日にも残業を入れられるか確認してください。'
    : '';
}
function fixedGapIssues(conflicts, map, adjustments) {
  if (!conflicts?.length) return null;
  const items = conflicts.map(({ staff, count, days }) => {
    const name = activeStaff().find(st => st.id === map[staff])?.name || staff;
    const id = map[staff],
      s = schedule();
    const sources = days.map(day => {
      const kinds = [];
      if (day <= 0) kinds.push('前期の残業実績');
      if (s.shiftRequests?.[id]?.[day] === 'overtime') kinds.push('残業希望');
      if (s.locked?.[id]?.[day] === 'overtime') kinds.push('残業の固定');
      if (adjustments?.[staff]?.[day] === 'overtime') kinds.push('調整指定');
      return dateLabel(day) + ' ' + (kinds.join('・') || '残業');
    });
    return `${name}（月${count}回の配分）：${days.map(dateLabel).join('・')}の残業が中1日で${days.length}回続きます。内訳：${sources.join('、')}。`;
  });
  return {
    lead: '前期実績・希望勤務・固定勤務・調整指定で決まる次の残業が、今回の配分と両立しません。',
    items
  };
}
// 夜勤は毎日1人。作業表の勤務は数えず、今回の入力で夜勤が確定する人を日ごとに数える。
function nightConflicts({ p, map }, adjustments = p.adjustments) {
  const names = new Map(activeStaff().map(st => [st.id, st.name])),
    conflicts = [];
  const sources = [
    [p.shiftRequests, '希望夜勤', 'wish'],
    [p.locked, '固定', 'lock'],
    [adjustments, '調整指定', 'adjust']
  ];
  const n = days();
  for (let day = 1; day <= n; day++) {
    const entries = [],
      actions = [];
    for (const st of p.staff) {
      const id = map[st.id],
        labels = [];
      for (const [rows, label, target] of sources) {
        if (rows?.[st.id]?.[day] !== 'night') continue;
        labels.push(label);
        if (target !== 'adjust' || !actions.some(a => a.target === 'adjust'))
          actions.push({ id, day, target });
      }
      if (labels.length) entries.push(names.get(id) + '（' + labels.join('・') + '）');
    }
    if (entries.length > 1)
      conflicts.push({
        day,
        actions,
        text:
          dateLabel(day) +
          'は夜勤が' +
          entries.length +
          '人に指定されています。夜勤は1日1人です。' +
          entries.join('、')
      });
  }
  return conflicts;
}
// 不成立の計算を説明するだけ。希望・前期の変更や、下書きを止める判定には使わない。
function certainIssues({ p, map }, adjustments = p.adjustments) {
  const conflicts = nightConflicts({ p, map }, adjustments),
    limits = [],
    shortages = [],
    n = days(),
    off = Array.from({ length: n + 1 }, () => new Set()),
    ambiguous = new Set();
  const names = new Map(activeStaff().map(st => [st.id, st.name]));
  for (const st of p.staff) {
    const remote = st.id,
      id = map[remote],
      name = names.get(id),
      past = p.history[remote],
      required = new Map(),
      rest = new Set();
    const sources = Array.from({ length: n + 1 }, () => []);
    for (const day of p.requests[remote] || [])
      sources[day].push({ shift: 'off', text: paidLeaveAt(id, day) ? '有給' : '希望休', target: 'wish' });
    for (const [rows, label, target] of [
      [p.shiftRequests, '希望勤務', 'wish'],
      [p.locked, '固定', 'lock'],
      [adjustments, '調整指定', 'adjust']
    ]) {
      for (const [key, shift] of Object.entries(rows?.[remote] || {}))
        sources[Number(key)].push({ shift, text: label + '「' + LONG[shift] + '」', target });
    }
    // 前期の途中で夜勤の並びが違っても、実績を推測で置き換えない。
    function carry(day, shift) {
      if (shift !== 'night' && shift !== 'nightOff') return;
      const origin = dateLabel(day) + (shift === 'night' ? 'の夜勤' : 'の明け');
      if (shift === 'night') required.set(day + 1, { shift: 'nightOff', text: origin + 'の翌日は明け' });
      required.set(day + (shift === 'night' ? 2 : 1), { shift: 'off', text: origin + 'の後に必要な公休' });
    }
    carry(0, past?.at(-1));
    for (let day = 1; day <= n; day++) {
      const row = sources[day],
        rule = required.get(day),
        base = rule || row[0];
      if (!base) continue;
      const excluded = p.excludedShifts?.[remote]?.[day] || [];
      const other =
        row.find(item => item.shift !== base.shift) ||
        (excluded.includes(base.shift)
          ? { target: 'wish', text: '除外希望「' + LONG[base.shift] + '」' }
          : null);
      if (other) {
        ambiguous.add(day);
        const target = row.some(r => r.target === 'wish') ? 'wish' : other.target;
        conflicts.push({
          id,
          day,
          target,
          text: name + ' ' + dateLabel(day) + '：' + base.text + '。' + other.text + 'とは両立しません。'
        });
        continue;
      }
      if (base.shift === 'off') {
        rest.add(day);
        off[day].add(remote);
      }
      if (!rule) carry(day, base.shift);
    }
    if (st.fixedDaysOff && rest.size > st.monthlyDaysOff) {
      const dates = [...rest],
        day = dates.find(d => sources[d].some(v => v.target === 'wish')) || dates[0];
      const extra = dates.filter(d => !sources[d].some(v => v.target === 'wish'));
      const reason =
        extra.length === 1 && required.get(extra[0])?.shift === 'off'
          ? '希望休（有給含む）' + (dates.length - 1) + '日と' + dateLabel(extra[0]) + 'の夜勤後の公休'
          : '希望・固定・夜勤後の公休';
      limits.push({
        id,
        day,
        limit: true,
        dates,
        target: sources[day].some(v => v.target === 'wish') ? 'wish' : 'staff',
        text:
          name +
          '：公休は固定' +
          st.monthlyDaysOff +
          '日。' +
          reason +
          'で少なくとも' +
          rest.size +
          '日必要です。'
      });
    }
  }
  // 毎日の夜勤は夕、明けは朝のみ。日中は全員が早出にも遅出にも入れると仮定。
  // 勤務資格・除外・月上限は緩め、日曜は最大限緩和しても足りない枠だけを示す。
  for (let day = 1; day <= n; day++) {
    if (ambiguous.has(day) || (day === 1 && p.staff.some(st => !p.history[st.id]))) continue;
    const remaining = p.staff.filter(st => !off[day].has(st.id)),
      parts = remaining.filter(st => st.type === 'part');
    const recovery = day > 1 ? 1 : p.staff.filter(st => p.history[st.id].at(-1) === 'night').length;
    const daytime = remaining.length - parts.length - 1 - recovery;
    if (daytime < 0) continue;
    const needs = minimumNeedsAt(day),
      labels = ['朝', '昼', '夕'],
      misses = [];
    const covers = (st, t) => !st.startTime || !st.endTime || (st.startTime <= t && t < st.endTime);
    const partCount = ['07:00', '10:00', '17:45'].map(t => parts.filter(st => covers(st, t)).length);
    const maxima = [daytime + recovery, daytime, daytime + 1].map((v, i) => v + partCount[i]);
    needs.forEach((need, i) => {
      if (need > maxima[i]) misses.push(labels[i] + 'は最大' + maxima[i] + '人／必要' + need + '人');
    });
    const doubles = remaining.filter(
      st =>
        st.type !== 'part' &&
        (st.canOvertime || (p.requestOverrides && p.shiftRequests?.[st.id]?.[day] === 'overtime'))
    ).length;
    const pair = daytime + Math.min(daytime, doubles) + 1 + recovery + partCount[0] + partCount[2];
    if (needs[0] + needs[2] > pair && needs[0] <= maxima[0] && needs[2] <= maxima[2])
      misses.push('朝・夕は合わせて延べ' + (needs[0] + needs[2] - pair) + '枠以上不足');
    if (misses.length)
      shortages.push({
        day,
        target: 'staffing',
        text:
          dateLabel(day) +
          '：公休' +
          off[day].size +
          '人以上、明け' +
          recovery +
          '人、夜勤1人。' +
          misses.join('、') +
          '。'
      });
  }
  return { conflicts: [...conflicts, ...limits], shortages };
}
// 作業表がない・当時の条件での閲覧中は、表のマスを開けない。衝突した入力だけ確認する。
function reviewConflictingLock(id, day, name) {
  const s = schedule(),
    signature = inputData().signature,
    shift = s.locked?.[id]?.[day];
  if (!shift || state.archiveView || (hasTable() && !workChanged())) return;
  const d = modal('固定勤務の確認'),
    error = el('p', '', 'danger');
  error.setAttribute('role', 'alert');
  d.append(
    el('p', name + ' ' + dateLabel(day) + '：固定「' + LONG[shift] + '」'),
    el('p', '固定が誤りのときだけ解除してください。約束した勤務なら解除せず、本人に確認してください。'),
    el('p', '前期の実績、希望、調整指定、今ある表は変えません。', 'small'),
    error,
    button('キャンセル', () => $('dialog').close(), 'secondary wide'),
    button(
      'この日の固定だけ解除する',
      () => {
        if (
          !editorReady ||
          state.loadError ||
          state.archiveView ||
          schedule() !== s ||
          inputData().signature !== signature ||
          s.locked?.[id]?.[day] !== shift ||
          (hasTable() && !workChanged())
        ) {
          error.textContent = '入力が変わったため、解除しませんでした。';
          return;
        }
        const before = s.locked;
        s.locked = clone(before);
        delete s.locked[id][day];
        if (!save(true)) {
          s.locked = before;
          error.textContent = state.storageError;
          return;
        }
        state.failure = null;
        $('dialog').close();
        render();
        toast(name + ' ' + dateLabel(day) + 'の固定を解除しました');
      },
      'wide'
    )
  );
}
function issueAction(issue) {
  const { id, day, target } = issue,
    name = activeStaff().find(st => st.id === id)?.name;
  if (target === 'staffing')
    return button(dateLabel(day) + 'の必要人数を確認', () => editStaffing(day), 'secondary wide');
  if (!name) return null;
  if (target === 'wish')
    return button(
      name + 'の希望を確認',
      () => {
        state.requestType = requestAt(id, day) || 'off';
        editRequests(id);
        $('dialog-body')
          .querySelector?.('[data-request-day="' + day + '"]')
          ?.focus();
      },
      'secondary wide'
    );
  if (target === 'staff')
    return button(
      name + 'の公休日数を確認',
      () => editStaff(activeStaff().find(st => st.id === id)),
      'secondary wide'
    );
  if (target === 'lock' && hasTable() && !workChanged())
    return button(
      name + 'の固定を確認',
      () =>
        editShift(
          activeStaff().find(st => st.id === id),
          day
        ),
      'secondary wide'
    );
  if (target === 'adjust' && hasTable() && !workChanged())
    return button('調整指定を確認', () => openAdjustment(), 'secondary wide');
  if (target === 'lock')
    return button(name + 'の固定を確認', () => reviewConflictingLock(id, day, name), 'secondary wide');
  return null;
}
function issueSummary(box, { conflicts, shortages }, currentTarget = null) {
  const list = [...conflicts, ...shortages];
  if (!list.length) return;
  for (const item of list.slice(0, 3)) {
    if (item === shortages[0] && conflicts.length) {
      const first = conflicts[0];
      const separate = first.target === 'wish' && !first.limit && item.day > first.day + 2;
      box.append(
        el(
          'p',
          separate
            ? dateLabel(first.day) + 'の希望だけ直しても、次の不足が残ります。'
            : 'この条件では、必要人数にも届きません。'
        )
      );
    }
    box.append(el('p', item.text));
    if (item.dates) {
      const dates = el('details');
      dates.append(el('summary', '必要な公休の日付'), el('p', daySpans(item.dates)));
      box.append(dates);
    }
  }
  if (list.length > 3) {
    const more = el('details');
    more.append(el('summary', 'ほかの問題（' + (list.length - 3) + '件）'));
    for (const item of list.slice(3)) more.append(el('p', item.text));
    box.append(more);
  }
  for (const action of list[0].actions || [list[0]]) {
    if (action.target === currentTarget) continue;
    const jump = issueAction(action);
    if (jump) box.append(jump);
  }
}
function failurePanel(f) {
  const box = resultReport(f.title, 'error', '作成できません');
  box.className += ' problem';
  box.setAttribute('role', 'alert');
  const issues = f.issues ?? { conflicts: [], shortages: [] };
  const certain = issues.conflicts.length + issues.shortages.length;
  issueSummary(box, issues);
  if (f.inputOnly) return box;
  if (f.scope) box.append(el('p', f.scope));
  if (f.missingHistory) box.append(el('p', '前期が未入力の人は、公休と仮定した結果です。', 'small'));
  // 確定した問題と、条件を緩めて探した一例を混ぜない。
  const info = certain ? el('details') : box;
  if (certain) info.append(el('summary', '計算で調べた条件を見る'));
  for (const t of f.notes) info.append(el('p', t));
  if (f.items.length) {
    const list = el('ul');
    for (const t of f.items.slice(0, 8)) list.append(el('li', t));
    info.append(list);
  }
  if (f.items.length > 8) {
    const more = el('details'),
      rest = el('ul');
    for (const text of f.items.slice(8)) rest.append(el('li', text));
    more.append(el('summary', `残り${f.items.length - 8}件を表示`), rest);
    info.append(more);
  }
  const rules = certain ? info : el('details');
  if (!certain) {
    rules.append(el('summary', '作成時のルール'));
    box.append(rules);
  }
  if (inputData().p.overtimeGapTiers && activeStaff().some(st => st.type !== 'part' && st.canOvertime))
    rules.append(el('p', '中1日の残業には月4回以上が必要です。中1日で3回連続する残業は禁止です。'));
  rules.append(
    el(
      'p',
      '人数不足は表に表示して出力します。夜勤は毎日1人必要です。連勤上限・日勤の種類（許可した人）・連休なし・夜勤の端数・連休の回数の差は、守ると作れないときだけ最小限破って表に表示します。それ以外が両立しない場合は、条件の見直しが必要です。',
      'small'
    )
  );
  if (certain) box.append(info);
  else {
    const row = el('div', undefined, 'actions');
    row.append(
      button('希望・前期を開く', () => setTab('requests'), 'secondary'),
      button('職員設定を開く', () => setTab('staff'), 'secondary')
    );
    box.append(row);
  }
  return box;
}
function temporaryOvertime(p) {
  return (
    p.overtimeGapTiers && p.staff.some(st => st.type !== 'part' && st.canOvertime && st.overtimeExact == null)
  );
}
function retryReport(meta) {
  const retry = meta?.overtimeRetry;
  if (!ready() || !retry?.accepted || !Array.isArray(retry.changes) || !retry.changes.length) return null;
  const { map } = inputData(),
    staff = activeStaff(),
    rows = schedule().assignments,
    h = history(),
    items = [];
  function describe(change, other) {
    if (!change) return false;
    const id = map[change.staff],
      st = staff.find(s => s.id === id),
      row = rows[id];
    if (!st || !row || !Number.isInteger(change.beforePairs)) return false;
    if (
      !other &&
      (!Number.isInteger(change.before) ||
        Object.values(row).filter(k => k === 'overtime').length !== change.after)
    )
      return false;
    const short = [];
    for (let d = 1; d <= days(); d++) {
      if (row[d] === 'overtime' && (d <= 2 ? h[id]?.at(d - 3) : row[d - 2]) === 'overtime')
        short.push(dateLabel(d - 2) + 'と' + dateLabel(d));
    }
    if (other && short.length <= change.beforePairs) return true;
    const count = other ? '' : change.before + '→' + change.after + '回';
    const gap =
      short.length === change.beforePairs
        ? '中1日 ' + short.length + '組'
        : '中1日 ' + change.beforePairs + '→' + short.length + '組';
    items.push(st.name + ' ' + count + '（' + gap + '）' + short.join('、'));
    return true;
  }
  if (!retry.changes.every(v => describe(v, false))) return null;
  if (Array.isArray(retry.otherPairs)) for (const item of retry.otherPairs) describe(item, true);
  const box = resultReport('残業の仮回数を入れ替えて不足を解消しました', 'info', '配分');
  for (const item of items) box.append(el('p', item));
  return box;
}
function shortfallPanel(meta, { action = false } = {}) {
  const box = resultReport('人数不足が残る下書きです', 'error', '不足あり');
  box.className += ' problem';
  box.setAttribute('role', 'alert');
  const payload = inputData();
  if (
    meta.optimizationPolicy &&
    meta.allocation?.fixedOvertimeDistribution !== false &&
    temporaryOvertime(payload.p)
  )
    box.append(
      el(
        'p',
        meta.overtimeRetry?.attempts
          ? '残業の仮回数を入れ替えても、不足のない案は確認できませんでした。'
          : '不足の最少判定は、今回の残業の仮配分に限ります。'
      )
    );
  box.append(el('p', shortfallRoom(meta)));
  if (!meta.boundaryComplete) box.append(el('p', '前期の勤務も未確認です。'));
  if (action && !state.archiveView && !workChanged() && !meta.nightShortfallTotal) {
    const issues = certainIssues(payload);
    if (issues.shortages.length) issueSummary(box, { conflicts: [], shortages: issues.shortages });
  }
  const errors = meta.unmetConditions || meta.validationErrors || [],
    coverage = errors.filter(e => ['coverage', 'night_coverage'].includes(e.code)),
    reported = new Set(visibleRuleExceptions(meta).map(reportIssueKey)),
    items = errors.filter(e => !reported.has(reportIssueKey(e)));
  box.append(el('p', `人数が不足する時間帯：${coverage.length}か所`));
  const list = el('ul'),
    ctx = ExceptionAnalysis.context();
  const entry = e => {
    const li = el('li', errorsText([e], ctx.map));
    if (['coverage', 'night_coverage'].includes(e.code)) li.append(ExceptionAnalysis.controls(ctx, e));
    return li;
  };
  for (const e of items.slice(0, 8)) list.append(entry(e));
  box.append(list);
  if (items.length > 8) {
    const all = el('details'),
      rest = el('ul');
    all.append(el('summary', `残り${items.length - 8}件も見る`));
    for (const e of items.slice(8)) rest.append(entry(e));
    all.append(rest);
    box.append(all);
  }
  return box;
}
// ブラウザに保存データを消さないよう頼む（対応していない端末では何もしない）。
let persistAsked = false;
function askPersist() {
  if (persistAsked) return;
  persistAsked = true;
  try {
    navigator.storage?.persist?.().catch(() => {});
  } catch (e) {}
}
function daysSinceExport() {
  const t = Date.parse(data.lastExport || '');
  return Number.isNaN(t) ? null : Math.floor((Date.now() - t) / 86400000);
}
const BACKUP_LIMIT = 20_000_000;
function backupFile() {
  const work = workState();
  if (workPeriods(data).length !== Object.keys(work.schedules).length)
    throw Error('書き出せない作業表があります。現在の画面を閉じずに、作業表を確認してください。');
  const backup = RosterStorage.backup(data, work);
  const file = new File(
    [JSON.stringify(backup)],
    `公休表_バックアップ_${key()}_${backup.exportDate.replace(/[-:.]/g, '')}.json`,
    { type: 'application/json' }
  );
  if (file.size > BACKUP_LIMIT)
    throw Error('バックアップが読み込み上限の20MBを超えるため、書き出しを中止しました。');
  return file;
}
function markExported() {
  data.lastExport = new Date().toISOString();
  save();
  settings();
  toast('バックアップを書き出しました');
}
function canShareBackup() {
  try {
    return !!navigator.canShare && navigator.canShare({ files: [backupFile()] });
  } catch (e) {
    return false;
  }
}
function confirmBackupOutput(sharing) {
  const saved = data.savedTables || [],
    work = workPeriods(data);
  const periods = [...new Set([...Object.keys(data.schedules), ...saved.map(t => t.period)])].sort();
  const range =
    periods.length > 1 ? periods[0] + ' ～ ' + periods[periods.length - 1] : periods[0] || '期間なし';
  const action = sharing ? '共有' : '書き出し';
  return confirm(
    [
      '全期間のバックアップを' + action + 'しますか？',
      range + '（' + periods.length + '期間）　保存表 ' + saved.length + '件、作業表 ' + work.length + '期間',
      'ファイル名の月以外も対象です。職員名（保存当時の氏名を含む）・希望休・有給・勤務情報などが含まれます。',
      sharing ? '共有先を確認してください。' : '保管先を確認してください。'
    ].join('\n')
  );
}
async function shareBackup() {
  if (!confirmBackupOutput(true)) return;
  try {
    await navigator.share({ files: [backupFile()], title: '公休表のバックアップ' });
    markExported();
  } catch (e) {
    if (e?.name !== 'AbortError') notify('共有できませんでした。「データを書き出す」を使ってください。');
  }
}
function renderSchedule(view) {
  const exists = hasTable();
  const c = card();
  c.id = 'creation-panel';
  c.tabIndex = -1;
  if (!data.staff.length && !exists) {
    c.append(
      el('h2', '公休表をつくりましょう'),
      button('職員を登録する', () => setTab('staff'), 'primary wide'),
      button('以前のデータを読み込む', () => $('import').click(), 'wide')
    );
    view.append(c);
    return;
  }
  const staff = activeStaff();
  if (!staff.length) {
    c.append(
      el('h2', '今期に入れる職員がいません'),
      button('職員を選ぶ', () => setTab('staff'), 'primary wide')
    );
    view.append(c);
    renderWorkingRoster(view);
    return;
  }
  const meta = metadata(),
    complete = Object.keys(history()).length === staff.length;
  if (state.busy) {
    c.append(
      el('h2', '公休表を作っています'),
      el('div', undefined, 'progress'),
      el(
        'p',
        state.progressStage || '人数と夜勤→必要人数の超過・残業合計→残業回数の公平さ→配置の順に改善します。',
        'muted'
      ),
      el('p', state.calculationLimit, 'small'),
      el('p', '', 'muted')
    );
    c.lastChild.id = 'elapsed';
    const cancel = el('button', '作成を中止する', 'secondary wide');
    cancel.type = 'button';
    cancel.id = 'cancel-generation';
    cancel.onclick = cancelGeneration;
    c.append(cancel);
    view.append(c);
    return;
  }
  const pending = BackgroundJob.load();
  if (pending) {
    if (pending.runId === state.receivedJob?.runId) {
      c.append(
        el(
          'p',
          '完成した表をこの端末に保存できませんでした。空き容量を確保すると、保存を再試行できます。',
          'muted'
        ),
        button('作業表の保存を再試行', render, 'secondary wide')
      );
    } else if (jobMatches(pending)) {
      c.append(
        el('p', '作成結果の受け取りが完了していません。再取得しても計算はやり直しません。', 'muted'),
        button('作成結果を再取得する', restoreBackgroundJob, 'secondary wide')
      );
    } else {
      c.append(
        el(
          'p',
          '以前の作成結果は条件や表が変わったため、自動で上書きしていません。新しく作る場合は、この結果の受け取りを取り消してください。',
          'muted'
        )
      );
    }
    c.append(
      button(
        '以前の作成結果の受け取りを取り消す',
        () => {
          BackgroundJob.cancel(pending);
          state.receivedJob = null;
          state.error = null;
          render();
        },
        'secondary wide'
      )
    );
    view.append(c);
    renderWorkingRoster(view);
    return;
  }
  const actions = el('div', undefined, 'creation-actions');
  actions.append(
    button(AutoRosterUI.active() ? '休みも考えて作る' : '新しく作る', () => generate('new'), 'primary wide')
  );
  c.append(actions);
  if (!complete)
    c.append(el('p', `前期の勤務：${Object.keys(history()).length} / ${staff.length}人 入力済み`, 'muted'));
  if ((!exists || workChanged()) && historyNightWarnings().length)
    c.append(
      el(
        'p',
        '「希望・前期」で前期の夜勤・明け・公休の並びを確認してください。実績は入力どおりに使います。',
        'danger'
      )
    );
  if (!exists && staff.some(st => st.type !== 'part' && st.nightShiftType !== 'none'))
    c.append(el('p', nightPreferenceExplanation(), 'muted'));
  if (state.failure && state.failure.signature === inputData().signature)
    c.append(failurePanel(state.failure));
  const optimal =
    (meta?.status === 'OPTIMAL' || (meta?.status === 'DRAFT' && meta?.solverStatus === 'OPTIMAL')) &&
    normalProofApplies(meta);
  if (!workChanged() && exists && manualEntries().length)
    actions.append(
      el('p', '「さらに改善する」を使うには、手直しの例外を職員設定に合う勤務に戻してください。', 'muted')
    );
  else if (
    !AutoRosterUI.active() &&
    !workChanged() &&
    exists &&
    !optimal &&
    (ready() || meta?.status === 'DRAFT')
  )
    actions.append(
      button('さらに改善する', () => generate('improve'), 'secondary wide'),
      el('p', '最少の確認が未完了です。表示中の表を基準に追加計算します。', 'muted')
    );
  else if (
    !AutoRosterUI.active() &&
    !workChanged() &&
    (!exists || completeCurrentTable()) &&
    schedule().retryLong === inputData().signature
  )
    actions.append(button('別の探し方で計算する', () => generate('improve'), 'secondary wide'));
  if (!AutoRosterUI.active() && !workChanged() && exists && completeCurrentTable())
    actions.append(button('指定して調整する', () => openAdjustment(), 'secondary wide'));
  view.append(c);
  renderWorkingRoster(view);
}
// 旧版の保存表・未送信の入力でも、補完前の実績だけから判定する。0は今期初日の前日。
function historyNightConflicts(values) {
  const conflicts = [];
  for (let i = 1; i < values.length; i++) {
    const previous = values[i - 1],
      actual = values[i];
    if (!previous || !actual) continue;
    if (
      previous === 'night'
        ? actual !== 'nightOff'
        : previous === 'nightOff'
          ? actual !== 'off'
          : actual === 'nightOff'
    )
      conflicts.push({ day: i + 1 - values.length, previous, actual });
  }
  return conflicts;
}
function historyNightText({ day, previous, actual }) {
  const rule =
    previous === 'night'
      ? '夜勤の翌日は明け'
      : previous === 'nightOff'
        ? '明けの翌日は公休'
        : '明けの前日は夜勤';
  return (
    dateLabel(day - 1) +
    ' ' +
    LONG[previous] +
    ' → ' +
    dateLabel(day) +
    ' ' +
    LONG[actual] +
    '（通常は' +
    rule +
    '）'
  );
}
function historyNightWarnings() {
  return activeStaff().flatMap(st =>
    historyNightConflicts(historyValues(st.id) || []).map(c => st.name + '：' + historyNightText(c))
  );
}
function historyVerificationPanel(meta) {
  const issues = meta?.historyVerification?.issues || [],
    warnings = historyNightWarnings();
  if (!issues.length && !warnings.length) return null;
  const box = resultReport('前期をまたぐ条件の確認が未完了です', 'warning', '要確認'),
    map = inputData().map,
    names = {
      missing: '前期の勤務が未入力',
      consecutive: '長い連勤の持ち越し',
      weekly: '週の出勤上限',
      overtime_cycle: '残の出勤サイクルの持ち越し'
    };
  const list = el('ul');
  for (const issue of issues) {
    const name = data.staff.find(st => st.id === map[issue.staff])?.name || '職員';
    const reasons = issue.reasons.filter(r => r !== 'night_sequence');
    if (reasons.length)
      list.append(
        el(
          'li',
          name +
            '：' +
            reasons.map(r => names[r] || r).join('・') +
            '（入力' +
            issue.provided +
            '日／確認に必要' +
            issue.required +
            '日）'
        )
      );
    if (issue.reasons.includes('night_sequence')) {
      const details = issue.nightConflicts?.map(c => name + '：' + historyNightText(c));
      for (const text of details?.length ? details : [name + '：前期の夜勤・明け・公休を確認してください'])
        if (!warnings.includes(text)) warnings.push(text);
    }
  }
  if (list.children.length)
    box.append(
      el(
        'p',
        '未入力部分は計算上のみ公休と仮定しているため、実績によって判定が変わる場合があります。',
        'small'
      ),
      list
    );
  if (warnings.length) {
    const nightList = el('ul');
    for (const text of warnings) nightList.append(el('li', text));
    box.append(
      el(
        'p',
        '前期の夜勤・明け・公休の並びが通常と異なります。入力どおりに計算しています。実績と照合し、今期初日の勤務を確認してください。',
        'small'
      ),
      nightList
    );
  }
  return box;
}
function appendResultReports(container, { check = false } = {}) {
  const meta = metadata(),
    panels = [];
  if (check || meta?.status === 'INVALID' || (!meta && hasTable())) {
    const panel = tableCheckPanel(check);
    if (panel) panels.push(panel);
  }
  if (meta?.status === 'DRAFT') panels.push(shortfallPanel(meta, { action: check }));
  const boundary = historyVerificationPanel(meta);
  if (boundary) panels.push(boundary);
  const exceptions = exceptionPanel(meta);
  if (exceptions) panels.push(exceptions);
  const surplus = ExceptionAnalysis.surplusPanel();
  if (surplus) panels.push(surplus);
  const night = nightPreferencePanel();
  if (night.children.length) panels.push(night);
  const retry = retryReport(meta);
  if (retry) panels.push(retry);
  const gaps = overtimeGapNotice();
  if (gaps) panels.push(gaps);
  const completion = searchCompletionNotice(meta);
  if (completion) panels.push(completion);
  const ratios = monthlyAbRatios(),
    warning = abRatioNotice(ratios);
  if (warning) panels.push(warning);
  if (panels.length) {
    const group = el('section', undefined, 'result-attention');
    group.append(el('h3', '確認すること', 'result-section-title'), ...panels);
    container.append(group);
  }
  if (ratios.rows.length && !warning) container.append(el('p', abRatioStatus(ratios), 'small'));
  container.append(foldReport('回数と配分', allocationSummary()));
}
function sameWorkingStaff() {
  const rows = schedule().assignments,
    staff = activeStaff();
  return staff.length === Object.keys(rows).length && staff.every(st => Object.hasOwn(rows, st.id));
}
async function resumeRosterEditing() {
  if (state.busy || state.archiveView || !workChanged() || !sameWorkingStaff()) return;
  const s = schedule(),
    before = clone(s);
  s.adjustmentOrigin ??= s.workSignature;
  delete s.meta;
  delete s.workSnapshot;
  delete s.nightGapSpacing;
  delete s.retryLong;
  s.workSignature = workInputSignature();
  ensureWorkSnapshot();
  if (!persistOpenedTable()) {
    data.schedules[key()] = before;
    render();
    return;
  }
  render();
  await validateCurrent();
}
function renderWorkingRoster(view) {
  if (!hasTable()) return;
  const stale = workChanged(),
    month = card();
  month.id = 'roster-result';
  month.tabIndex = -1;
  month.append(el('h2', '現在の公休表'));
  if (stale) month.append(el('p', '最新の条件とは異なる条件で作成した表です。', 'muted'));
  if (canUndoSaved()) month.append(button('反映前に戻す', undoSavedTable, 'secondary wide screen-only'));
  if (adjustmentUndo) month.append(button('調整前に戻す', undoAdjustment, 'secondary wide screen-only'));
  const editNotice = stale
    ? sameWorkingStaff()
      ? button('この表を現在の条件で編集', resumeRosterEditing, 'secondary screen-only')
      : el('p', '作成時と対象職員が異なるため、この表は閲覧用です。', 'muted')
    : null;
  withWorkingTable(() => {
    const meta = metadata();
    if (meta?.timing && Number.isFinite(meta.seconds))
      month.append(
        el(
          'p',
          `${meta.timing.mode === 'complete' ? '表示中の表の作成・改善' : meta.timing.mode === 'adaptive' ? '通常作成' : '追加計算'}：${meta.seconds.toFixed(1)}秒`,
          'muted'
        )
      );
    const actions = el('div', undefined, 'month-table-actions screen-only');
    actions.append(
      button('この表を保存', saveTableDialog, 'primary'),
      button('印刷する（A4横）', () => window.print())
    );
    appendResultReports(month, { check: !stale });
    month.append(
      monthTable(!stale, { onLandscape: () => openLandscapeTable(), reportsShown: true, actions, editNotice })
    );
  });
  decorateRosterExplanations(month);
  view.append(month);
  const printable = el('div', undefined, 'print-only');
  withWorkingTable(() => {
    if (stale) printable.append(el('p', '最新の条件とは異なる条件で作成した表です。', 'legend'));
    printable.append(monthTable());
  });
  view.append(printable);
}

function nightPreferenceExplanation() {
  const p = metadata()?.nightRestPreferences;
  if (state.archiveView && p && p.rule !== 'night-request-gap-1')
    return '保存時は、希望休の初日を夜勤→明け→希望休にする形で評価しています。';
  return '希望休の初日は、夜勤→明け→希望休、または夜勤→明け→公休→希望休のどちらも同じ達成として扱います。';
}
// 3.123以前の調整表には明細がない。保存時の希望・前期・勤務だけから表示用に復元する。
// solver/night_preferences.py の night-request-gap-1 に対応し、最少の証明は付けない。
function legacyAdjustmentPreferences(p, rows) {
  const unmet = [];
  let requestedCount = 0;
  for (const st of p.staff.filter(nightGapEligible)) {
    const id = st.id,
      requests = new Set(p.requests[id] || []);
    const shift = day => (day > 0 ? rows[id]?.[day] : (p.history[id]?.at(day - 1) ?? 'off'));
    for (const day of [...requests].sort((a, b) => a - b)) {
      if (requests.has(day - 1)) continue;
      requestedCount++;
      const direct = shift(day - 2) === 'night' && shift(day - 1) === 'nightOff';
      const spaced = shift(day - 3) === 'night' && shift(day - 2) === 'nightOff' && shift(day - 1) === 'off';
      if (!direct && !spaced) unmet.push({ staff: id, day });
    }
  }
  return { rule: 'night-request-gap-1', requestedCount, metCount: requestedCount - unmet.length, unmet };
}
function displayedNightPreferences(meta) {
  if (!meta?.adjustment || meta.nightRestPreferences) return meta?.nightRestPreferences;
  const { p, map } = inputData();
  return legacyAdjustmentPreferences(p, toRemote(schedule().assignments, map));
}
function nightPreferencePanel(meta = metadata()) {
  const pref = displayedNightPreferences(meta);
  if (!pref?.unmet?.length || !['VALID', 'FEASIBLE', 'OPTIMAL', 'DRAFT'].includes(meta.status))
    return el('div');
  const box = resultReport(
    `夜勤後にできなかった希望休：${pref.unmet.length}件（希望休は守っています）`,
    'warning',
    '要確認'
  );
  const reference = meta.allocation?.periodPreferenceReference;
  if (Number.isInteger(meta.allocation?.periodSevereReference)) {
    const a = meta.allocation;
    box.append(
      el(
        'p',
        `比較元の未達は${reference}件です。区間の回数差が3回以上の職員は、比較元${a.periodSevereReference}人、今回${a.periodSevereStaff}人です。未達の増加は通常1件まで、偏りの大きい職員が2人以上減る場合だけ月全体で2件までです。`,
        'small'
      )
    );
  } else if (Number.isInteger(reference))
    box.append(
      el(
        'p',
        `月内の配置を整える際の比較元は未達${reference}件です。月内の偏りを減らすために増やせる未達は、比較元より月全体で1件までです。`,
        'small'
      )
    );
  const ctx = ExceptionAnalysis.context(),
    list = el('ul');
  for (const e of pref.unmet) {
    const st = data.staff.find(st => st.id === ctx.map[e.staff]),
      li = el('li', `${st?.name || '職員'}：${dateLabel(e.day)}`);
    li.append(ExceptionAnalysis.controls(ctx, { code: 'nightRest', staff: e.staff, day: e.day }));
    list.append(li);
  }
  box.append(list);
  box.append(
    el(
      'p',
      pref.rule === 'night-request-gap-1' && !oldRemainderProof(meta) && pref.minimumUnmetProven
        ? meta.status === 'DRAFT'
          ? '人数不足を最少にしたうえで、この件数が最少です。'
          : 'ほかの必須条件を守る範囲で、この件数が最少です。'
        : '現在見つかった表の結果です。追加で計算すると、夜勤後にできる希望休が増える可能性があります。',
      'small'
    )
  );
  return box;
}
// 表の実績から計算し、手直しや保存表でも作成時の集計を流用しない。
function monthlyAbRatios() {
  const assignments = schedule().assignments,
    rows = [];
  let totalA = 0,
    totalB = 0;
  for (const st of activeStaff()) {
    if (st.type === 'part' || (st.dayShiftType || 'both') !== 'both') continue;
    let a = 0,
      b = 0;
    for (let day = 1; day <= days(); day++) {
      const shift = assignments[st.id]?.[day];
      if (shift === 'early') a++;
      if (shift === 'late') b++;
    }
    if (a + b) {
      rows.push({ id: st.id, name: st.name, a, b });
      totalA += a;
      totalB += b;
    }
  }
  for (const r of rows) {
    const expected = ((r.a + r.b) * totalA) / (totalA + totalB);
    r.min = Math.floor(expected);
    r.max = Math.ceil(expected);
    r.oneSided = totalA > 0 && totalB > 0 && r.a + r.b >= 2 && (!r.a || !r.b);
  }
  const flagged = rows.filter(r => r.oneSided || r.a < r.min || r.a > r.max);
  return { rows, flagged, percent: rows.length ? Math.round((100 * totalA) / (totalA + totalB)) : null };
}
function abReference(percent) {
  return `A・B両方できる人の全体比率：A${percent}％・B${100 - percent}％`;
}
function abRowText(r) {
  const aim = r.min === r.max ? r.min : `${r.min}〜${r.max}`;
  return `${r.name}：A${r.a}回・B${r.b}回（全体比率での目安はA${aim}回）`;
}
function abRatioSummary() {
  const { rows, percent } = monthlyAbRatios(),
    box = el('div');
  if (rows.length) {
    box.append(el('p', abReference(percent), 'muted'));
    const list = el('ul');
    for (const r of rows) list.append(el('li', abRowText(r)));
    box.append(list);
  }
  return box;
}
function abRatioStatus({ rows, flagged }) {
  return `月間のA・B配分は対象${rows.length}人中${rows.length - flagged.length}人が目安内です。`;
}
function abRatioNotice(ratios = monthlyAbRatios()) {
  const { flagged, percent } = ratios;
  if (!flagged.length) return null;
  const box = resultReport('月間のA・B配分を確認してください', 'warning', '配分に偏り');
  box.append(el('p', abRatioStatus(ratios) + abReference(percent) + '。A残はこの集計に含みません。'));
  const list = el('ul');
  const ctx = ExceptionAnalysis.context();
  for (const r of flagged) {
    const item = el('li', abRowText(r) + (r.oneSided ? '　片側のみ' : ''));
    item.append(ExceptionAnalysis.controls(ctx, { code: 'ab', staff: ctx.ids.get(r.id) }));
    list.append(item);
  }
  box.append(
    list,
    el(
      'p',
      '日勤が2回以上で片側だけの人、または全体比率を回数に換算した目安の範囲を外れた人を表示しています。勤務条件を満たしていても、この配分が最善かは個別には検証していません。',
      'small'
    )
  );
  return box;
}
function searchCompletionNotice(meta) {
  if (!meta || !['FEASIBLE', 'DRAFT', 'OPTIMAL'].includes(meta.status)) return null;
  if (oldRemainderProof(meta)) {
    const box = resultReport('夜勤の端数を優先する旧版の表です', 'warning', '改善未確認');
    box.append(el('p', '連勤・日勤の種類を夜勤の端数より先に減らせるかは未確認です。'));
    return box;
  }
  const rounds = meta.workflow?.rounds,
    last = Array.isArray(rounds) ? rounds.at(-1) : null;
  const record = meta.search || last,
    reason = record?.reason;
  const stages = {
    conditions: '希望・人数・夜勤などの優先条件',
    overtime: '必要人数の超過と残業合計',
    overtime_fairness: '残業回数の配分',
    placement: '勤務の配置全体（夜勤・残業・A・Bの組み合わせ）',
    rest: '連休なしの例外',
    rest_balance: '連休回数の差',
    night_remainder: '連勤・日勤の種類と夜勤の端数配分',
    isolated_work: '公休に挟まれた出勤',
    rest_streak: '連続した公休',
    spacing: '残業の日付の間隔と集中'
  };
  const suffix = '_unconfirmed',
    stage = typeof reason === 'string' && reason.endsWith(suffix) ? reason.slice(0, -suffix.length) : null;
  const pending = Array.isArray(record?.unconfirmedStages)
    ? record.unconfirmedStages.filter(k => Object.hasOwn(stages, k))
    : [];
  let text;
  if (pending.length) text = '最適性を確認できなかった項目：' + pending.map(k => stages[k]).join('、') + '。';
  else if (Object.hasOwn(stages, stage)) text = `「${stages[stage]}」の最適性を確認できませんでした。`;
  else if (reason === 'stalled') text = 'すべての段階の最適性を確認する前に探索を終了しました。';
  const ended = last?.timeLimitReached
    ? '最終の探索は計算時間の上限で終了しました。'
    : last?.status === 'WORKER_ERROR'
      ? '追加計算でエラーが発生したため、先に得た候補を表示しています。'
      : (last || record)?.reason === 'stalled'
        ? '一定時間、改善する候補が見つからず終了しました。'
        : null;
  if (!text && !ended) return null;
  const box = resultReport('計算で確認しきれなかった項目', 'warning', '改善未確認');
  if (text) box.append(el('p', text));
  if (ended) box.append(el('p', ended, 'small'));
  return box;
}
// 残業可能な今期の職員だけを比較し、手直し後も実際の勤務から集計する。
// 出勤できる日数＝期間日数−max(公休の最低日数, 希望休の日数)。計算側（solver/input_data.py）と同じ式。
// 希望休が最低日数を超える人は、残の上限6回をこの比率で縮め、残業回数も比率で比べる。
function overtimeProfile(st, s = schedule()) {
  const n = days(),
    off = AutoRosterUI.active()
      ? (schedule().selectedQuota?.[st.id] ??
        data.autoHolidayPolicy?.staff[st.id]?.target ??
        st.monthlyDaysOff ??
        9)
      : (st.monthlyDaysOff ?? 9),
    normal = n - off,
    available = n - Math.max(off, new Set(s.requests[st.id] || []).size);
  if (normal <= 0 || available >= normal)
    return { available: Math.max(available, 0), normal: Math.max(normal, 0), proportional: false, cap: 6 };
  if (available <= 0) return { available: 0, normal, proportional: true, cap: 0 };
  return { available, normal, proportional: true, cap: Math.min(6, Math.ceil((6 * available) / normal)) };
}
// 残業可能な今期の職員だけを比較し、手直し後も実際の勤務から集計する。
function overtimeFairnessSummary() {
  const rows = activeStaff()
      .filter(st => st.type !== 'part' && st.canOvertime)
      .map(st => ({
        st,
        count: Array.from({ length: days() }, (_, i) => schedule().assignments[st.id]?.[i + 1]).filter(
          k => k === 'overtime'
        ).length,
        profile: overtimeProfile(st)
      })),
    box = el('div', undefined, 'result-fairness');
  if (!rows.length) return box;
  if (new Set(rows.map(r => r.count)).size > 1 || rows.some(r => r.st.overtimePreference)) {
    const line = el('div', '残業の配分を調べる', 'small');
    line.append(ExceptionAnalysis.controls(ExceptionAnalysis.context(), { code: 'overtimeBalance' }));
    box.append(line);
  }
  const minimumStaff = metadata()?.allocation?.overtimeGapMinimumStaff;
  if (Array.isArray(minimumStaff) && minimumStaff.length) {
    const map = inputData().map;
    const affected = rows.filter(
      r => r.count >= 4 && r.st.overtimeExact == null && minimumStaff.some(id => map[id] === r.st.id)
    );
    if (affected.length)
      box.append(
        el(
          'p',
          '前期実績や希望・固定・調整指定で中1日の残業があるため、月4回以上が必要です。対象は' +
            affected.map(r => r.st.name + '（' + r.count + '回）').join('、') +
            'です。'
        )
      );
  }
  if (
    !AutoRosterUI.active() &&
    schedule().creationMode !== 'auto' &&
    rows.some(r => r.st.overtimePreference || r.st.overtimeExact != null)
  ) {
    const total = rows.reduce((a, r) => a + r.count, 0),
      meta = metadata(),
      proof = normalProofApplies(meta) && meta?.overtimeFairness,
      map = inputData().map;
    box.append(el('p', '残業の配分：職員ごとの希望を反映し、同じ残業合計の中で調整しています。'));
    for (const r of rows)
      box.append(
        el(
          'p',
          `${r.st.name}：${r.count}回 ／ ${
            r.st.overtimeExact != null
              ? '確定' + r.st.overtimeExact + '回' + (r.count === r.st.overtimeExact ? '' : '（回数不一致）')
              : OvertimePreference.label(r.st.overtimePreference)
          }${
            r.st.overtimeExact == null && r.profile.proportional
              ? '（出勤できる日数' +
                r.profile.available +
                '日・上限' +
                r.profile.cap +
                '回。多めの目安も比率で調整）'
              : ''
          }`,
          'small'
        )
      );
    const same =
      proof?.preferenceApplied &&
      proof.total === total &&
      Object.keys(proof.byStaff || {}).length === rows.length &&
      Object.entries(proof.byStaff || {}).every(([id, c]) => {
        const r = rows.find(r => r.st.id === map[id]);
        return (
          r?.count === c &&
          (r.st.overtimeExact != null ? 0 : r.st.overtimePreference || 0) === proof.preferenceByStaff?.[id]
        );
      });
    if (rows.some(r => r.st.overtimeExact == null && r.st.overtimePreference))
      box.append(
        el(
          'p',
          same && CreationWorkflow.overtimeMinimumProven(meta)
            ? '人数不足・夜勤などの上位条件と残業合計を維持する範囲で、希望する残業配分との差が最少であることを確認しました。'
            : '残業の希望にさらに近づけられるかは、まだ確認できていません。',
          'small'
        )
      );
    return box;
  }
  const plain = rows.filter(r => !r.profile.proportional),
    scaled = rows.filter(r => r.profile.proportional),
    counts = plain.map(r => r.count),
    total = rows.reduce((a, r) => a + r.count, 0);
  const low = counts.length ? Math.min(...counts) : 0,
    high = counts.length ? Math.max(...counts) : 0,
    spread = high - low,
    ideal = Number(counts.length > 0 && total % counts.length !== 0);
  if (counts.length)
    box.append(
      el(
        'p',
        `残業（通し勤務ができる人）：${low}〜${high}回 ／ 差${spread}回${scaled.length ? '（出勤できる日数が少ない人を除く）' : ''}`
      )
    );
  for (const r of scaled)
    box.append(
      el(
        'p',
        `${r.st.name}：残${r.count}回（出勤できる日数${r.profile.available}日・上限${r.profile.cap}回。比率で比べています）`,
        'small'
      )
    );
  const meta = metadata(),
    proof =
      (normalProofApplies(meta) || meta?.optimizationPolicy === AutoHolidayPolicy.POLICY) &&
      meta?.overtimeFairness,
    map = inputData().map;
  const sameTable =
    proof &&
    proof.total === total &&
    Object.keys(proof.byStaff || {}).length === rows.length &&
    Object.entries(proof.byStaff || {}).every(([id, c]) => rows.find(r => r.st.id === map[id])?.count === c);
  if (!scaled.length && spread === ideal)
    box.append(el('p', '同じ残業合計では、これ以上均等にできない配分です。', 'small'));
  else if (
    proof &&
    CreationWorkflow.overtimeMinimumProven(meta) &&
    (sameTable || (!scaled.length && !proof.byStaff && proof.spread === spread && proof.total === total))
  )
    box.append(
      el(
        'p',
        scaled.length
          ? '出勤できる日数の比率で比べて、人数不足・夜勤などの上位条件と残業合計を維持する範囲で、この配分の差が最少であることを確認しました。'
          : '人数不足・夜勤などの上位条件と残業合計を維持する範囲で、この回数差が最少であることを確認しました。',
        'small'
      )
    );
  else box.append(el('p', 'この残業回数の差が避けられないかは、まだ確認できていません。', 'small'));
  return box;
}
function nightGapEligible(st) {
  return st.type !== 'part' && st.nightShiftType !== 'none';
}
function nightGapExcessMax() {
  const s = schedule();
  if (
    !hasTable() ||
    s.nightGapSpacing === false ||
    !usesNightGapSpacing(s.workSignature || s.meta?.signature)
  )
    return null;
  const n = days();
  let excess = 0;
  for (const st of activeStaff()) {
    if (!nightGapEligible(st)) continue;
    const nights = [];
    for (let d = 1; d <= n; d++) if (s.assignments[st.id]?.[d] === 'night') nights.push(d);
    if (nights.length < 2) continue;
    const limit = Math.ceil(n / nights.length) - 1;
    const blanks = [nights[0] - 1, n - nights.at(-1)];
    for (let i = 1; i < nights.length; i++) blanks.push(nights[i] - nights[i - 1] - 1);
    excess = Math.max(excess, Math.max(...blanks) - limit);
  }
  return excess;
}
// 前期の最後の同じ勤務から、今期に終わる組だけを集計する。履歴の空白は補わない。
function intervalStats(st, starts, shift) {
  const past = historyValues(st.id) || [],
    last = past.lastIndexOf(shift);
  const dates = last < 0 ? starts : [last - past.length + 1, ...starts];
  const pairs = dates.slice(1).map((end, i) => ({ start: dates[i], end, gap: end - dates[i] }));
  pairs.sort((a, b) => a.gap - b.gap);
  const shortest = pairs[0]?.gap ?? Number.MAX_SAFE_INTEGER;
  return { pairs, shortest, count: pairs.filter(p => p.gap === shortest).length, hasPrevious: last >= 0 };
}
function shiftIntervals({ st, starts, halves, thirds, pairs, shortest, count, hasPrevious }) {
  const name = st.name;
  const counts = el('span', undefined, 'placement-counts');
  counts.append(
    el('span', '前半・後半 ' + halves.join('・') + '回'),
    el('span', ' ／ ', 'placement-divider'),
    el('span', '序盤・中盤・終盤 ' + thirds.join('・') + '回')
  );
  if (!pairs.length) {
    const row = el('p', name + (starts.length ? '：今期1回・前期との間隔は不明' : '：今期0回'), 'small');
    row.append(counts);
    return row;
  }
  const details = el('details', undefined, 'placement-intervals'),
    list = el('ul', undefined, 'small');
  const short = day => {
    const d = dateAt(day);
    return `${d.getUTCMonth() + 1}/${d.getUTCDate()}`;
  };
  const summary = el(
    'summary',
    `${name}：最短${shortest}日（${count}組）・${hasPrevious ? '前期含む' : '今期のみ'}`
  );
  summary.append(counts);
  details.append(summary);
  for (const { start, end, gap } of pairs)
    list.append(el('li', `${gap}日間隔　${start <= 0 ? '前期' : ''}${short(start)} → ${short(end)}`));
  details.append(list);
  return details;
}
function monthlyPlacementCounts() {
  const panel = el('details'),
    n = days(),
    rows = schedule().assignments;
  panel.append(
    el('summary', '職員別の夜勤・残業の月内配分と間隔'),
    el(
      'p',
      '間隔が短い人から、同じ最短日数なら組数が多い人から表示します。職員名を開くと日付が分かります。',
      'small'
    ),
    el(
      'p',
      '16日→19日は3日間隔です。前期に同じ勤務の記録があれば、最後の1回から今期初回までを含めます。',
      'small'
    )
  );
  for (const [shift, label] of [
    ['night', '夜勤'],
    ['overtime', '残業']
  ]) {
    const entries = [];
    for (const st of activeStaff()) {
      if (st.type === 'part' || (shift === 'night' ? st.nightShiftType === 'none' : !st.canOvertime))
        continue;
      const starts = [];
      for (let d = 1; d <= n; d++) if (rows[st.id]?.[d] === shift) starts.push(d);
      const counts = parts =>
        Array.from(
          { length: parts },
          (_, i) =>
            starts.filter(d => d > Math.floor((i * n) / parts) && d <= Math.floor(((i + 1) * n) / parts))
              .length
        );
      const halves = counts(2),
        thirds = counts(3);
      const excess = a => Math.max(0, Math.max(...a) - Math.min(...a) - 1);
      entries.push({
        st,
        starts,
        halves,
        thirds,
        score: excess(halves) + excess(thirds),
        ...intervalStats(st, starts, shift)
      });
    }
    panel.append(el('h4', label));
    // 比べられる組がない人は末尾。日数と組数が同じなら従来の月内配分順を保つ。
    entries.sort((a, b) => a.shortest - b.shortest || b.count - a.count || b.score - a.score);
    for (const r of entries) panel.append(shiftIntervals(r));
  }
  return panel;
}
function allocationSummary() {
  const box = resultReport('回数と配分', 'info', '集計'),
    s = schedule(),
    explanation = el('details', undefined, 'result-explanation');
  explanation.append(el('summary', '数字の意味・計算の説明'));
  let overtime = 0,
    surplus = 0;
  for (const st of activeStaff())
    for (let d = 1; d <= days(); d++) if (s.assignments[st.id]?.[d] === 'overtime') overtime++;
  for (let d = 1; d <= days(); d++) {
    const count = countsAt(d),
      need = needsAt(d);
    for (let j = 0; j < 3; j++) surplus += Math.max(0, count[j] - need[j]);
  }
  const nightCounts = activeStaff()
    .filter(st => st.type !== 'part' && st.nightShiftType !== 'none')
    .map(st => Object.values(s.assignments[st.id] || {}).filter(k => k === 'night').length);
  if (nightCounts.length)
    box.append(
      statLine(
        '夜勤：',
        `${Math.min(...nightCounts)}〜${Math.max(...nightCounts)}回`,
        ` ／ 差${Math.max(...nightCounts) - Math.min(...nightCounts)}回`
      )
    );
  if (nightCounts.length && Math.max(...nightCounts) - Math.min(...nightCounts) > 1)
    box.append(ExceptionAnalysis.controls(ExceptionAnalysis.context(), { code: 'nightSpread' }));
  const remainderStaff = activeStaff().filter(
    st => st.nightRemainderPriority && st.type !== 'part' && st.nightShiftType !== 'none'
  );
  if (nightCounts.length && remainderStaff.length && s.creationMode !== 'auto' && !AutoRosterUI.active())
    box.append(
      el(
        'p',
        '夜勤の端数を優先：' +
          remainderStaff
            .map(
              st =>
                `${st.name} ${Object.values(s.assignments[st.id] || {}).filter(k => k === 'night').length}回`
            )
            .join('、'),
        'small'
      )
    );
  box.append(statLine('この表の残業：', `合計${overtime}回`, ` ／ 人数超過：延べ${surplus}人分`));
  if (s.creationMode !== 'auto' && !AutoRosterUI.active()) box.append(overtimeCycleSummary());
  box.append(overtimeFairnessSummary());
  explanation.append(
    el('p', '人数超過は朝・昼・夕の必要人数を超えた人数の合計です。', 'small'),
    abRatioSummary()
  );
  const m = metadata();
  if (m?.allocation?.fixedOvertimeDistribution)
    box.append(
      el(
        'p',
        '職員別の残業回数を先に決めています。配置・人数不足の最少判定は、その回数を維持した場合の結果です。',
        'small'
      )
    );
  if ((s.workSignature || '').includes('"periodBalance":true')) box.append(monthlyPlacementCounts());
  if (Number.isInteger(m?.allocation?.periodSevereReference))
    explanation.append(
      el(
        'p',
        '追加改善での最少判定は、夜勤後にできない希望休の増加を許容範囲に収めた場合の結果です。',
        'small'
      )
    );
  if (Number.isInteger(m?.allocation?.periodBalancePenalty))
    explanation.append(
      el(
        'p',
        '夜勤と残業は職員ごとに、勤務期間を2分割・3分割したときの各区間の回数差が1回以内になるよう調整します。',
        'small'
      )
    );
  const gap = nightGapExcessMax();
  if (gap !== null) explanation.append(el('p', `夜勤のない日が目安を最も超えた日数：${gap}日`, 'small'));
  if (m?.allocation?.overtimeSpacingProfile)
    explanation.append(
      el(
        'p',
        '残業の仕上げでは、配分を決めた後に各人の回数を保ち、中1日の残業と7日間で3回目以降の残業を、負担の重い職員から順に減らします。',
        'small'
      )
    );
  if (Number.isInteger(m?.allocation?.overtimeCrowding))
    explanation.append(
      el(
        'p',
        '月2〜4回の残業は、最初から最後までが短期間に固まる人を優先して分散し、各回の間隔も広げます。',
        'small'
      )
    );
  else if (Number.isInteger(m?.allocation?.overtimeEmptyThirds))
    explanation.append(
      el(
        'p',
        '残業が月3回の人は、期間の序盤・中盤・終盤に1回ずつを目指し、同じ条件なら約10日おきに分散します。',
        'small'
      )
    );
  if (Number.isInteger(m?.allocation?.abDistributionPenalty))
    explanation.append(
      el(
        'p',
        [OPTIMIZATION_POLICY, REMAINDER_POLICY, 'quality-first-26'].includes(m.optimizationPolicy)
          ? '同じ日のAとBを交換して、職員ごとの月間比率を全体に近づけます。その後、各人の月の回数を保ちながら10日間の集中を減らします。'
          : 'A・Bの仕上げでは、各人の月の回数を保ちながら連続する10日間への集中を減らします。',
        'small'
      )
    );
  if (m?.allocation?.staffingTargetFirst)
    explanation.append(
      el('p', '朝・昼・夕の人数超過を先に減らし、同じ超過なら残業合計が少ない表を優先します。', 'small')
    );
  if (m?.allocation?.before && Number.isInteger(m.allocation.overtimeReducedBy)) {
    const delta = m.allocation.overtimeReducedBy;
    box.append(
      el(
        'p',
        delta > 0
          ? `作り直す前より残業が${delta}回減りました。`
          : delta === 0
            ? '作り直す前と残業の合計回数は同じです。'
            : '作り直す前より残業が増えました。',
        'muted'
      )
    );
  }
  if (
    ['OPTIMAL', 'FEASIBLE', 'DRAFT'].includes(m?.status) &&
    normalProofApplies(m) &&
    m.allocation?.minimumOvertimeProven
  )
    box.append(
      el(
        'p',
        `${
          m.historyVerification?.issues?.some(i => i.reasons.some(r => r !== 'night_sequence'))
            ? '前期の未入力部分を計算上のみ公休と仮定した範囲で、'
            : historyNightWarnings().length
              ? '入力された前期実績を前提に、'
              : ''
        }必須条件と公休を守り、${
          m.allocation.preservedCommonExtraDaysOff > 0 ? '全員に配れている追加公休も維持し、' : ''
        }${
          m.allocation.fixedOvertimeDistribution !== false &&
          (s.workSignature || '').includes('"overtimeGapTiers":true')
            ? '職員別の残業回数を固定したうえで、'
            : ''
        }${
          Number.isInteger(m.allocation.periodPreferenceReference)
            ? '夜勤後の希望休の許容件数'
            : '夜勤後にできる希望休'
        }と夜勤回数の公平さ${
          m.allocation.staffingTargetFirst ? '、必要人数の超過を減らすこと' : ''
        }を優先した範囲で、残業合計が最少であることを確認しました。`,
        'small'
      )
    );
  else if (
    ['OPTIMAL', 'FEASIBLE', 'DRAFT'].includes(m?.status) &&
    m.optimizationPolicy === AutoHolidayPolicy.POLICY &&
    m.allocation?.minimumOvertimeProven
  )
    box.append(el('p', AutoRosterUI.minimumOvertimeText(m), 'small'));
  box.append(explanation);
  return box;
}
// 残の1サイクル1回（3.40）：表の実際の勤務から再集計する。件数から原因を推測せず、実際の残と一致する指定を示す。
function overtimeGapNotice() {
  if (!(schedule().workSignature || '').includes('"overtimeGapTiers":true')) return null;
  const previous = history(),
    items = [];
  for (const st of activeStaff()) {
    const row = schedule().assignments[st.id] || {};
    if (Object.values(row).filter(v => v === 'overtime').length !== 4) continue;
    for (let day = 1; day <= days(); day++) {
      const earlier = day <= 2 ? previous[st.id]?.at(day - 3) : row[day - 2];
      if (row[day] === 'overtime' && earlier === 'overtime')
        items.push({ id: st.id, day, text: `${st.name}：${dateLabel(day - 2)}・${dateLabel(day)}` });
    }
  }
  if (!items.length) return null;
  const box = resultReport('月4回の残業で中1日の組があります', 'warning', '配置を確認');
  const ctx = ExceptionAnalysis.context();
  for (const item of items)
    box.append(
      el('p', item.text),
      ExceptionAnalysis.controls(ctx, { code: 'gap', staff: ctx.ids.get(item.id), day: item.day })
    );
  return box;
}
function overtimeCycleSummary() {
  const s = schedule(),
    h = history(),
    short = d => {
      const dt = dateAt(d);
      return `${dt.getUTCMonth() + 1}/${dt.getUTCDate()}`;
    },
    found = [],
    unknown = [];
  for (const st of activeStaff()) {
    if (
      st.type === 'part' ||
      (!st.canOvertime && !Object.values(s.shiftRequests?.[st.id] || {}).includes('overtime'))
    )
      continue;
    // solver/input_data.py の history_verification と同じ。保存表でも当時の実績から判定する。
    const past = h[st.id] || [];
    if (past.length < 7 && !past.some(v => ['off', 'nightOff', 'overtime'].includes(v)))
      unknown.push(st.name);
    const row = s.assignments[st.id],
      sources = new Map();
    const specified = day => {
      const labels = OvertimeCycles.sources(s, st.id, day);
      if (labels.length) sources.set(day, labels.join('・'));
      return labels.length > 0;
    };
    for (const c of OvertimeCycles.scan(row, days(), specified, past)) {
      const details = [];
      for (let d = c.start; d <= c.end; d++)
        if (sources.has(d)) details.push(`${short(d)} ${sources.get(d)}`);
      found.push({ ...c, name: st.name, details });
    }
  }
  const note = unknown.length ? `。前期からの持ち越しは未確認（${unknown.join('、')}）` : '';
  if (!found.length)
    return note
      ? el('p', '残の1サイクル1回：入力範囲で超過なし' + note, 'small danger')
      : el('p', '残の1サイクル1回：守れています', 'small ok-line');
  const total = found.reduce((t, c) => t + c.count, 0);
  const describe = c =>
    `${c.name} ${short(c.start)}〜${short(c.end)}${c.details.length ? '（' + c.details.join('、') + '）' : ''}`;
  const summary = el('div');
  summary.append(
    el(
      'p',
      `残の1サイクル1回：2回目が${total}件（${found.map(describe).join('、')}）${note}`,
      note ? 'small danger' : 'small'
    ),
    ExceptionAnalysis.controls(ExceptionAnalysis.context(), { code: 'cycle' })
  );
  return summary;
}
// 保存時の条件でも手直しした最新の表でも、公休の実際のまとまりから再集計する。
function consecutiveRestSummary() {
  const box = el('div', undefined, 'consecutive-rest-summary'),
    staff = activeStaff().filter(st => st.minConsecutiveRest || st.noConsecutiveRest);
  if (!staff.length) return box;
  const title = el('strong', '連休の確認');
  title.append(el('span', '集計', 'result-report-status screen-only'));
  box.append(title);
  const s = schedule(),
    past = history(),
    short = d => {
      const dt = dateAt(d);
      return `${dt.getUTCMonth() + 1}/${dt.getUTCDate()}`;
    },
    compared =
      AutoRosterUI.active() || s.creationMode === 'auto'
        ? []
        : staff.filter(st => st.minConsecutiveRest && !(s.fairnessExcludedStaff || []).includes(st.id));
  if (compared.length >= 2) {
    const counts = compared.map(
        st =>
          ConsecutiveRest.counted(
            s.assignments[st.id],
            days(),
            d => (s.requests[st.id] || []).includes(d) || s.locked?.[st.id]?.[d] === 'off'
          ).length
      ),
      high = Math.max(...counts),
      low = Math.min(...counts);
    box.append(
      el(
        'p',
        `連休の回数の差：${low}〜${high}回（差${high - low}回）${high - low > 1 ? ' ・ 1回を超えています' : '（守れています）'}`,
        'rest-balance-summary ' + (high - low > 1 ? 'danger' : 'ok-line')
      )
    );
  }
  for (const st of staff) {
    if (st.noConsecutiveRest) {
      const found = ConsecutiveRest.forbidden(
          s.assignments[st.id],
          days(),
          d => (s.requests[st.id] || []).includes(d) || s.locked?.[st.id]?.[d] === 'off',
          past[st.id]?.at(-1) === 'off'
        ),
        dates = found.map(b => `${b.start >= 1 ? short(b.start) : '前期'}〜${short(b.end)}`).join('、');
      box.append(
        el(
          'p',
          `${st.name}：連休なし${found.length ? ' ・ 例外' + found.reduce((t, b) => t + b.count, 0) + '件（' + dates + '）' : '（守れています）'}`,
          found.length ? 'danger small' : 'small ok-line'
        )
      );
    } else {
      const blocks = ConsecutiveRest.ranges(s.assignments[st.id], days()),
        dates = blocks.map(b => `${short(b.start)}〜${short(b.end)}`).join('、');
      box.append(
        el(
          'p',
          `${st.name}：連休${blocks.length}回／必要${st.minConsecutiveRest}回${dates ? '（' + dates + '）' : ''}${blocks.length < st.minConsecutiveRest ? ' ・ ' + (st.minConsecutiveRest - blocks.length) + '回不足' : ''}`,
          blocks.length < st.minConsecutiveRest ? 'danger small' : 'small ok-line'
        )
      );
    }
  }
  return box;
}

function validExtension(st) {
  const time = v => typeof v === 'string' && /^(?:[01]\d|2[0-3]):[0-5]\d$/.test(v);
  return (
    st.type === 'part' && time(st.endTime) && time(st.extensionEndTime) && st.endTime < st.extensionEndTime
  );
}
// 本人の通常終了時と、人数が減り得る他の職員の退勤時に検査する。
// 同時刻の交代は出勤者を含め、退勤者を含めない。延長分は加算しない。
function partExtensionDays(st, staff, rows, needs) {
  const result = new Set();
  if (!validExtension(st)) return result;
  const start = timeMinutes(st.endTime),
    end = timeMinutes(st.extensionEndTime);
  for (let d = 1; d <= needs.length; d++) {
    const required = needs[d - 1][1];
    if (!required || rows[st.id]?.[d] !== 'part') continue;
    const spans = [],
      times = new Set([start]);
    for (const other of staff) {
      if (other.id === st.id) continue;
      const span = regularSpan(other, rows[other.id]?.[d]);
      if (!span || span[1] <= start || span[0] >= end) continue;
      spans.push(span);
      if (span[1] < end) times.add(span[1]);
    }
    for (const t of times) {
      if (spans.filter(([from, to]) => from <= t && t < to).length < required) {
        result.add(d);
        break;
      }
    }
  }
  return result;
}
function monthTable(
  editable = false,
  {
    onLandscape = null,
    reportsShown = false,
    landscape = false,
    onNotices = null,
    actions = null,
    editNotice = null,
    onEdit = editShift
  } = {}
) {
  const n = days(),
    meta = metadata(),
    manual = manualEntries(),
    exMap = inputData().map,
    flagged = new Set(
      (meta?.ruleExceptions || [])
        .filter(e => e.day)
        .flatMap(e =>
          ['no_consecutive_rest', 'rest_streak'].includes(e.code)
            ? Array.from(
                { length: e.end - Math.max(1, e.start) + 1 },
                (_, i) => exMap[e.staff] + ':' + (Math.max(1, e.start) + i)
              )
            : [exMap[e.staff] + ':' + e.day]
        )
    ),
    wrap = el('div', undefined, 'month-wrap'),
    sc = el('div', undefined, 'scroll'),
    table = el('table', undefined, 'month-table'),
    head = el('tr'),
    week = el('tr');
  for (const { st, day } of manual) flagged.add(st.id + ':' + day);
  if (activeStaff().some(st => st.minConsecutiveRest || st.noConsecutiveRest))
    wrap.classList.add('has-rest-summary');
  if (!landscape) {
    const rest = consecutiveRestSummary();
    if (rest.children.length) wrap.append(onLandscape ? foldReport('連休の確認', rest) : rest);
  }
  if (!landscape) {
    const heading = el('div', undefined, 'month-heading'),
      title = el('h3', '公休表　', 'month-title');
    title.append(
      el(
        'span',
        `${state.year}年 ${dateLabel(1).split('（')[0]}〜${dateLabel(n).split('（')[0]}${meta?.status === 'DRAFT' ? '（不足あり）' : meta?.status === 'INVALID' ? '（要修正・使用不可）' : ''}`,
        'month-period'
      )
    );
    heading.append(title);
    if (onLandscape)
      heading.append(button('横画面で見る', onLandscape, 'primary month-landscape-button screen-only'));
    wrap.append(heading);
  }
  if (landscape)
    table.setAttribute(
      'style',
      `--landscape-days:${n};--landscape-font-columns:${(10.75 + 1.55 * n).toFixed(2)};--landscape-border-budget:${n + 6}px`
    );
  if (editNotice) wrap.append(editNotice);
  if (editable && !landscape)
    wrap.append(el('p', '表のマスを押すと、その日の勤務を変更できます。', 'month-operations muted'));
  if (schedule().creationMode === 'auto')
    wrap.append(
      el(
        'p',
        '採用した最低公休：' +
          activeStaff()
            .map(st => st.name + ' ' + (schedule().selectedQuota?.[st.id] ?? st.monthlyDaysOff) + '日')
            .join(' ／ '),
        'legend'
      )
    );
  const summaryColumns = [
    ['off', '公休', '公休の日数', '休'],
    ['overtime', '残業', '残業（残）の回数', '残'],
    ['night', '夜勤', '夜勤の回数', '夜'],
    ['early', 'A', 'A（早出）の回数', 'A'],
    ['late', 'B', 'B（遅出）の回数', 'B']
  ];
  const nameHead = el('th', '職員', 'name');
  nameHead.rowSpan = 2;
  head.append(nameHead);
  for (let d = 1; d <= n; d++) {
    const dt = dateAt(d),
      w = dt.getUTCDay(),
      cls = w === 0 ? 'sun' : w === 6 ? 'sat' : '';
    const monthStart = d === 1 || dt.getUTCDate() === 1,
      cell = el(
        'th',
        landscape
          ? String(dt.getUTCDate())
          : monthStart
            ? `${dt.getUTCMonth() + 1}/${dt.getUTCDate()}`
            : String(dt.getUTCDate()),
        cls
      );
    if (landscape && monthStart) {
      cell.prepend(el('small', `${dt.getUTCMonth() + 1}月`, 'landscape-month'));
      cell.setAttribute('aria-label', dateLabel(d));
    }
    head.append(cell);
    week.append(el('th', '日月火水木金土'[w], cls));
  }
  for (const [shift, label, description, compactLabel] of summaryColumns) {
    const th = el('th', landscape ? compactLabel : label, 'total count-' + shift);
    th.rowSpan = 2;
    th.setAttribute('aria-label', description);
    head.append(th);
  }
  table.append(head, week);
  const staff = activeStaff(),
    needs = Array.from({ length: n }, (_, i) => effectiveNeedsAt(i + 1));
  for (const group of rosterTeams()) {
    for (const st of group.staff) {
      const extensions = partExtensionDays(st, staff, schedule().assignments, needs);
      const a = schedule().assignments[st.id] || {},
        values = Array.from({ length: n }, (_, i) => a[i + 1]),
        row = el('tr', undefined, 'roster-staff-row');
      const nameCell = el(
        'th',
        landscape ? st.name.replace(/\s+/gu, '') : st.name,
        'name' + (group.code ? ' team-' + group.code : '')
      );
      if (landscape) nameCell.setAttribute('title', st.name);
      nameCell.setAttribute(
        'aria-label',
        st.name + (group.code ? '（' + (group.code === 'part' ? 'パート' : '区分' + group.code) + '）' : '')
      );
      row.append(nameCell);
      for (let d = 1; d <= n; d++) {
        const td = weekendCell(el('td', undefined, a[d] || ''), d),
          excepted = flagged.has(st.id + ':' + d);
        const extended = extensions.has(d);
        td.append(
          el(
            'span',
            extended ? 'P残' : shiftText(st.id, d, a[d]),
            extended ? 'shift-mark part-extension' : 'shift-mark'
          )
        );
        if (extended && !editable)
          td.setAttribute('aria-label', st.name + ' ' + dateLabel(d) + ' パート延長勤務');
        if (schedule().adjustments?.[st.id]?.[d]) {
          td.classList.add('adjusted');
          td.append(el('small', '調', 'adjustment-mark'));
          td.setAttribute('title', '作成後の調整指定');
        }
        if (excepted) td.classList.add('exception');
        if ((schedule().requests?.[st.id] || []).includes(d) || schedule().shiftRequests?.[st.id]?.[d]) {
          td.classList.add('wished');
        }
        const excluded = exclusionsAt(st.id, d);
        if (excluded.length) {
          td.classList.add('excluded-wish');
          td.setAttribute(
            'title',
            (schedule().adjustments?.[st.id]?.[d] ? '作成後の調整指定 ／ ' : '') +
              '除外希望：' +
              exclusionText(excluded)
          );
        }
        if (editable) {
          const pin = schedule().locked?.[st.id]?.[d],
            mismatch = pin && pin !== a[d];
          const lockLabel = mismatch
            ? '（固定は' + shiftText(st.id, d, pin, true) + '）'
            : pin
              ? '（固定）'
              : '';
          if (mismatch) {
            td.classList.add('lock-conflict');
            const hint = '固定は' + shiftText(st.id, d, pin, true) + 'です';
            td.setAttribute('title', td.title ? td.title + ' ／ ' + hint : hint);
          } else if (pin) td.classList.add('locked');
          td.tabIndex = 0;
          td.setAttribute('role', 'button');
          td.setAttribute(
            'aria-label',
            `${st.name} ${dateLabel(d)} ${extended ? 'パート延長勤務' : shiftText(st.id, d, a[d], true)}${lockLabel}${excepted ? '（例外）' : ''}${excluded.length ? '（除外希望：' + exclusionText(excluded) + '）' : ''}を変更`
          );
          td.onclick = () => {
            if (!state.busy) {
              state.day = d;
              onEdit(st, d);
            }
          };
          td.onkeydown = e => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault();
              td.onclick();
            }
          };
          td.classList.add('editable');
        }
        row.append(td);
      }
      for (const [shift, label] of summaryColumns) {
        const partTotal = shift === 'overtime' && st.type === 'part';
        const count = partTotal ? extensions.size : values.filter(k => k === shift).length,
          cell = el('td', String(count), 'total count-' + shift);
        const paid =
            shift === 'off' ? values.filter((k, i) => k === 'off' && paidLeaveAt(st.id, i + 1)).length : 0,
          description = `${st.name} ${partTotal ? '延長勤務' : label}：${count}${shift === 'off' ? '日' : '回'}${paid ? '（有給' + paid + '日を含む）' : ''}`;
        cell.setAttribute('aria-label', description);
        if (paid) cell.setAttribute('title', description);
        row.append(cell);
      }
      table.append(row);
    }
  }
  const counts = Array.from({ length: n }, (_, i) => countsAt(i + 1));
  // 人数欄も勤務の日付にそろえ、右端の個人集計の下は空欄にする。
  function countRow(label, cls = 'count-row') {
    const row = el('tr', undefined, cls),
      name = el('th', '', 'name');
    name.setAttribute('aria-label', label + 'の人数');
    row.append(name);
    return row;
  }
  function appendCountRow(row) {
    const blank = el('td', '', 'total');
    blank.colSpan = summaryColumns.length;
    blank.setAttribute('aria-hidden', 'true');
    row.append(blank);
    table.append(row);
  }
  ['朝7:00', '昼10:00', '夕17:45'].forEach((label, i) => {
    const row = countRow(label, i ? 'count-row' : 'count-row first');
    for (let d = 1; d <= n; d++) {
      const c = counts[d - 1][i],
        need = needs[d - 1][i],
        normal = needsAt(d)[i],
        td = weekendCell(
          el('td', String(c), c < need ? 'short' : c < normal ? 'relaxed' : c > normal ? 'surplus' : ''),
          d
        );
      td.setAttribute(
        'aria-label',
        `${dateLabel(d)} ${label}：${c}人${c < need ? '（人数不足）' : c < normal ? '（日曜の人数緩和）' : c > normal ? '（人数超過）' : ''}`
      );
      row.append(td);
    }
    appendCountRow(row);
  });
  const nightRow = countRow('夜勤');
  for (let d = 1; d <= n; d++) {
    const count = activeStaff().filter(st => schedule().assignments[st.id]?.[d] === 'night').length,
      cell = weekendCell(el('td', String(count), count !== 1 ? 'short' : ''), d);
    cell.setAttribute(
      'aria-label',
      `${dateLabel(d)} 夜勤：${count}人${count === 0 ? '、未配置' : count > 1 ? '（人数超過）' : ''}`
    );
    nightRow.append(cell);
  }
  appendCountRow(nightRow);
  sc.append(table);
  // 詳細な報告がない横表示・印刷にも、希望休の配置の注意を残す。
  const pref = displayedNightPreferences(meta),
    notices = el('div', undefined, 'month-notices');
  if (manual.length) notices.append(manualNotice(manual));
  if ((!meta || (!landscape && meta.unverified)) && (landscape || !reportsShown)) {
    notices.append(el('p', UNCHECKED_TABLE, 'legend'));
    if (!completeCurrentTable()) notices.append(el('p', INCOMPLETE_TABLE, 'legend'));
  }
  if (landscape) {
    if (meta?.status === 'INVALID') {
      const box = resultReport('条件に合わない勤務があります。使用前に修正が必要です', 'error', '要修正'),
        reported = new Set(visibleRuleExceptions(meta).map(reportIssueKey)),
        items = (meta.validationErrors || []).filter(e => !reported.has(reportIssueKey(e)));
      if (meta.unverified) box.append(el('p', completeCurrentTable() ? UNCHECKED_TABLE : INCOMPLETE_TABLE));
      if (items.length) {
        const list = el('ul');
        for (const e of items) list.append(el('li', errorsText([e], exMap)));
        box.append(list);
      }
      notices.append(box);
    }
    if (meta?.status === 'DRAFT') notices.append(shortfallPanel(meta));
    const exceptions = exceptionPanel(meta, { landscape: true });
    if (exceptions) notices.append(exceptions);
    const surplus = ExceptionAnalysis.surplusPanel();
    if (surplus) notices.append(surplus);
  }
  if (!reportsShown || landscape) {
    const boundary = historyVerificationPanel(meta);
    if (boundary) notices.append(boundary);
  }
  if (!reportsShown) {
    const gaps = overtimeGapNotice();
    if (gaps) notices.append(gaps);
    const completion = searchCompletionNotice(meta),
      ratios = monthlyAbRatios(),
      warning = abRatioNotice(ratios);
    if (completion) notices.append(completion);
    if (warning) notices.append(warning);
    else if (!landscape && ratios.rows.length) wrap.append(el('p', abRatioStatus(ratios), 'small'));
  }
  if (!reportsShown && pref?.unmet?.length && (ready() || meta?.status === 'DRAFT')) {
    const map = inputData().map;
    notices.append(
      el(
        'p',
        '夜勤後にできなかった希望休（休みは維持）：' +
          pref.unmet
            .map(
              e => (activeStaff().find(st => st.id === map[e.staff])?.name || '職員') + ' ' + dateLabel(e.day)
            )
            .join('、'),
        'legend'
      )
    );
  }
  if (notices.children.length) {
    if (onNotices) onNotices(notices);
    else wrap.append(notices);
  }
  wrap.append(sc);
  if (!landscape && actions) wrap.append(actions);
  return wrap;
}

// 保存表と条件変更後の表だけは参照専用。検査中は表示中の作業表に限り、応答後に描き直す。
function openLandscapeTable(record = null, position = {}) {
  if (state.busy || (!record && !hasTable())) return;
  let enlarged = !!position.enlarged;
  const location = () => ({ enlarged, left: scroll?.scrollLeft || 0, top: scroll?.scrollTop || 0 });
  const edit = (st, day) => {
    const saved = location();
    editShift(st, day, () => openLandscapeTable(null, saved));
  };
  const stale = !record && workChanged(),
    build = () => {
      let notices = el('div', undefined, 'month-notices');
      const table = monthTable(!record && !stale && !state.archiveView, {
        landscape: true,
        onEdit: edit,
        onNotices: value => {
          notices = value;
        }
      });
      return {
        table,
        notices,
        status: metadata()?.status,
        period: `${state.year}年 ${dateLabel(1).split('（')[0]}〜${dateLabel(days()).split('（')[0]}`
      };
    },
    view = record ? withSavedTable(record, build) : withWorkingTable(build);
  if (stale) view.notices.append(el('p', '最新の条件とは異なる条件で作成した表です。', 'legend'));
  const d = modal('公休表');
  $('dialog').setAttribute('aria-label', '公休表の横画面');
  $('dialog').classList.add('landscape-dialog');
  d.className = 'landscape-body';
  const scroll = view.table.querySelector?.('.scroll');
  if (enlarged) d.className += ' landscape-enlarged';
  const zoom = button('文字を大きく', () => {
    enlarged = !enlarged;
    d.className = 'landscape-body' + (enlarged ? ' landscape-enlarged' : '');
    zoom.textContent = enlarged ? '標準の大きさ' : '文字を大きく';
    zoom.setAttribute('aria-pressed', String(enlarged));
  });
  zoom.textContent = enlarged ? '標準の大きさ' : '文字を大きく';
  zoom.setAttribute('aria-pressed', String(enlarged));
  const heading = d.children[0],
    dialogClose = heading.children[1],
    title = el('div', undefined, 'landscape-title'),
    line = el('div', undefined, 'landscape-title-line');
  line.append(heading.children[0]);
  title.append(line, el('span', view.period, 'landscape-period'));
  heading.replaceChildren(title, zoom, dialogClose);
  const pending =
    !record &&
    !stale &&
    !state.archiveView &&
    tableCheck?.status === 'pending' &&
    tableCheck.identity === tableCheckIdentity();
  if (pending)
    tableCheck.redraw = () => {
      if ($('dialog').open && d.children[0] === heading) openLandscapeTable(null, location());
    };
  // 件数が変わらなくても、検査の状態は閉じたまま分かるようにする。
  if (view.notices.children.length) {
    const panel = el('section', undefined, 'landscape-notice-panel'),
      panelHeading = el('div', undefined, 'landscape-notice-heading');
    panel.id = 'landscape-notice-panel';
    panel.hidden = true;
    panel.setAttribute('aria-label', '注意の詳細');
    const count = `注意${view.notices.children.length}件`,
      label = pending
        ? '確認中'
        : !view.status
          ? '未確認'
          : view.status === 'INVALID'
            ? '要修正'
            : view.status === 'DRAFT'
              ? '不足'
              : count;
    const toggle = button(
      label,
      () => {
        panel.hidden = !panel.hidden;
        toggle.setAttribute('aria-expanded', String(!panel.hidden));
        if (!panel.hidden) close.focus();
      },
      'landscape-notice-button'
    );
    toggle.setAttribute('aria-expanded', 'false');
    toggle.setAttribute('aria-controls', panel.id);
    const dismiss = () => {
        panel.hidden = true;
        toggle.setAttribute('aria-expanded', 'false');
        toggle.focus();
      },
      close = button('注意を閉じる', dismiss);
    panelHeading.append(el('h3', count), close);
    decorateRosterExplanations(view.notices, 'warning');
    panel.append(panelHeading, view.notices);
    panel.onkeydown = e => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        dismiss();
      }
    };
    line.append(toggle);
    d.append(panel);
  }
  d.append(view.table);
  if (scroll) {
    scroll.scrollLeft = position.left || 0;
    scroll.scrollTop = position.top || 0;
  }
}
// 保存表は当時の勤務条件で描画する。表示用のチームだけ現在の職員設定を使う。
function withSavedTable(record, fn) {
  const oldData = data,
    oldYear = state.year,
    oldMonth = state.month,
    oldView = state.archiveView;
  try {
    data = {
      staff: staffWithCurrentTeams(clone(record.staff)),
      preferences: clone(record.preferences),
      schedules: { [record.period]: clone(record.schedule) },
      ...(record.autoHolidayPolicy ? { autoHolidayPolicy: clone(record.autoHolidayPolicy) } : {})
    };
    [state.year, state.month] = record.period.split('-').map(Number);
    state.archiveView = true;
    return fn();
  } finally {
    data = oldData;
    state.year = oldYear;
    state.month = oldMonth;
    state.archiveView = oldView;
  }
}
function saveTableDialog() {
  if (!hasTable()) return;
  ensureWorkSnapshot();
  const d = modal('この表を保存'),
    name = input('text', key() + ' 公休表', { maxlength: 80, required: '' }),
    error = el('p', '', 'danger');
  d.append(
    field('表の名前', name),
    el('p', '新しく作っても、条件を変えても、この表は残ります。', 'muted'),
    error,
    button(
      '保存する',
      () => {
        const title = name.value.trim();
        if (!title) {
          error.textContent = '名前を入力してください。';
          return;
        }
        const record =
          workChanged() && schedule().workSnapshot
            ? {
                ...clone(schedule().workSnapshot),
                id: crypto.randomUUID(),
                name: title,
                createdAt: new Date().toISOString()
              }
            : AutoRosterUI.active()
              ? AutoRosterUI.capture(title, crypto.randomUUID())
              : RosterStorage.capture(data, key(), title, crypto.randomUUID());
        data.savedTables.push(record);
        if (!save(true)) {
          data.savedTables.pop();
          error.textContent = state.storageError;
          return;
        }
        $('dialog').close();
        toast('保存した表に追加しました');
      },
      'primary wide'
    )
  );
}
function deleteSavedTable(id) {
  const record = data.savedTables.find(r => r.id === id);
  if (!record || !confirm('「' + record.name + '」を削除しますか？')) return;
  const old = data.savedTables;
  data.savedTables = old.filter(r => r.id !== id);
  if (!save(true)) {
    data.savedTables = old;
    render();
    return;
  }
  render();
  toast('保存した表を削除しました');
}
// 保存表の閲覧では、正本・表示期間・検査状態を切り替えない。
function previewSavedTable(record) {
  const view = $('view'),
    panel = card(),
    back = button('保存一覧に戻る', () => setTab('saved'), 'secondary wide');
  panel.append(
    back,
    el('h2', record.name),
    el('p', '保存時の表を閲覧中です。現在の入力と作業表は変わりません。', 'muted'),
    button('反映する内容を確認', () => savedApplyDialog(record), 'primary wide'),
    button('印刷する（A4横）', () => window.print(), 'wide')
  );
  const print = el('div', undefined, 'print-only');
  withSavedTable(record, () => {
    appendResultReports(panel);
    panel.append(monthTable(false, { onLandscape: () => openLandscapeTable(record), reportsShown: true }));
    decorateRosterExplanations(panel);
    print.append(monthTable());
  });
  view.replaceChildren(panel, print);
  back.focus({ preventScroll: true });
  panel.scrollIntoView?.({ block: 'start' });
}
function savedInputChanges(record) {
  const current = data.schedules[record.period] || {},
    saved = record.schedule,
    period = [],
    common = [];
  const [year, month] = RosterStorage.periodParts(record.period);
  const date = day => {
    const dt = dateAt(Number(day), year, month);
    return dt.getUTCMonth() + 1 + '月' + dt.getUTCDate() + '日';
  };
  const dates = days =>
    [...(days || [])]
      .sort((a, b) => a - b)
      .map(date)
      .join('、') || 'なし';
  const shifts = row =>
    Object.entries(row || {})
      .map(
        ([d, v]) =>
          date(d) +
          ' ' +
          [v]
            .flat()
            .map(k => LONG[k])
            .join('・')
      )
      .join('、') || 'なし';
  const people = new Map([...record.staff, ...data.staff].map(st => [st.id, st.name]));
  function change(list, label, a, b) {
    if (a !== b) list.push(label + '：' + a + ' → ' + b);
  }
  const count = v => (v ? v.join('・') : '共通設定');
  const slots = v => (v.sundayReductionSlots || [0, 1]).map(i => ['朝', '昼', '夕'][i]).join('・');
  const a = data.preferences,
    b = record.preferences;
  change(common, '必要人数（朝・昼・夕）', count(a.staffing.requiredStaff), count(b.staffing.requiredStaff));
  change(common, '日曜の緩和上限', a.staffing.maxReducedSundays + '日', b.staffing.maxReducedSundays + '日');
  change(common, '日曜の緩和時間帯', slots(a.staffing), slots(b.staffing));
  change(common, '追加公休の差', a.maxExtraOffSpread + '日', b.maxExtraOffSpread + '日');
  for (const d of new Set([
    ...Object.keys(current.dailyRequiredStaff || {}),
    ...Object.keys(saved.dailyRequiredStaff || {})
  ])) {
    change(
      period,
      date(d) + ' 必要人数（朝・昼・夕）',
      count(current.dailyRequiredStaff?.[d]),
      count(saved.dailyRequiredStaff?.[d])
    );
  }
  for (const [key, label, format] of [
    ['paidLeave', '有給', dates],
    ['requests', '希望休（有給含む）', dates],
    ['shiftRequests', '希望勤務', shifts],
    ['excludedShifts', '除外希望', shifts],
    ['locked', '固定勤務', shifts],
    ['requestReviewed', '希望の確認', v => (v ? '済' : '未')]
  ]) {
    for (const id of new Set([...Object.keys(current[key] || {}), ...Object.keys(saved[key] || {})])) {
      change(
        period,
        (people.get(id) || '職員') + ' ' + label,
        format(current[key]?.[id]),
        format(saved[key]?.[id])
      );
    }
  }
  for (const [key, label] of [
    ['fairnessExcludedStaff', '公休比較から除外'],
    ['nightRestRequiredStaff', '希望休を夜勤後に配置']
  ]) {
    const names = ids =>
      (ids || [])
        .map(id => people.get(id) || '職員')
        .sort()
        .join('、') || 'なし';
    change(period, label, names(current[key]), names(saved[key]));
  }
  for (const [id, row] of Object.entries(saved.history || {})) {
    if (!current.history?.[id])
      period.push((people.get(id) || '職員') + ' 前期：未入力 → ' + row.map(v => SHIFT[v]).join('・'));
  }
  return { period, common };
}
function savedApplyDialog(record) {
  const d = modal('反映する内容を確認'),
    { period, common } = savedInputChanges(record);
  const missing = record.staff.filter(st => !data.staff.some(v => v.id === st.id));
  d.append(
    el('p', record.period + '「' + record.name + '」の勤務を作業表に反映します。保存した控えは変わりません。')
  );
  const current = data.schedules[record.period];
  if (current?.adjustments || current?.adjustmentDraft || record.schedule.adjustments)
    d.append(el('p', '調整指定と調整案は引き継ぎません。', 'muted'));
  if (workPeriods(data).includes(record.period))
    d.append(
      el(
        'p',
        'この期間の作業表は置き換わります。今の表も残す場合は、先に「この表を保存」を使ってください。',
        'danger'
      )
    );
  if (missing.length)
    d.append(el('p', '職員一覧に追加されます：' + missing.map(st => st.name).join('、'), 'danger'));
  d.append(
    el(
      'p',
      '選択しなければ現在の入力と共通設定を使います。登録済みの職員条件・対象設定・入力済みの前期実績は維持します。',
      'muted'
    )
  );
  function choice(text, changes) {
    if (!changes.length) return null;
    const label = el('label', undefined, 'check'),
      box = input('checkbox', '1'),
      list = el('ul');
    box.checked = false;
    label.append(box, el('strong', text));
    for (const line of changes) list.append(el('li', line));
    d.append(label, el('p', '現在 → 保存時', 'muted'), list);
    return box;
  }
  const inputs = choice('この期間の入力も保存時に戻す', period);
  const settings = choice('全期間の共通設定も保存時に戻す', common);
  d.append(
    button(
      '作業表に反映する',
      () => {
        if (!$('dialog').open || !data.savedTables.includes(record)) return;
        const restoreInput = !!inputs?.checked,
          restoreSettings = !!settings?.checked;
        if (
          (restoreInput || restoreSettings) &&
          !confirm(
            [restoreInput ? 'この期間の入力' : '', restoreSettings ? '全期間の共通設定' : '']
              .filter(Boolean)
              .join('と') + 'を保存時の内容で上書きします。よろしいですか？'
          )
        )
          return;
        $('dialog').close();
        return openSavedTable(record.id, { restoreInput, restoreSettings });
      },
      'primary wide'
    ),
    button('キャンセル', () => $('dialog').close(), 'secondary wide')
  );
}
// 反映直後だけ元に戻せる。非同期の検査結果以外に変更があれば、後の編集を優先する。
let savedUndo = null;
function savedUndoKey() {
  return JSON.stringify(data, (k, v) => (k === 'meta' ? undefined : v));
}
function canUndoSaved() {
  if (
    savedUndo &&
    (state.busy ||
      state.tab !== 'schedule' ||
      savedUndo.period !== key() ||
      savedUndo.after !== savedUndoKey())
  )
    savedUndo = null;
  return !!savedUndo;
}
function undoSavedTable() {
  if (!canUndoSaved() || !storageCurrent()) return;
  const { before, previous } = savedUndo,
    after = data,
    year = state.year,
    month = state.month;
  data = before;
  state.year = previous.year;
  state.month = previous.month;
  if (!persistOpenedTable('反映前の状態を保存できませんでした。現在の内容を残しています。')) {
    data = after;
    state.year = year;
    state.month = month;
    render();
    return;
  }
  savedUndo = null;
  clearTimeout(tableCheckTimer);
  tableCheck = null;
  state.day = previous.day;
  state.error = null;
  render();
  toast('反映前の状態に戻しました');
}
function renderSaved(view) {
  const c = card('保存した表');
  if (!data.savedTables.length)
    c.append(el('p', 'まだ保存した表はありません。公休表の「この表を保存」から控えを残せます。', 'muted'));
  for (const r of [...data.savedTables].reverse()) {
    const row = el('div', undefined, 'saved-table-row');
    row.append(
      el('strong', r.name),
      el('p', r.period + ' ／ ' + new Date(r.createdAt).toLocaleString('ja-JP'), 'muted'),
      button('開く', () => previewSavedTable(r), 'wide'),
      button('削除', () => deleteSavedTable(r.id), 'plain danger')
    );
    c.append(row);
  }
  view.append(c);
}
async function openSavedTable(id, { restoreInput = false, restoreSettings = false } = {}) {
  if (state.busy || state.loadError) return false;
  if (BackgroundJob.load()) {
    state.error = '作成結果を再取得するか、受け取りを取り消してから反映してください。';
    render();
    return false;
  }
  const record = data.savedTables.find(r => r.id === id);
  if (!record) return false;
  const before = clone(data),
    previous = { year: state.year, month: state.month, mode: state.mode, tab: state.tab, day: state.day };
  try {
    prepareWorkSnapshots();
    const registered = new Set(data.staff.map(st => st.id)),
      period = data.schedules[record.period];
    const missing = record.staff.filter(st => !registered.has(st.id));
    if (data.staff.length + missing.length > 40)
      throw Error('保存時の職員と現在の職員を合わせると40人を超えるため、開けません。');
    const excluded = period
      ? new Set(period.excludedStaff || [])
      : new Set(data.staff.filter(st => st.excludedByDefault).map(st => st.id));
    const s = restoreInput ? clone(record.schedule) : clone(period || { requests: {} });
    // 指定は元の作業表にだけ適用する。保存した勤務と固定はそのまま反映する。
    delete s.adjustments;
    delete s.adjustmentDraft;
    const savedExcluded = new Set(record.schedule.excludedStaff || []);
    if (!restoreInput) {
      RosterStorage.clearResult(s);
      s.assignments = clone(record.schedule.assignments);
      if (record.schedule.manualOverrides) s.manualOverrides = clone(record.schedule.manualOverrides);
    }
    for (const st of missing) if (savedExcluded.has(st.id)) excluded.add(st.id);
    data.staff = [...data.staff, ...clone(missing)];
    if (restoreSettings) data.preferences = clone(record.preferences);
    s.history = { ...(s.history || {}), ...clone(period?.history || {}) };
    for (const field of ['workSnapshot', 'previous', 'meta', 'retryLong']) delete s[field];
    s.excludedStaff = [...excluded];
    data.schedules[record.period] = s;
    [state.year, state.month] = record.period.split('-').map(Number);
    state.mode = 'normal';
    // 夜勤分散の方式や対象職員が変わった表は、作成時の条件で表示する。
    const currentStaff = activeStaff(),
      currentIds = new Set(currentStaff.map(st => st.id));
    const savedStaff = record.staff.filter(st => !savedExcluded.has(st.id));
    const savedSignature = record.schedule.workSignature || record.schedule.meta?.signature;
    s.adjustmentOrigin ??= savedSignature || '';
    const currentNightIds = new Set(currentStaff.filter(nightGapEligible).map(st => st.id));
    if (
      (savedSignature && !usesNightGapSpacing(savedSignature)) ||
      savedStaff.length !== currentIds.size ||
      savedStaff.some(st => !currentIds.has(st.id) || nightGapEligible(st) !== currentNightIds.has(st.id))
    ) {
      s.workSnapshot = clone(record);
      delete s.workSnapshot.schedule.adjustments;
      delete s.workSnapshot.schedule.adjustmentDraft;
      s.workSignature = savedSignature || withSavedTable(record, () => inputData().signature);
    } else {
      // 署名のない旧保存表のコピーには、夜勤の窓評価までを含む署名を付ける。
      if (!savedSignature) s.nightGapSpacing = false;
      s.workSignature = workInputSignature();
      ensureWorkSnapshot();
    }
    if (!persistOpenedTable()) {
      data = before;
      Object.assign(state, previous);
      render();
      return false;
    }
  } catch (e) {
    data = before;
    Object.assign(state, previous);
    state.error = e.message || '表を開けませんでした。元の表を残しています。';
    render();
    return false;
  }
  clearTimeout(tableCheckTimer);
  tableCheck = null;
  state.tab = 'schedule';
  state.failure = null;
  state.creationFailure = null;
  state.error = null;
  savedUndo = { before, previous, period: key(), after: savedUndoKey() };
  askPersist();
  render();
  $('roster-result')?.scrollIntoView?.({ block: 'start' });
  await validateCurrent();
  return true;
}

function applyShiftEdit(st, day, shift, fixed, s = schedule()) {
  const row = s.assignments[st.id] || {},
    pins = s.locked?.[st.id] || {},
    old = row[day];
  // 保存表を反映した直後は、表示と固定が違うことがある。固定値だけの変更も保存する。
  const nextPin = fixed === 'keep' ? pins[day] : fixed ? shift : undefined;
  const manual = manualException(st, day, shift, s);
  if (manual && fixed === true)
    return { changed: false, error: 'この表だけの例外です。固定を外してから変更してください。' };
  if (old === shift && pins[day] === nextPin && (!manual || s.manualOverrides?.[st.id]?.[day] === shift))
    return { changed: false };
  const linked = [];
  if (old !== shift) {
    if (shift === 'night') linked.push([day + 1, 'nightOff'], [day + 2, 'off']);
    else if (shift === 'nightOff' || (old === 'night' && row[day + 1] === 'nightOff'))
      linked.push([day + 1, 'off']);
  }
  // 当日も含めて、連動先の固定をすべて確認してから書き込む。
  const changes = linked.filter(([date]) => date <= days());
  const conflicts = changes.filter(([date, value]) => Object.hasOwn(pins, date) && pins[date] !== value);
  if (conflicts.length) {
    const details = conflicts.map(
      ([date, value]) => `${dateLabel(date)}：${LONG[pins[date]]} → ${LONG[value]}`
    );
    return {
      changed: false,
      error:
        '固定勤務と重なるため変更できません。' +
        details.join('、') +
        '。変更する場合は、先に該当日の固定を解除してください。'
    };
  }
  s.assignments[st.id] = row;
  row[day] = shift;
  for (const [date, value] of changes) row[date] = value;
  // 夜勤・明けに連動して書き換わった日にも古い例外を残さない。
  const overrides = s.manualOverrides?.[st.id] || {};
  for (const [date] of changes) delete overrides[date];
  if (manual) overrides[day] = shift;
  else delete overrides[day];
  if (Object.keys(overrides).length) {
    s.manualOverrides ??= {};
    s.manualOverrides[st.id] = overrides;
  } else if (s.manualOverrides) {
    delete s.manualOverrides[st.id];
    if (!Object.keys(s.manualOverrides).length) delete s.manualOverrides;
  }
  if (nextPin) {
    s.locked ??= {};
    s.locked[st.id] = pins;
    pins[day] = nextPin;
  } else delete pins[day];
  return { changed: true };
}
function editShift(st, day, returnToTable = null) {
  const d = modal(`${st.name}・${dateLabel(day)}`),
    s = schedule(),
    current = s.assignments[st.id]?.[day],
    pin = s.locked?.[st.id]?.[day];
  const ok = Object.keys(LONG).filter(k => (st.type === 'part' ? k === 'off' || k === 'part' : k !== 'part'));
  const options = Object.keys(LONG)
    .filter(k => ok.includes(k) || k === current)
    .map(k => [
      k,
      shiftText(st.id, day, k, true) +
        (!ok.includes(k) ? '（現在の勤務・設定に合いません）' : requestOverride(st, day, k) ? ' ※例外' : '')
    ]);
  const warning = el('div');
  warning.setAttribute('role', 'alert');
  const note = el('p', '', 'small');
  let selected = current;
  const isManual = () => manualException(st, day, selected, s);
  function updateChoice() {
    note.hidden = !requestOverride(st, day, selected);
    note.textContent = note.hidden
      ? ''
      : isManual()
        ? '※ 職員設定と異なる勤務です。この表のこの日だけに反映します。'
        : '※ 希望勤務による例外です。';
    if (!pin) {
      fixed.disabled = isManual();
      if (fixed.disabled) fixed.checked = false;
    }
  }
  const buttons = inputButtons(
    '勤務',
    options,
    current,
    kind => {
      selected = kind;
      warning.replaceChildren();
      updateChoice();
    },
    { clearable: false }
  );
  d.classList.add('shift-editor');
  if (exclusionsAt(st.id, day).length)
    d.append(el('p', '除外希望：' + exclusionText(exclusionsAt(st.id, day)), 'small'));
  const conflict = pin && pin !== current;
  if (conflict)
    d.append(
      banner(
        `表は${shiftText(st.id, day, current, true)}、再作成時の固定は${shiftText(st.id, day, pin, true)}です。`
      )
    );
  d.append(buttons, note);
  if (current && !ok.includes(current))
    d.append(banner('現在の勤務は、この職員の勤務条件に合いません。勤務を変更してください。'));
  let fixed, lab;
  if (conflict) {
    fixed = select(
      [
        ['', '固定の扱いを選んでください'],
        ['keep', shiftText(st.id, day, pin, true) + 'の固定を維持する'],
        ['replace', '選んだ勤務で固定し直す'],
        ['clear', '固定を解除する']
      ],
      ''
    );
    lab = field('再作成時の固定', fixed);
    lab.append(el('small', '表と固定が異なるままでは、条件違反が残ります。'));
  } else {
    fixed = input('checkbox', '');
    fixed.checked = !!pin;
    lab = el(
      'label',
      AutoRosterUI.active() ? '次の作成でも固定する（両方の方式に適用）' : '再作成してもこの勤務を残す',
      'check'
    );
    lab.prepend(fixed);
  }
  updateChoice();
  fixed.onchange = () => warning.replaceChildren();
  d.append(
    lab,
    helpDetails(
      '固定・夜勤と次期への引き継ぎ',
      '固定は選んだ日だけに適用します。今期内では、夜勤の翌日は明け、翌々日は公休にします。明けの翌日は公休にします。次期の勤務には自動で反映されません。今期の表を保存し、次期の「希望・前期」で「前期の表から取り込む」を選ぶか、前期の勤務を手入力してください。変更後は編集した表の条件を確認します。'
    ),
    warning,
    button(
      '変更を反映',
      async () => {
        if (!editorReady || state.busy || state.loadError || s !== sharedSchedule() || workChanged()) return;
        // 再試行中の選択と編集中の元表を分ける。検査中の元表も保存成功までは置き換えない。
        const edited = clone(s),
          period = key();
        if (!selected) {
          warning.replaceChildren(banner('勤務を選んでください。'));
          return;
        }
        if (conflict && !fixed.value) {
          warning.replaceChildren(banner('再作成時の固定の扱いを選んでください。'));
          return;
        }
        const lock = conflict ? (fixed.value === 'keep' ? 'keep' : fixed.value === 'replace') : fixed.checked;
        const result = applyShiftEdit(st, day, selected, lock, edited);
        if (result.error) {
          warning.replaceChildren(banner(result.error));
          return;
        }
        if (!result.changed) {
          if (returnToTable) returnToTable();
          else $('dialog').close();
          return;
        }
        delete edited.meta;
        data.schedules[period] = edited;
        let saved = false;
        try {
          edited.workSignature = workInputSignature();
          ensureWorkSnapshot();
          saved = persistOpenedTable(
            '勤務と固定を保存できませんでした。元の表を残しています。空き容量などを確認し、もう一度「変更を反映」を押してください。'
          );
        } finally {
          if (!saved) data.schedules[period] = s;
        }
        if (!saved) {
          warning.replaceChildren(banner(state.storageError));
          notify(state.storageError);
          return;
        }
        askPersist();
        if (!returnToTable) {
          $('dialog').close();
          await validateCurrent();
          return;
        }
        const verification = validateCurrent();
        returnToTable();
        await verification;
      },
      'primary wide'
    )
  );
  if (!AutoRosterUI.active() && !workChanged() && completeCurrentTable())
    d.append(
      button(
        'この勤務を指定して周りも調整',
        () => {
          if (!selected) {
            warning.replaceChildren(banner('勤務を選んでください。'));
            return;
          }
          if (isManual()) {
            warning.replaceChildren(
              banner(
                'この例外は「変更を反映」でこの表だけに入れられます。自動調整には希望入力で指定してください。'
              )
            );
            return;
          }
          if (conflict && (selected !== pin || fixed.value === 'replace' || fixed.value === 'clear')) {
            warning.replaceChildren(
              banner('先に「変更を反映」で勤務と固定を合わせるか、固定を解除してください。')
            );
            return;
          }
          if (storeAdjustment(st.id, day, selected)) openAdjustment();
        },
        'secondary wide'
      )
    );
  if (returnToTable)
    closeGuard = () => {
      returnToTable();
      return false;
    };
}
async function api(payload, timeoutMs = 85000, controller = new AbortController()) {
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
  if (state.busy) state.activeRequest = controller;
  try {
    const r = await fetch('/api/schedule', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal: controller.signal
    });
    let v;
    try {
      v = await r.json();
    } catch (e) {
      throw Error('計算サービスに接続できませんでした。もう一度お試しください。');
    }
    if (!r.ok) throw Error(v.error || '計算を完了できませんでした。');
    return v;
  } catch (e) {
    if (e.name === 'AbortError') throw Error('通信が時間切れになりました。もう一度お試しください。');
    throw e;
  } finally {
    if (state.activeRequest === controller) state.activeRequest = null;
    clearTimeout(timeout);
  }
}
function busy(on) {
  state.busy = on;
  if (on) {
    clearTimeout(tableCheckTimer);
    tableCheck = null;
    state.progressStart = Date.now();
    timer = setInterval(() => {
      if ($('elapsed'))
        $('elapsed').textContent = `${Math.floor((Date.now() - state.progressStart) / 1000)}秒 経過`;
    }, 1000);
  } else {
    clearInterval(timer);
    for (const e of document.querySelectorAll('button,input,select')) e.disabled = false;
  }
  render();
}
// 応答を待たずに操作を戻し、後から届いた結果や続きの計算を採用しない。
function cancelGeneration() {
  if (!state.busy) return;
  const remote = !!state.backgroundJob;
  BackgroundJob.cancel(state.backgroundJob);
  state.backgroundJob = null;
  state.generation = (state.generation || 0) + 1;
  state.activeRequest?.abort();
  state.activeRequest = null;
  state.progressStage = null;
  state.error = hasTable() ? '作成を中止しました。元の表は残っています。' : '作成を中止しました。';
  if (remote) state.error += '通信状況によってはサーバーで計算が続く場合があります。';
  busy(false);
  showCreationSection('notice');
}
// 人数不足は表に出して作る。夜勤は毎日1人が必須なので不足扱いにしない。
function staffingShortfall(e) {
  return ['coverage', 'sunday_limit'].includes(e.code);
}
// 中間ルール（守ると作れないときだけ最小限破る）：連勤上限・連勤＋1・日勤の種類（許可した人のみ）・連休なし・夜勤の端数・連休の回数の差。
function ruleException(e, map) {
  if (
    [
      'consecutive',
      'consecutive_plus_one',
      'no_consecutive_rest',
      'night_remainder',
      'rest_balance',
      'isolated_work',
      'rest_streak'
    ].includes(e.code)
  )
    return true;
  return (
    e.code === 'day_shift_eligibility' && !!data.staff.find(s => s.id === map[e.staff])?.dayShiftFlexible
  );
}
function errorsText(errors, map) {
  const labels = {
    adjustment: '調整指定と異なる勤務',
    overtime_gap_pair: '月3回以下の残業が中1日です',
    overtime_gap_triple: '中1日で3回続く残業は禁止です',
    three_early: 'A・A残が3日連続しています',
    rest_streak: '希望休だけではない4連休以上（3日まで）',
    isolated_work: '1日だけの出勤（公→出勤→公）',
    fairness: '余分な公休の偏り',
    coverage: '必要人数の不足',
    night_coverage: '夜勤人数',
    sunday_limit: '日曜の人数緩和の日数超過',
    request: '希望休への出勤',
    shift_request: '希望勤務と異なる勤務',
    locked: '固定した勤務の変更',
    days_off: '公休不足',
    rest_blocks: '連休の必須回数の不足',
    consecutive: '連勤上限',
    consecutive_plus_one: '連勤＋1の回数',
    night_link: '夜勤と明けのつながり',
    night_rest: '明けの翌日は公休',
    night_eligibility: '夜勤できない日の勤務',
    day_shift_eligibility: '日勤の種類の違反',
    eligibility: '勤務形態',
    overtime_eligibility: '残の可否',
    adjacent_overtime: '連日の残',
    overtime_limit: '残の回数',
    weekly: '週の出勤上限',
    structure: '未入力または不明な勤務'
  };
  return (
    errors
      .slice(0, 8)
      .map(e => {
        const name = data.staff.find(s => s.id === map[e.staff])?.name;
        if (e.code === 'eligibility' && e.actual === 'part')
          return `${name || '職員'} ${dateLabel(e.day)}：フルタイム職員にパート勤務「P」が入っています。人数には含めていません。`;
        if (e.code === 'request' && paidLeaveAt(map[e.staff], e.day))
          return `${name || '職員'} ${dateLabel(e.day)}：有給の希望日への出勤`;
        if (e.code === 'night_coverage' && Number.isInteger(e.actual))
          return `${dateLabel(e.day)} 夜勤：${e.actual}人／必要1人${e.actual === 0 ? '（未配置・1人不足）' : '（人数超過）'}`;
        if (e.code === 'coverage' && Number.isInteger(e.required) && Number.isInteger(e.actual)) {
          const time = { 420: '朝7:00', 600: '昼10:00', 1065: '夕17:45' }[e.time] || '';
          return `${e.day ? dateLabel(e.day) : ''} ${time}：${e.actual}人／必要${e.required}人（${e.required - e.actual}人不足）`;
        }
        if (e.code === 'day_shift_eligibility')
          return [
            name,
            e.day ? dateLabel(e.day) : '',
            `${DAYTYPE[e.allowed] || '日勤の種類'}の設定ですが、「${LONG[e.actual] || e.actual}」が入っています`
          ]
            .filter(Boolean)
            .join('：');
        if (e.code === 'excluded_shift')
          return `${name || '職員'} ${dateLabel(e.day)}：除外希望の「${LONG[e.actual]}」が入っています`;
        if (e.code === 'shift_request')
          return [
            name,
            e.day ? dateLabel(e.day) : '',
            `希望は「${LONG[e.requested] || e.requested}」ですが、表は「${LONG[e.actual] || e.actual}」です`
          ]
            .filter(Boolean)
            .join('：');
        if (e.code === 'overtime_limit' && Number.isInteger(e.limit))
          return `${name || '職員'}：残が${e.actual}回（今期の上限${e.limit}回）`;
        if (e.code === 'overtime_exact') return `${name || '職員'}：残業${e.actual}回／確定${e.required}回`;
        if (e.code === 'fixed_days_off')
          return `${name || '職員'}：公休${e.actual}日／指定${e.required}日固定`;
        if (e.code === 'rest_blocks')
          return `${name || '職員'}：連休${e.actual}回／必要${e.required}回（${e.required - e.actual}回不足）`;
        if (e.code === 'sunday_limit' && Number.isInteger(e.actual))
          return `日曜の人数緩和が${e.actual}日あります（設定は${e.required}日まで）。`;
        return [name, e.day ? dateLabel(e.day) : '', labels[e.code] || e.detail || String(e)]
          .filter(Boolean)
          .join('：');
      })
      .join('／') + (errors.length > 8 ? ` ほか${errors.length - 8}件` : '')
  );
}
// 作成操作のときだけ表示位置を移す。編集や自動確認では移動しない。
function showCreationSection(id) {
  const target = $(id);
  if (!target) return;
  target.tabIndex = -1;
  target.focus({ preventScroll: true });
  target.scrollIntoView({ block: 'start', behavior: 'instant' });
}
async function generate(mode = 'new', allowShortfall = true, resumed = null) {
  if (AutoRosterUI.active()) return AutoRosterUI.generate();
  if (state.loadError || state.busy || !editorReady) return;
  if ((mode === 'improve' || mode === 60) && !workChanged() && hasTable() && !completeCurrentTable()) {
    state.error = INCOMPLETE_TABLE;
    render();
    return;
  }
  if (!resumed && BackgroundJob.load()) {
    state.error = '前の作成結果を再取得するか、受け取りを取り消してください。';
    render();
    return;
  }
  ensureWorkSnapshot();
  persistWork();
  if (storageBlocked) return;
  if (!activeStaff().length) {
    state.error = '今期に入れる職員を1人以上オンにしてください。';
    render();
    return;
  }
  const s = schedule(),
    payload = clone(inputData()),
    improve = mode === 'improve' || mode === 60,
    initial =
      improve && !workChanged() && (ready() || metadata()?.status === 'DRAFT')
        ? toRemote(s.assignments, payload.map)
        : undefined,
    generation = (state.generation = (state.generation || 0) + 1);
  const previous = hasTable(),
    sourceTable = JSON.stringify(s.assignments);
  // 受け取りまでは元の署名で変更を検知。旧版で開始した計算は当時の指定を維持する。
  const resetAdjustments = resumed
    ? resumed.resetAdjustments === true
    : mode === 'new' && !!(s.adjustments || s.adjustmentDraft);
  if (resetAdjustments) delete payload.p.adjustments;
  if (!resumed && mode === 'new') {
    const conflicts = nightConflicts(payload);
    if (conflicts.length) {
      state.error = null;
      state.creationFailure = null;
      state.failure = {
        title: '夜勤の指定が重なっています',
        signature: payload.signature,
        inputOnly: true,
        issues: { conflicts, shortages: [] }
      };
      render();
      showCreationSection('creation-panel');
      return;
    }
  }
  // 新しい期間の最初の作成だけ。配布済みか判別できない作業表・控えには広い交換を使わない。
  // 勤務条件ではなくこの依頼だけの許可。署名、旧控え、次の入力には残さない。
  if (
    mode === 'new' &&
    !resumed &&
    !previous &&
    !s.previous &&
    !resetAdjustments &&
    !payload.p.adjustments &&
    !data.savedTables.some(t => t.period === key())
  )
    payload.p.firstUnsharedRoster = true;
  if (initial) {
    const allocation = metadata()?.allocation;
    if (Number.isInteger(allocation?.periodPreferenceReference))
      payload.p.periodPreferenceReference = allocation.periodPreferenceReference;
    if (payload.p.periodPreferenceTrade && Number.isInteger(allocation?.periodSevereReference))
      payload.p.periodSevereReference = allocation.periodSevereReference;
  }
  // 「作り直す前より」の比較は、さらに改善するを押す前の表を基準にする（自動の続き計算の途中の表とは比べない）。
  const startOvertime =
    resumed?.startOvertime ??
    (initial
      ? Object.values(initial).reduce(
          (t, row) => t + Object.values(row || {}).filter(k => k === 'overtime').length,
          0
        )
      : null);
  const current = () =>
    editorReady &&
    state.generation === generation &&
    schedule() === s &&
    inputData().signature === payload.signature &&
    JSON.stringify(s.assignments) === sourceTable;
  clearTimeout(tableCheckTimer);
  tableCheck = null;
  state.error = null;
  state.failure = null;
  state.creationFailure = null;
  state.calculationLimit = initial
    ? '追加改善の計算は最大約8分です。'
    : '作成と自動の追加改善を合わせて最大約16分です。';
  state.progressStage = 'サーバーに作成を依頼しています。開始の確認まで、この画面でお待ちください。';
  notify('');
  busy(true);
  showCreationSection('creation-panel');
  try {
    let run;
    if (['localhost', '127.0.0.1', '::1'].includes(window.location?.hostname)) {
      state.progressStage = 'このPCで計算中です。完了まで画面を開いたままにしてください。';
      render();
      run = await CreationWorkflow.create({
        input: payload.p,
        initialAssignments: initial,
        request: async opts => {
          const result = await api({
            ...opts,
            allowStaffingShortfall: allowShortfall,
            allowNightShortfall: false,
            allowRuleExceptions: allowShortfall
          });
          // PCでは不完全な候補を次の計算の起点にも使わない。
          if (tableStatus(result) && !completeAssignments(result.assignments, payload))
            throw Error(incompleteResult);
          return result;
        },
        nextSeed: () => (state.draftSeed = ((state.draftSeed || 0) % 1000) + 1),
        isCurrent: current,
        onImprove: () => {
          state.progressStage = '作成した表をもとに追加改善しています。';
          render();
        },
        onExtend: r => {
          state.progressStage = progressText(r, r);
          render();
        }
      });
    } else {
      const job =
        resumed ||
        (await BackgroundJob.start(
          { mode: 'normal', input: payload.p, initialAssignments: initial },
          {
            mode: 'normal',
            period: key(),
            signature: payload.signature,
            tableSignature: JSON.stringify(s.assignments),
            startOvertime,
            resetAdjustments
          },
          current
        ));
      if (!current()) {
        BackgroundJob.cancel(job);
        return;
      }
      state.backgroundJob = job;
      state.progressStage = '作成IDを保存しました。計算の開始を確認しています。';
      render();
      run = await BackgroundJob.wait(job, {
        isCurrent: current,
        onWait: (offline, stage) => {
          const label = {
            conditions: '人数と夜勤',
            overtime: '必要人数の超過と残業の合計',
            overtime_fairness: '残業回数の公平さ',
            placement: '配置のバランス'
          }[stage];
          state.progressStage = offline
            ? '通信を再確認しています。'
            : stage === 'starting'
              ? '計算の開始を確認しています。'
              : (stage === 'improvement'
                  ? '作成した表をもとに追加改善しています。'
                  : label
                    ? 'いまは' + label + 'を調整中です。'
                    : '作成中です。') + '画面を離れても作成を続けます。';
          render();
        }
      });
    }
    if (!current()) return;
    if (!completeRun(run, payload)) {
      // 未受領のままにして、同じ作成IDでの再取得・取消を可能にする。
      state.backgroundJob = null;
      state.error = incompleteResult;
      return;
    }
    const r = run.best || run.last;
    // 追加改善の比較元は初回要求で元の勤務を採点した順位だけ。保存済みの集計は代用しない。
    if (run.best && (initial || resumed?.startOvertime != null)) {
      const policy = remainderPriorityActive() ? REMAINDER_POLICY : OPTIMIZATION_POLICY;
      const baseline = run.initialRank,
        candidate = CreationWorkflow.improvementRank(r);
      if (
        !initial ||
        r.optimizationPolicy !== policy ||
        !candidate ||
        !Array.isArray(baseline) ||
        baseline.length !== candidate.length ||
        !baseline.every(Number.isSafeInteger)
      ) {
        // 公開版では不完全な応答と同様、同じ作成IDで再取得できるようにする。
        state.backgroundJob = null;
        state.error = '追加改善の評価を元の表と比較できなかったため、元の表を保持しました。';
        return;
      }
      const priorMeta = metadata(),
        priorRanked =
          normalProofApplies(priorMeta) && CreationWorkflow.improvementRank(priorMeta) ? priorMeta : null;
      const difference = CreationWorkflow.compareRanks(candidate, baseline);
      const same = CreationWorkflow.sameAssignments(r.assignments, initial);
      if (
        difference > 0 ||
        (difference === 0 && (!same || (priorRanked && CreationWorkflow.compare(r, priorRanked) >= 0)))
      ) {
        state.receivedJob = state.backgroundJob;
        state.error = run.error ? '追加計算を完了できなかったため、元の表を保持しました。' : null;
        if (!run.error)
          toast(
            `今回の追加計算：${run.seconds.toFixed(1)}秒。評価が上がらなかったため、元の表を保持しました。`
          );
        return;
      }
    }
    if (run.best) {
      const rows = fromRemote(r.assignments, payload.map);
      const { assignments, carryForward, ...meta } = r;
      const prior = resetAdjustments ? clone(s) : null;
      if (resetAdjustments) {
        delete s.adjustments;
        delete s.adjustmentDraft;
        payload.signature = inputData().signature;
      }
      const nextMeta = {
        ...meta,
        seconds: run.seconds,
        timing: {
          ...r.timing,
          mode: 'complete',
          maxSeconds: CreationWorkflow.MAX_SECONDS * (run.automaticImprovement ? 2 : 1)
        },
        workflow: { rounds: run.rounds, automaticExtended: run.rounds.length > 1, done: run.done },
        signature: payload.signature,
        tableSignature: JSON.stringify(rows)
      };
      RosterStorage.clearResult(s);
      s.assignments = rows;
      s.workSignature = payload.signature;
      s.adjustmentOrigin = payload.signature;
      s.meta = nextMeta;
      {
        const allocation = { ...(s.meta.allocation || {}) };
        delete allocation.before;
        delete allocation.overtimeReducedBy;
        if (startOvertime !== null && Number.isInteger(allocation.overtimeTotal)) {
          allocation.before = { overtimeTotal: startOvertime };
          allocation.overtimeReducedBy = startOvertime - allocation.overtimeTotal;
        }
        s.meta.allocation = allocation;
      }
      if (prior) {
        ensureWorkSnapshot();
        if (!persistOpenedTable()) {
          for (const k of Object.keys(s)) delete s[k];
          Object.assign(s, prior);
          state.backgroundJob = null;
          return;
        }
      }
      state.receivedJob = state.backgroundJob;
      if (run.error) state.error = '追加計算を完了できなかったため、確認済みの表を表示しています。';
    } else if (previous && (run.error || r?.status === 'UNKNOWN')) {
      state.error = '計算を完了できなかったため、元の表を保持しました。';
    } else if (run.error) state.error = typeof run.error === 'string' ? run.error : run.error.message;
    else if (r?.status === 'INFEASIBLE') {
      const reports = [
        fixedGapIssues(r.fixedGapConflicts, payload.map, payload.p.adjustments),
        diagnosisIssues(r.diagnosis, payload.map)
      ].filter(Boolean);
      const issues = certainIssues(payload);
      if (r.conflictGroups?.length || (!reports.length && !issues.conflicts.length))
        reports.push(solverIssues(r.conflictGroups || [], payload.map));
      const [first = { items: [] }, ...additional] = reports;
      const items = [...first.items];
      for (const report of additional) items.push(...report.items.map(text => report.lead + ' ' + text));
      const limited = Array.isArray(r.fixedGapConflicts) && temporaryOvertime(payload.p);
      const title = issues.conflicts[0]?.limit
        ? '固定の公休日数を超えています'
        : issues.conflicts.length
          ? '入力が重なっています'
          : limited
            ? '今回の残業の仮配分では表を作れません'
            : 'この条件では表を作れません';
      let scope = '';
      if (!issues.conflicts.length) {
        if (limited) scope = '別の配分でも作れないと決まったわけではありません。';
        else if (issues.shortages.length && allowShortfall)
          scope = '人数不足は下書きに残せるため、表を作れない原因はほかにもあります。';
      }
      state.failure = {
        title,
        scope,
        issues,
        missingHistory: payload.p.staff.some(st => !payload.p.history[st.id]),
        notes: [first.lead, gapMinimumNote(r.overtimeGapMinimumStaff, payload.map)].filter(Boolean),
        items,
        signature: payload.signature
      };
    } else if (r?.status === 'UNKNOWN') {
      s.retryLong = payload.signature;
      state.error = '時間内に表の成立を確認できませんでした。不可能と判定したわけではありません。';
    } else
      state.error =
        (r?.errors || []).map(e => (typeof e === 'string' ? e : '入力を確認してください')).join('／') ||
        '今回の条件で表を作成できませんでした。';
  } catch (e) {
    if (current()) {
      if (e.keepJob) state.backgroundJob = null; // 受け取り情報は消さず、同じIDで再開する。
      state.error = e.message;
    }
  } finally {
    if (state.generation === generation) {
      state.progressStage = null;
      if (editorReady && state.backgroundJob && state.backgroundJob !== state.receivedJob)
        BackgroundJob.clear(state.backgroundJob);
      state.backgroundJob = null;
      busy(false);
      showCreationSection(
        state.error ? 'notice' : !state.failure && hasTable() ? 'roster-result' : 'creation-panel'
      );
    }
  }
}

// 条件と表の両方を照合し、変更中に戻った古い確認結果は採用しない。
function tableCheckIdentity() {
  return key() + inputData().signature + JSON.stringify(schedule().assignments);
}

function tableCheckPanel(canRetry = true) {
  const meta = metadata();
  if (meta?.status === 'INVALID') {
    const box = resultReport(
      canRetry ? '編集した表に、条件と合わない勤務があります。' : '作成時の条件と合わない勤務があります。',
      'error',
      '要修正'
    );
    box.setAttribute('role', 'alert');
    if (meta.unverified) {
      box.append(el('p', completeCurrentTable() ? UNCHECKED_TABLE : INCOMPLETE_TABLE, 'danger'));
      if (canRetry && completeCurrentTable()) box.append(button('もう一度確認する', validateCurrent, 'wide'));
    }
    const errors = meta.validationErrors || [],
      map = inputData().map,
      list = el('ul');
    for (const e of errors.slice(0, 5)) list.append(el('li', errorsText([e], map)));
    box.append(list);
    if (errors.length > 5) {
      const more = el('details'),
        rest = el('ul');
      for (const e of errors.slice(5)) rest.append(el('li', errorsText([e], map)));
      more.append(el('summary', `残り${errors.length - 5}件を表示`), rest);
      box.append(more);
    }
    box.append(el('p', 'この表はそのまま使用できません。希望や職員の条件を見直して、作り直してください。'));
    return box;
  }
  if (meta) return null;
  const current = canRetry && tableCheck && tableCheck.identity === tableCheckIdentity();
  if (current && tableCheck.status === 'failed') {
    const box = resultReport('編集した表の確認ができませんでした。', 'warning', '要確認');
    box.append(el('p', tableCheck.message, 'small'), button('もう一度確認する', validateCurrent, 'wide'));
    return box;
  }
  if (current && tableCheck.status === 'pending') {
    const box = resultReport('表の確認', 'info', '確認中');
    box.append(el('p', '編集した表を確認しています…', 'small'));
    return box;
  }
  // 再読み込みで通信状態が消えても、検査結果のない表は未確認として扱う。
  const box = resultReport(UNCHECKED_TABLE, 'warning', '要確認');
  if (!completeCurrentTable()) box.append(el('p', INCOMPLETE_TABLE, 'danger'));
  box.append(
    el('p', '希望や勤務条件に合わない箇所が残っている可能性があります。使用前に確認してください。', 'small')
  );
  if (canRetry) box.append(button('もう一度確認する', validateCurrent, 'wide'));
  return box;
}
async function validateCurrent() {
  if (state.loadError || state.busy || !hasTable() || workChanged()) return;
  clearTimeout(tableCheckTimer);
  const payload = clone(inputData()),
    s = schedule(),
    assignments = clone(s.assignments),
    identity = tableCheckIdentity(),
    existing = metadata(),
    check = { identity, status: 'pending' };
  tableCheck = check;
  render();
  const current = () =>
    editorReady &&
    tableCheck === check &&
    !state.busy &&
    schedule() === s &&
    tableCheckIdentity() === identity;
  try {
    if (s.nightGapSpacing === false) {
      delete payload.p.nightGapSpacing;
      payload.signature = workInputSignature(payload);
    }
    const request = { action: 'validate', input: payload.p, assignments: toRemote(assignments, payload.map) };
    const manual = manualEntries();
    if (manual.length) {
      const ids = new Map(Object.entries(payload.map).map(([remote, id]) => [id, remote]));
      request.manualOverrides = {};
      for (const { st, day, shift } of manual) (request.manualOverrides[ids.get(st.id)] ??= {})[day] = shift;
    }
    const r = await api(request, 15000);
    if (!current()) return;
    if (r.status === 'VALID') {
      const comparedStaff = payload.p.staff.filter(
          st => !payload.p.fairnessExcludedStaff.includes(st.id) && !st.fixedDaysOff
        ),
        extras = comparedStaff.map(
          st =>
            Object.values(assignments[payload.map[st.id]] || {}).filter(shift => shift === 'off').length -
            st.monthlyDaysOff
        );
      s.meta =
        existing && ['OPTIMAL', 'FEASIBLE', 'VALID'].includes(existing.status)
          ? existing
          : {
              status: 'VALID',
              boundaryComplete: r.boundaryComplete,
              fairness: {
                spread: extras.length ? Math.max(...extras) - Math.min(...extras) : 0,
                comparedStaff: comparedStaff.map(st => st.id),
                excludedStaff: payload.p.staff.filter(st => !comparedStaff.includes(st)).map(st => st.id)
              },
              signature: payload.signature
            };
    } else {
      const errors = r.validationErrors || [];
      if (r.status !== 'INVALID' || !errors.length)
        throw Error('入力や通信の状態を確認して、もう一度お試しください。');
      const exceptions = errors.filter(e => ruleException(e, payload.map)),
        rest = errors.filter(e => !ruleException(e, payload.map)),
        allowed = rest.every(staffingShortfall);
      s.meta = {
        status: !allowed ? 'INVALID' : rest.length ? 'DRAFT' : 'VALID',
        boundaryComplete: r.boundaryComplete,
        validationErrors: errors,
        ...(allowed && rest.length ? { unmetConditions: errors } : {}),
        ...(allowed && exceptions.length ? { ruleExceptions: exceptions } : {}),
        signature: payload.signature
      };
    }
    if (r.historyVerification) {
      s.meta.historyVerification = clone(r.historyVerification);
      s.meta.boundaryComplete = r.boundaryComplete;
    }
    if (r.consecutiveRest) s.meta.consecutiveRest = r.consecutiveRest;
    if (r.isolatedWork) {
      const prior = s.meta.isolatedWork;
      s.meta.isolatedWork = {
        ...r.isolatedWork,
        ...(existing === s.meta && prior?.proven && prior.count === r.isolatedWork.count ? { ...prior } : {})
      };
      if (r.isolatedWork.count) s.meta.isolatedWorkExceptions = r.isolatedWork.count;
      else delete s.meta.isolatedWorkExceptions;
    }
    if (r.restStreak) {
      const prior = s.meta.restStreak;
      s.meta.restStreak = {
        ...r.restStreak,
        ...(existing === s.meta && prior?.proven && prior.count === r.restStreak.count ? { ...prior } : {})
      };
      if (r.restStreak.count) s.meta.restStreakExceptions = r.restStreak.count;
      else delete s.meta.restStreakExceptions;
    }
    if (payload.p.nightGapSpacing && r.nightDistribution?.policy === NIGHT_DISTRIBUTION_POLICY)
      s.meta.nightDistribution = r.nightDistribution;
    if (r.nightRestPreferences) {
      const prior = s.meta.nightRestPreferences;
      s.meta.nightRestPreferences = {
        ...r.nightRestPreferences,
        ...(existing === s.meta && prior?.rule === r.nightRestPreferences.rule && prior?.minimumUnmetProven
          ? { minimumUnmetProven: true }
          : {})
      };
    }
    s.meta.tableSignature = JSON.stringify(assignments);
    tableCheck = { identity, status: 'done' };
    save(true);
  } catch (e) {
    if (current())
      tableCheck = { identity, status: 'failed', message: e.message || '通信の状態を確認してください。' };
  } finally {
    if (tableCheck === check) tableCheck = null;
    render();
    if (schedule() === s && identity === tableCheckIdentity()) check.redraw?.();
  }
}
function editHistory(id) {
  if (!id) {
    $('dialog').close();
    setTab('requests');
    return;
  }
  const st = data.staff.find(s => s.id === id);
  if (!st) return;
  const period = key(),
    initial = [...(historyValues(id) || Array(5).fill(''))],
    draft = [...initial],
    d = modal(st.name + 'さんの前期入力');
  d.className = 'staff-edit-dialog request-edit-dialog history-edit-dialog';
  $('dialog').classList.add('staff-dialog-shell');
  if (!Object.hasOwn(SHIFT, state.historyType)) state.historyType = 'off';
  const counts = el('p', '', 'request-counts'),
    mode = inputButtons('前期の勤務', Object.entries(LONG), state.historyType, kind => {
      if (!valid()) return;
      state.historyType = kind;
      error.textContent = '';
      draw();
    }),
    calendarBox = el('div'),
    error = el('p', '', 'danger');
  error.setAttribute('role', 'alert');
  const changed = () => JSON.stringify(draft) !== JSON.stringify(initial),
    valid = () => {
      if (key() === period && data.staff.some(s => s.id === id)) return true;
      $('dialog').close();
      return false;
    };
  closeGuard = () =>
    !changed() || confirm('保存していない入力があります。閉じると入力が消えます。閉じますか？');
  const warning = el('p', '', 'danger'),
    range = el('p', '', 'request-counts');
  let size = 5;
  function draw(focusDay) {
    if (!valid()) return;
    const conflicts = historyNightConflicts(draft);
    // 7日分のうち通常は隠れている2日が関係する場合は、その日も修正できるようにする。
    if (conflicts.some(c => c.day <= -4)) {
      if (size === 5 && focusDay !== undefined) focusDay += 2;
      size = 7;
    }
    const offset = draft.length - size;
    warning.textContent = conflicts.length
      ? '要確認：' +
        conflicts.map(historyNightText).join('、') +
        '。実際の勤務と合っていれば、そのまま「入力完了」で保存できます。'
      : '';
    warning.hidden = !conflicts.length;
    counts.textContent = `前期の勤務：${draft.slice(offset).filter(v => Object.hasOwn(SHIFT, v)).length} / ${size}日`;
    range.textContent = dateLabel(1 - size) + '〜' + dateLabel(0);
    const grid = el('div', undefined, 'calendar request-calendar history-calendar');
    if (size === 7) grid.style.gridTemplateColumns = 'repeat(7,minmax(0,1fr))';
    for (let i = 0; i < size; i++)
      grid.append(el('span', '日月火水木金土'[dateAt(i + 1 - size).getUTCDay()], 'weekday'));
    for (let i = 0; i < size; i++) {
      const dt = dateAt(i + 1 - size),
        value = draft[offset + i],
        cell = button(
          String(dt.getUTCDate()),
          () => {
            if (!valid()) return;
            const index = offset + i;
            draft[index] =
              state.historyType === 'clear' || value === state.historyType ? '' : state.historyType;
            if (draft[index] === 'night') {
              if (draft[index + 1] === '') draft[index + 1] = 'nightOff';
              if (draft[index + 2] === '') draft[index + 2] = 'off';
            }
            error.textContent = '';
            draw(i);
          },
          value ? 'history-entered' : ''
        );
      cell.setAttribute('data-history-day', String(i));
      cell.setAttribute('aria-label', dateLabel(i + 1 - size) + '：' + (LONG[value] || '未入力'));
      cell.setAttribute('aria-pressed', value === state.historyType ? 'true' : 'false');
      if (i === 0) cell.prepend(el('small', `${dt.getUTCMonth() + 1}月`));
      cell.append(el('span', SHIFT[value] || '・', 'request-mark'));
      grid.append(cell);
    }
    calendarBox.replaceChildren(grid);
    if (focusDay !== undefined)
      calendarBox.querySelector?.(`[data-history-day="${focusDay}"]`)?.focus({ preventScroll: true });
  }
  const complete = button(
    '入力完了',
    () => {
      if (!valid()) return;
      if (draft.some(v => !Object.hasOwn(SHIFT, v))) {
        error.textContent = '5日分をすべて選んでください。';
        return;
      }
      if (changed()) {
        const before = clone(data);
        prepareWorkSnapshots();
        schedule().history ??= {};
        schedule().history[id] = [...draft];
        if (!save()) {
          data = before;
          error.textContent = state.storageError || '保存できませんでした。';
          render();
          return;
        }
      }
      closeGuard = null;
      $('dialog').close();
      render();
      toast(st.name + 'さんの前期勤務を保存しました');
    },
    'primary wide'
  );
  d.append(counts, range);
  if (!staffIncluded(id)) d.append(el('p', '今期対象外', 'muted'));
  d.append(mode, calendarBox, warning, error, complete);
  draw();
}

function historyImportDialog() {
  const d = modal('前期の表を選ぶ'),
    date = new Date(Date.UTC(state.year, state.month - 2, 1)),
    previous = key(date.getUTCFullYear(), date.getUTCMonth() + 1),
    records = data.savedTables.filter(r => r.period === previous);
  d.append(
    el(
      'p',
      '手入力済みの職員は変更しません。未入力の職員だけ、前期の勤務を取り込みます。入力画面には直前5日分を表示します。それ以前の夜勤・明け・公休の並びに確認が必要な場合は7日分を表示します。',
      'muted'
    )
  );
  if (!records.length) {
    d.append(
      el('p', '直前の期間の保存表がありません。'),
      button('入力一覧に戻る', () => editHistory(), 'wide')
    );
    return;
  }
  const choice = select(
      records.map(r => [r.id, r.name]),
      records[records.length - 1].id
    ),
    error = el('p', '', 'danger');
  d.append(
    field('保存した表', choice),
    error,
    button(
      '未入力の人だけ取り込む',
      () => {
        const record = records.find(r => r.id === choice.value),
          s = schedule(),
          result = RosterStorage.takeHistory(record, key(), activeStaff(), s.history, SHIFT);
        if (!result.added) {
          error.textContent = '取り込める未入力の職員はいません。';
          return;
        }
        if (
          !withSavedTable(record, completeCurrentTable) &&
          !confirm(INCOMPLETE_TABLE + ' 末尾7日分がそろう職員だけ前期実績を取り込みますか？')
        )
          return;
        const old = s.history;
        s.history = result.history;
        if (!save(true)) {
          if (old === undefined) delete s.history;
          else s.history = old;
          error.textContent = state.storageError;
          return;
        }
        $('dialog').close();
        render();
        toast(result.added + '人の前期勤務を取り込みました');
      },
      'primary wide'
    )
  );
}
function settings() {
  const d = modal('設定・データ');
  const spread = select(
    [
      ['1', '最大1日まで'],
      ['0', '全員同じにする']
    ],
    String(data.preferences.maxExtraOffSpread)
  );
  const saved = el('p', '', 'muted');
  saved.setAttribute('role', 'status');
  spread.onchange = () => {
    data.preferences.maxExtraOffSpread = Number(spread.value);
    saved.textContent = save() ? 'この端末に保存しました' : state.storageError;
    render();
  };
  d.append(
    button('必要人数を確認・変更', editStaffing, 'wide'),
    field('余った休みの配り方', spread),
    saved,
    helpDetails(
      '追加公休の配分ルールと計算例',
      '余った休みは、比較対象の職員間で差が1日以内になるよう配分します。「全員同じ」では差を0日にします。公休日数を固定した人は、追加公休の比較には含めません。長期休暇などで今期だけ比較から外す人は、「希望・前期」の希望入力で設定できます。',
      '例：最低9日の人が11日、最低8日の人が10日なら、どちらも追加2日で同じです。'
    ),
    el(
      'p',
      daysSinceExport() === null
        ? 'まだ書き出していません。'
        : `最後の書き出し：${new Date(data.lastExport).toLocaleDateString('ja-JP')}`,
      'muted'
    ),
    el(
      'p',
      'バックアップには職員名・入力・保存一覧と、名前を付けていない作業表も全期間分含まれます。作業表付きのファイルは3.137以降で読み込めます。保管先にご注意ください。',
      'muted'
    ),
    ...(canShareBackup() ? [button('LINEやドライブに保管する', shareBackup, 'wide')] : []),
    button('データを書き出す', exportData, 'wide'),
    button('データを読み込む', () => $('import').click(), 'wide')
  );
  const help = el('details');
  help.append(
    el('summary', '計算結果の意味'),
    el(
      'p',
      '「条件が両立しない」＝登録した条件と前期の仮定では数学的に不可能。「時間内に見つからない」＝不可能かどうかは未確定。',
      'small'
    ),
    el(
      'p',
      '条件を満たす表でも、じっくり計算すると公平さや勤務バランスが改善する場合があります。最適と確認できた表は、時間を増やしても評価は良くなりません。',
      'small'
    ),
    el(
      'p',
      '職員名を除いた勤務条件と作成結果を、作成中と結果の受け取りのためサーバーに暗号化して一時記録します。受け取り期限とサーバーでの保管期間はプランによって異なります。Vercelの管理権限を持つ人は内容を確認できます。保存した表と職員名はこのブラウザに保存されます。別の端末へは書き出しファイルで移せます。',
      'small'
    ),
    el(
      'p',
      '人数は朝7:00・昼10:00・夕17:45を検査します。休憩・資格別配置など、未登録の現場ルールは別途確認してください。',
      'small'
    )
  );
  d.append(help, el('p', document.querySelector('footer').textContent, 'muted'));
}
function downloadBackup() {
  if (!confirmBackupOutput(false)) return false;
  const file = backupFile(),
    url = URL.createObjectURL(file);
  const a = el('a');
  a.href = url;
  a.download = file.name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  return true;
}
function backupError(message) {
  notify(message);
  if ($('dialog').open) $('dialog-body').append(el('p', message, 'danger'));
}
function exportData() {
  try {
    if (downloadBackup()) markExported();
  } catch (e) {
    backupError(e.message);
  }
}
function workPeriods(source) {
  return Object.keys(source.schedules)
    .filter(k =>
      Object.values(source.schedules[k].assignments || {}).some(row => Object.keys(row || {}).length)
    )
    .sort();
}
function switchBackup(prepared) {
  if (state.busy || !storageCurrent()) return false;
  const before = { data, year: state.year, month: state.month, loadError: state.loadError };
  data = prepared.data;
  state.loadError = false;
  if (prepared.activePeriod) [state.year, state.month] = RosterStorage.periodParts(prepared.activePeriod);
  if (!persistOpenedTable('バックアップを保存できませんでした。元のデータと作業表を残しています。')) {
    data = before.data;
    state.year = before.year;
    state.month = before.month;
    state.loadError = before.loadError;
    return false;
  }
  state.error = null;
  state.failure = null;
  state.receivedJob = null;
  clearTimeout(tableCheckTimer);
  tableCheck = null;
  $('dialog').close();
  render();
  toast('バックアップを読み込みました');
  return true;
}
function confirmBackup(prepared) {
  const current = workPeriods(data),
    incoming = workPeriods(prepared.data);
  const message = '職員・入力・設定・保存一覧・作業表をバックアップの内容に切り替えます。';
  if (!current.length) {
    if (
      (data.staff.length || data.savedTables.length || state.loadError) &&
      !confirm(message + '今のデータは先に書き出して保管してください。')
    )
      return;
    if (!switchBackup(prepared)) backupError(state.storageError || '読み込みを中止しました。');
    return;
  }
  const d = modal('バックアップの読み込み'),
    note = el('p', '', 'danger');
  note.setAttribute('role', 'alert');
  d.append(
    el('p', message),
    el('p', '置き換わる現在の作業表 ' + current.length + '期間：' + current.join('、'), 'danger'),
    el(
      'p',
      incoming.length
        ? '読み込む作業表 ' + incoming.length + '期間：' + incoming.join('、')
        : 'このファイルには作業表がありません。現在の作業表はすべて消えます。',
      'danger'
    ),
    el(
      'p',
      '残したい表がある場合は、今のデータを全期間まとめて書き出し、ファイルが保存されたことを確認してから切り替えてください。職員名と勤務情報を含みます。',
      'muted'
    ),
    button(
      '今のデータを作業表ごと書き出す',
      () => {
        try {
          note.textContent = downloadBackup()
            ? '書き出しを開始しました。保存先でファイルを確認してください。'
            : '';
        } catch (e) {
          note.textContent = e.message;
        }
      },
      'wide'
    ),
    note,
    button('キャンセル', () => $('dialog').close(), 'secondary wide'),
    button(
      'バックアップに切り替える',
      () => {
        if (!confirm('現在の作業表 ' + current.length + '期間を端末から置き換えます。続けますか？')) return;
        if (!switchBackup(prepared)) note.textContent = state.storageError || '読み込みを中止しました。';
      },
      'wide'
    )
  );
}
let readingBackup = false;
$('import').onchange = async e => {
  const file = e.target.files[0];
  if (!file || readingBackup) return;
  readingBackup = true;
  try {
    if (file.size > BACKUP_LIMIT) throw Error('ファイルが大きすぎます。');
    const raw = JSON.parse(await file.text());
    if (state.busy || BackgroundJob.load())
      throw Error('作成結果の受け取りを完了するか、取り消してから読み込んでください。');
    if (!storageCurrent()) return;
    confirmBackup(RosterStorage.prepareFile(raw, checkInputBackup, SHIFT));
  } catch (e) {
    backupError(
      e?.name === 'SyntaxError'
        ? 'ファイルを読み取れませんでした。公休表のバックアップ（.json）を選んでください。'
        : e.message
    );
  } finally {
    readingBackup = false;
    e.target.value = '';
  }
};
function changePeriod(delta) {
  const d = new Date(Date.UTC(state.year, state.month - 1 + delta, 1));
  state.year = d.getUTCFullYear();
  state.month = d.getUTCMonth() + 1;
  state.day = 1;
  state.error = null;
  notify('');
  render();
}
$('previous').onclick = () => {
  if (!state.busy) changePeriod(-1);
};
$('next').onclick = () => {
  if (!state.busy) changePeriod(1);
};
$('month').onchange = e => {
  if (state.busy) return;
  const parts = e.target.value.split('-').map(Number);
  if (parts.length !== 2 || parts[0] < 2000 || parts[0] > 2100 || parts[1] < 1 || parts[1] > 12) {
    render();
    return;
  }
  [state.year, state.month] = parts;
  state.day = 1;
  state.error = null;
  notify('');
  render();
};
$('settings').onclick = () => {
  if (!state.busy) settings();
};
$('dialog').addEventListener('cancel', e => {
  if (closeGuard && !closeGuard()) e.preventDefault();
});

// 同じ端末に残した作成IDから結果を受け取る。
function jobMatches(job) {
  return (
    job.mode === 'normal' &&
    job.period === key() &&
    inputData().signature === job.signature &&
    JSON.stringify(schedule().assignments) === job.tableSignature
  );
}
function restoreBackgroundJob() {
  const job = BackgroundJob.load();
  if (!job || state.loadError || state.busy) return;
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(job.period) || job.mode !== 'normal') return;
  [state.year, state.month] = job.period.split('-').map(Number);
  state.mode = 'normal';
  state.tab = 'schedule';
  if (!jobMatches(job)) {
    state.error = '作成開始後に条件または表が変わったため、結果を自動で上書きしません。';
    render();
    return;
  }
  render();
  generate(job.startOvertime != null ? 'improve' : 'new', true, job);
}
// Web Locks 対応環境では、初回の自動保存と途中復帰より先に編集権を確保する。
function startEditor() {
  if (storageBlocked) return;
  editorReady = true;
  if (!state.loadError) {
    if (!storageCurrent()) return;
    prepareWorkSnapshots();
    if (!storedInput) save(true);
  }
  render();
  if (!storageBlocked) restoreBackgroundJob();
}
function openEditor() {
  window.addEventListener?.('storage', e => {
    if (editorReady && (e.key === null || e.key === STORAGE || e.key === WORK_STORAGE)) storageCurrent();
  });
  window.addEventListener?.('pagehide', () => {
    editorLeft = true;
    editorReady = false;
    releaseEditor?.();
  });
  window.addEventListener?.('pageshow', e => {
    if (e.persisted) stopEditing('前の画面に戻ったため、保存内容を再読み込みしてください。');
  });
  if (!navigator.locks?.request) {
    startEditor();
    return;
  }
  document.body.inert = true;
  navigator.locks
    .request('koukyu-v4-editor', { ifAvailable: true }, lock => {
      if (editorLeft || storageBlocked) return;
      if (!lock)
        return stopEditing(
          '公休表を別のタブまたはウィンドウで開いています。そちらで編集を続けるか、閉じてからこの画面を再読み込みしてください。'
        );
      const held = new Promise(resolve => {
        releaseEditor = resolve;
      });
      document.body.inert = false;
      startEditor();
      return held;
    })
    .catch(() =>
      stopEditing('編集できるか確認できませんでした。ほかの公休表の画面を閉じて再読み込みしてください。')
    );
}
openEditor();

// 調整指定は本来の希望と分離する。候補は採用操作まで正本に書き込まない。
function checkAdjustments(value, n) {
  if (!value || typeof value !== 'object' || Array.isArray(value))
    throw Error('調整指定を確認してください。');
  for (const row of Object.values(value)) {
    if (!row || typeof row !== 'object' || Array.isArray(row)) throw Error('調整指定を確認してください。');
    for (const [d, k] of Object.entries(row))
      if (!/^[1-9]\d?$/.test(d) || Number(d) > n || !Object.hasOwn(SHIFT, k))
        throw Error('調整指定の日付と勤務を確認してください。');
  }
}
function adjustmentDraft() {
  return clone(schedule().adjustmentDraft ?? schedule().adjustments ?? {});
}
function saveAdjustmentDraft(value) {
  const s = schedule(),
    old = s.adjustmentDraft;
  s.adjustmentDraft = clone(value);
  if (save(true)) {
    if (adjustmentUndo) render();
    return true;
  }
  if (old === undefined) delete s.adjustmentDraft;
  else s.adjustmentDraft = old;
  return false;
}
function storeAdjustment(id, day, shift) {
  const value = adjustmentDraft();
  value[id] ??= {};
  value[id][day] = shift;
  return saveAdjustmentDraft(value);
}
// 勤務のほか、指定・入力・検査結果も照合する。名前付き控えは照合・取消の対象外。
function adjustmentIdentity() {
  return JSON.stringify([key(), data.staff, data.preferences, { ...schedule(), workSnapshot: undefined }]);
}
function canUndoAdjustment() {
  const u = adjustmentUndo;
  if (
    u &&
    (!editorReady ||
      state.busy ||
      state.tab !== 'schedule' ||
      schedule() !== u.schedule ||
      adjustmentIdentity() !== u.after)
  )
    adjustmentUndo = null;
  return !!adjustmentUndo;
}
function undoAdjustment() {
  if (!canUndoAdjustment() || !storageCurrent()) return;
  const { before, schedule: accepted, check } = adjustmentUndo;
  data.schedules[key()] = before;
  if (!persistOpenedTable('調整前の状態を保存できませんでした。採用した表を残しています。')) {
    data.schedules[key()] = accepted;
    render();
    return;
  }
  adjustmentUndo = null;
  clearTimeout(tableCheckTimer);
  tableCheck = check;
  render();
  toast('調整前の表と指定に戻しました');
}
function openAdjustment(message = '', conflictReport = null) {
  if (state.busy || state.archiveView || !hasTable() || workChanged()) return;
  const d = modal('指定して調整'),
    s = schedule(),
    value = adjustmentDraft();
  d.classList.add('adjustment-dialog');
  d.append(
    helpDetails(
      '調整の仕組みと例外の扱い',
      '本来の希望はそのまま。指定を守り、ほかの変更をできるだけ少なくします。候補を見てから採用できます。',
      '変更した条件は必ず守ります。同じルールの例外は、比較できた元の表の件数まで引き継ぎます。前期の実績を直した場合、影響を受ける連勤・連休・単独出勤の例外は引き継ぎません。残業間隔の設定がある表は、各人の残業回数も保ちます。画面を開いたままお待ちください。'
    )
  );
  if (message) {
    const alert = el('p', message, 'danger');
    alert.setAttribute('role', 'alert');
    d.append(alert);
  }
  if (conflictReport) {
    const issues = conflictReport.issues,
      known = issues && (issues.conflicts.length || issues.shortages.length);
    if (known) issueSummary(d, issues, 'adjust');
    const host = known && conflictReport.items.length ? el('details') : d;
    if (host !== d) {
      host.append(el('summary', '計算で調べた条件を見る'));
      d.append(host);
    }
    if (conflictReport.lead) host.append(el('p', conflictReport.lead));
    const items = [...conflictReport.items].sort(
      (a, b) => Number(/月\d+日/.test(b)) - Number(/月\d+日/.test(a))
    );
    const list = el('ul');
    for (const item of items.slice(0, 5)) list.append(el('li', item));
    if (items.length) host.append(list);
    if (items.length > 5) {
      const more = el('details'),
        rest = el('ul');
      more.append(el('summary', 'ほかの条件（' + (items.length - 5) + '件）'));
      for (const item of items.slice(5)) rest.append(el('li', item));
      more.append(rest);
      host.append(more);
    }
  }
  const staff = select(
      activeStaff().map(st => [st.id, st.name]),
      activeStaff()[0]?.id
    ),
    day = select(
      Array.from({ length: days() }, (_, i) => [String(i + 1), dateLabel(i + 1)]),
      String(state.day)
    ),
    shift = select(Object.entries(LONG), 'off');
  d.append(
    field('職員', staff),
    field('日付', day),
    field('変更後の勤務', shift),
    button(
      '調整指定に追加',
      () => {
        if (storeAdjustment(staff.value, Number(day.value), shift.value)) openAdjustment();
        else openAdjustment(state.storageError);
      },
      'wide'
    )
  );
  const entries = Object.entries(value).flatMap(([id, row]) =>
      Object.entries(row).map(([day, shift]) => ({ id, day, shift }))
    ),
    accepted = s.adjustments || {};
  d.append(el('h3', '今回守る指定（' + entries.length + '件）'));
  if (!entries.length)
    d.append(
      el('p', '指定を追加してください。採用済みの指定を解除した場合も、この内容で計算できます。', 'muted')
    );
  for (const e of entries) {
    const row = el('div', undefined, 'adjustment-entry'),
      name = data.staff.find(st => st.id === e.id)?.name || '対象外の職員';
    row.append(
      el(
        'span',
        name +
          ' ' +
          dateLabel(Number(e.day)) +
          ' → ' +
          LONG[e.shift] +
          '（' +
          (accepted[e.id]?.[e.day] === e.shift ? '採用済み' : '今回の指定') +
          '）'
      ),
      button('解除', () => {
        delete value[e.id][e.day];
        if (!Object.keys(value[e.id]).length) delete value[e.id];
        if (saveAdjustmentDraft(value)) openAdjustment();
      })
    );
    d.append(row);
  }
  const wider = input('checkbox', ''),
    label = el('label', '未配布なので、変更を少し増やして負担を減らす別案も探す', 'check');
  wider.checked = false;
  label.prepend(wider);
  d.append(
    label,
    button('この指定で調整する', () => runAdjustment(15, wider.checked), 'primary wide'),
    button('時間をかけて調整する（最大60秒）', () => runAdjustment(60, wider.checked), 'secondary wide'),
    button(
      '指定を採用済みの状態に戻す',
      () => {
        if (saveAdjustmentDraft(accepted)) openAdjustment();
      },
      'plain wide'
    )
  );
}
function previousAdjustmentInput(s, payload) {
  let signature = s.adjustmentOrigin;
  if (signature === undefined) {
    const matches = data.savedTables.filter(
      t => t.period === key() && JSON.stringify(t.schedule?.assignments) === JSON.stringify(s.assignments)
    );
    const sources = new Set(matches.map(t => t.schedule.adjustmentOrigin ?? t.schedule.workSignature));
    signature =
      sources.size === 1
        ? [...sources][0]
        : !matches.length && s.meta?.optimizationPolicy
          ? s.workSignature
          : null;
  }
  if (typeof signature !== 'string') return null;
  const parts = signature.split('|staff:');
  if (parts.length !== 2 || parts[1] !== JSON.stringify(Object.values(payload.map))) return null;
  try {
    return JSON.parse(parts[0].slice(parts[0].indexOf(':') + 1));
  } catch {
    return null;
  }
}
async function runAdjustment(seconds = 15, allowWider = false) {
  if (state.busy || workChanged() || !hasTable() || !completeCurrentTable()) return;
  const s = schedule(),
    payload = clone(inputData()),
    targets = adjustmentDraft(),
    identity = adjustmentIdentity(),
    generation = (state.generation = (state.generation || 0) + 1);
  const remote = {},
    active = new Set(Object.values(payload.map));
  for (const [id, row] of Object.entries(targets))
    if (Object.keys(row).length && !active.has(id)) {
      openAdjustment('対象外の職員への指定があります。解除するか、職員を今期の対象に戻してください。');
      return;
    }
  for (const [id, local] of Object.entries(payload.map))
    if (Object.keys(targets[local] || {}).length) remote[id] = targets[local];
  // 進行中の検査は中止する。戻したときに古い応答を受け取ったり「確認中」のままにしない。
  const check =
    tableCheck?.status === 'failed' && tableCheck.identity === tableCheckIdentity()
      ? clone(tableCheck)
      : null;
  const date = new Date().toDateString();
  const current = () =>
    editorReady &&
    state.generation === generation &&
    schedule() === s &&
    adjustmentIdentity() === identity &&
    date === new Date().toDateString();
  $('dialog').close();
  state.error = null;
  state.calculationLimit = '調整の計算は最大' + seconds + '秒です。';
  state.progressStage =
    '元の表を残したまま、変更の少ない候補を探しています。画面を開いたままお待ちください。';
  busy(true);
  let result, error;
  try {
    result = await api({
      action: 'adjust',
      input: payload.p,
      previousInput: previousAdjustmentInput(s, payload),
      baseAssignments: toRemote(s.assignments, payload.map),
      adjustments: remote,
      ...(allowWider ? { allowWider: true } : {}),
      seconds,
      seed: (state.draftSeed = ((state.draftSeed || 0) % 1000) + 1)
    });
  } catch (e) {
    error = e.message;
  }
  if (state.generation !== generation) return;
  const valid = current();
  state.progressStage = null;
  if (valid) tableCheck = check;
  busy(false);
  if (!valid) {
    if (editorReady && date !== new Date().toDateString())
      openAdjustment('日付が変わりました。指定を確認してもう一度調整してください。');
    return;
  }
  if (error) {
    openAdjustment(error + ' 元の表は残っています。');
    return;
  }
  if (!result || (tableStatus(result) && !completeAssignments(result.assignments, payload))) {
    openAdjustment(incompleteResult);
    return;
  }
  if (!['OPTIMAL', 'FEASIBLE'].includes(result.status)) {
    const messages = {
      INFEASIBLE: '今回の指定と勤務条件を同時に満たす候補は作れません。',
      UNKNOWN: '時間内に候補を見つけられませんでした。不可能と決まったわけではありません。',
      CONFLICT: '本来の希望または固定勤務と重なる指定があります。元の希望は変更していません。'
    };
    let detail = '';
    if (result.conflicts?.length)
      detail =
        ' ' +
        result.conflicts
          .map(
            e =>
              (data.staff.find(st => st.id === payload.map[e.staff])?.name || '職員') + ' ' + dateLabel(e.day)
          )
          .join('、');
    if (result.status === 'INFEASIBLE') {
      const issues = certainIssues(payload, remote),
        report = result.conflictGroups?.length
          ? solverIssues(result.conflictGroups, payload.map)
          : { lead: '', items: [] };
      report.issues = issues;
      openAdjustment(messages.INFEASIBLE, report);
      return;
    }
    openAdjustment(
      (messages[result.status] || (result.errors || ['候補の確認に失敗しました。']).join('／')) + detail
    );
    return;
  }
  // 表示する差分と採用される勤務が一致することを別案も含めて確認する。
  function matches(r) {
    if (!Array.isArray(r.differences) || r.differences.length !== r.changeCount) return false;
    const changed = new Set();
    for (const [id, local] of Object.entries(payload.map)) {
      for (const [day, shift] of Object.entries(r.assignments[id])) {
        if (remote[id]?.[day] && remote[id][day] !== shift) return false;
        if (s.assignments[local][day] !== shift) changed.add(id + ':' + day);
      }
    }
    return (
      changed.size === r.changeCount &&
      r.differences.every(
        e =>
          e &&
          changed.delete(e.staff + ':' + e.day) &&
          e.before === s.assignments[payload.map[e.staff]][e.day] &&
          e.after === r.assignments[e.staff][e.day]
      )
    );
  }
  if (!matches(result)) {
    openAdjustment(incompleteResult);
    return;
  }
  result.nightRestPreferences ??= legacyAdjustmentPreferences(payload.p, result.assignments);
  const alt = allowWider && result.alternative;
  const wider =
    result.minimumChangesProven &&
    alt?.status === 'FEASIBLE' &&
    alt.minimumChangesProven === false &&
    alt.changeCount > result.changeCount &&
    Array.isArray(alt.vsMinimum) &&
    alt.vsMinimum.some(e => e?.better) &&
    !alt.vsMinimum.some(e => !e || e.worse) &&
    completeAssignments(alt.assignments, payload) &&
    matches(alt)
      ? alt
      : null;
  showAdjustmentCandidate({ current, s, payload, targets, result, wider, check });
}
function adjustmentSize(r) {
  const people = new Set(r.differences.map(e => e.staff)).size,
    dates = new Set(r.differences.map(e => e.day)).size;
  return people + '人・' + dates + '日・' + r.changeCount + 'マス';
}
function showAdjustmentCandidate(c, expanded = false) {
  if (!c.current()) {
    if (editorReady) openAdjustment('表や条件、日付が変わりました。もう一度調整してください。');
    return;
  }
  const d = modal(expanded ? '未配布の別案を確認' : '調整候補を確認'),
    r = expanded ? c.wider : c.result;
  d.classList.add('adjustment-dialog');
  $('dialog').scrollTop = 0;
  const name = id => data.staff.find(st => st.id === c.payload.map[id])?.name || '職員';
  // 土日の回数は調整候補の比較画面だけで非表示にする。候補の選定には影響させない。
  const visible = e => !['土日出勤', '土日の夜勤', '土日の残業'].includes(e.label);
  const changes = (r.personalChanges || []).filter(visible);
  const change = e => name(e.staff) + '　' + e.label + '：' + e.before + ' → ' + e.after;
  // 同じ人の複数の変化は最初の一つを見せ、残りをまとめて開けるようにする。
  function impact(parent, items, title) {
    const shown = new Set(),
      rest = [];
    for (const e of items) {
      if (shown.has(e.staff)) rest.push(e);
      else {
        parent.append(el('p', change(e)));
        shown.add(e.staff);
      }
    }
    if (rest.length) {
      const more = el('details');
      more.append(el('summary', title + '（' + rest.length + '件）'));
      for (const e of rest) more.append(el('p', change(e)));
      parent.append(more);
    }
  }
  const specified = r.differences.filter(e => e.specified).length;
  d.append(
    el('strong', adjustmentSize(r) + 'を変更'),
    el('p', '指定 ' + specified + 'マス ＋ 自動調整 ' + (r.changeCount - specified) + 'マス', 'small')
  );
  d.append(
    el(
      'p',
      expanded
        ? '変更を増やし、負担を減らす案です。'
        : r.minimumChangesProven
          ? '今回の条件で変更マス数は最少です。'
          : '条件を満たす候補です。変更マス数が最少かは未確認です。',
      'muted'
    )
  );
  const warnings = el('div', undefined, 'adjustment-warnings');
  warnings.append(el('h3', '元の表より悪くなる点'));
  impact(
    warnings,
    changes.filter(e => e.worse),
    'ほかに悪くなる点'
  );
  d.append(warnings);
  const night = nightPreferencePanel(r);
  if (night.children.length) d.append(night);
  if (r.retainedExceptions?.length)
    d.append(
      banner(
        '元の表から許容した例外：' + r.retainedExceptions.map(e => exceptionText(e, c.payload.map)).join('／')
      )
    );
  const boundary = historyVerificationPanel(r);
  if (boundary) d.append(boundary);
  else if (!r.boundaryComplete)
    d.append(banner('前期の確認が未完了です。未入力部分の仮定を含む下書きです。'));
  const labels = {
    overtimeTotal: '残業合計（回）',
    nightSpread: '夜勤回数の差',
    surplusTotal: '必要人数を超えた延べ人数',
    abDeviation: 'A・B比率の偏り',
    nightGap: '夜勤の空白の超過（日）',
    nightPreferenceMisses: '希望休の夜勤後配置の未達',
    abDistribution: 'A・Bの月内集中',
    overtimeCrowding: '残業の月内集中',
    overtimeBalance: '残業回数の偏り'
  };
  for (const [k, label] of Object.entries(labels)) {
    const a = r.balanceBefore?.[k],
      b = r.balanceAfter?.[k];
    if (Number.isFinite(a) && Number.isFinite(b) && b > a)
      warnings.append(el('p', label + '：' + a + ' → ' + b));
  }
  if (warnings.children.length === 1) {
    warnings.className = 'small';
    warnings.replaceChildren(el('p', '比較したバランス指標に悪化はありません。'));
  }
  if (c.wider) {
    d.append(
      el('h3', '変更を抑えた案 → 未配布の別案'),
      el('p', adjustmentSize(c.result) + ' → ' + adjustmentSize(c.wider))
    );
    impact(
      d,
      c.wider.vsMinimum.filter(e => e.better && visible(e)),
      'ほかに良くなる点'
    );
    d.append(
      button(
        expanded ? '変更を抑えた案に戻る' : '別案の変更を見る',
        () => showAdjustmentCandidate(c, !expanded),
        'secondary wide'
      )
    );
  }
  const other = changes.filter(e => !e.worse);
  if (other.length) {
    const more = el('details');
    more.append(el('summary', 'ほかの変化（' + other.length + '件）'));
    for (const e of other) more.append(el('p', change(e)));
    d.append(more);
  }
  const list = el('ul', undefined, 'adjustment-diff');
  for (const e of r.differences)
    list.append(
      el(
        'li',
        name(e.staff) +
          ' ' +
          dateLabel(e.day) +
          '：' +
          LONG[e.before] +
          ' → ' +
          LONG[e.after] +
          '（' +
          (e.specified ? '指定' : '自動調整') +
          '）'
      )
    );
  d.append(list);
  d.append(
    button(
      expanded ? 'この別案を採用する' : 'この候補を採用する',
      () => acceptAdjustment(c, expanded),
      'primary wide'
    ),
    button('採用せず指定に戻る', () => openAdjustment(), 'wide')
  );
}
function acceptAdjustment(c, expanded) {
  if (state.busy || !c.current()) {
    state.error = '表や条件、日付が変わったため、この候補は採用できません。もう一度調整してください。';
    $('dialog').close();
    render();
    return false;
  }
  const s = c.s,
    old = clone(s),
    r = expanded ? c.wider : c.result;
  s.adjustments = clone(c.targets);
  delete s.adjustmentDraft;
  delete s.manualOverrides;
  s.assignments = fromRemote(r.assignments, c.payload.map);
  delete s.workSnapshot;
  delete s.nightGapSpacing;
  const signature = inputData().signature;
  s.workSignature = signature;
  s.adjustmentOrigin = signature;
  // 最少変更の証明を、通常の配置品質の最適証明として表示しない。
  s.meta = {
    status: 'VALID',
    signature,
    tableSignature: JSON.stringify(s.assignments),
    boundaryComplete: r.boundaryComplete,
    historyVerification: r.historyVerification,
    validationErrors: r.retainedExceptions || [],
    ruleExceptions: r.retainedExceptions || [],
    nightRestPreferences: r.nightRestPreferences,
    adjustment: {
      policy: r.adjustmentPolicy,
      changeCount: r.changeCount,
      minimumChangesProven: r.minimumChangesProven,
      seconds: r.seconds
    }
  };
  ensureWorkSnapshot();
  if (!persistOpenedTable()) {
    for (const k of Object.keys(s)) delete s[k];
    Object.assign(s, old);
    render();
    showAdjustmentCandidate(c, expanded);
    $('dialog-body').append(banner(state.storageError));
    return false;
  }
  adjustmentUndo = { before: old, schedule: s, after: adjustmentIdentity(), check: c.check };
  clearTimeout(tableCheckTimer);
  tableCheck = null;
  $('dialog').close();
  render();
  showCreationSection('roster-result');
  toast('調整候補を採用しました');
  return true;
}
