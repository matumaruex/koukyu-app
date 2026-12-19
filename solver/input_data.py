"""入力形式を検査・正規化する。シフトを組む処理は含めない。"""
from calendar import monthrange
from copy import deepcopy
from datetime import date, timedelta
from .overtime_cycles import eligible as cycle_eligible

SHIFTS = ('off', 'early', 'late', 'overtime', 'night', 'nightOff', 'part')
OVERTIME_MONTHLY_LIMIT = 6


def history_night_conflicts(values):
    """入力した隣接日だけを検査する。day=0 は今期初日の前日。"""
    conflicts = []
    for i in range(1, len(values)):
        previous, actual = values[i-1:i+1]
        if ((previous == 'night') != (actual == 'nightOff')
                or (previous == 'nightOff' and actual != 'off')):
            conflicts.append({'day': i + 1 - len(values), 'previous': previous, 'actual': actual})
    return conflicts


def history_verification(p):
    """5日で確定できる判定と、それ以前の実績が必要な判定を区別する。"""
    provided = {st['id']: len(p['history'].get(st['id'], [])) for st in p['staff']}
    issues = []
    for st in p['staff']:
        sid = st['id']
        values = p['history'].get(sid, [])
        if not values:
            issues.append({'staff': sid, 'provided': 0, 'required': 5, 'reasons': ['missing']})
            continue
        # 実績は例外でも保持し、確認範囲だけを制限する。7日の旧履歴も補完前に検査。
        conflicts = history_night_conflicts(values)
        reasons, required = [], len(values)
        resets = {'off', 'nightOff'} | ({'night'} if st['excludeNightFromConsecutive'] else set())
        lookback = (st['maxConsecutive'] or 3) + int(st['allowConsecutivePlus1'])
        if len(values) < 7 and lookback > len(values) and not any(v in resets for v in values):
            reasons.append('consecutive')
            required = max(required, lookback)
        if (p['partWeeklyLimit'] and st['type'] == 'part' and st['maxDaysPerWeek'] < 7
                and p['start'].weekday() > len(values)):
            reasons.append('weekly')
            required = max(required, p['start'].weekday())
        if (len(values) < 7 and p['overtimeCycleLimit'] and cycle_eligible(p, st)
                and not any(v in ('off', 'nightOff', 'overtime') for v in values)):
            reasons.append('overtime_cycle')
            required = 7
        if conflicts:
            reasons.append('night_sequence')
        if reasons:
            issue = {'staff': sid, 'provided': len(values), 'required': required, 'reasons': reasons}
            if conflicts:
                issue['nightConflicts'] = conflicts
            issues.append(issue)
    return {'providedDays': provided, 'issues': issues}


def overtime_profile(p, st):
    """出勤できる日数から、A残の上限を決める。
    出勤できる日数＝期間日数−max(公休の最低日数, 希望休の日数)。作る前に決まる値なので計算が重くならない。
    希望休が最低日数以内の人は普通の人と同じ（上限6回）。長期休暇などで希望休が多い人は、
    上限6回を「出勤できる日数÷普通の出勤日数」の比率で縮める（切り上げ）。"""
    n = p['days']
    normal = n - st['monthlyDaysOff']
    available = n - max(st['monthlyDaysOff'], len(set(p['requests'].get(st['id'], []))))
    if normal <= 0 or available >= normal:
        return {'available': max(available, 0), 'normal': max(normal, 0), 'proportional': False,
                'cap': OVERTIME_MONTHLY_LIMIT}
    if available <= 0:
        return {'available': 0, 'normal': normal, 'proportional': True, 'cap': 0}
    cap = min(OVERTIME_MONTHLY_LIMIT, (OVERTIME_MONTHLY_LIMIT * available + normal - 1) // normal)
    return {'available': available, 'normal': normal, 'proportional': True, 'cap': cap}


def normalize(raw):
    if not isinstance(raw, dict):
        raise ValueError('Input must be an object.')
    p = deepcopy(raw)
    year, month = p.get('year'), p.get('month')
    if type(year) is not int or type(month) is not int or not 2000 <= year <= 2100 or not 1 <= month <= 12:
        raise ValueError('year/month must be a valid year (2000..2100) and month.')
    p['days'] = monthrange(year, month)[1]
    p.setdefault('maxExtraOffSpread', 1)
    if type(p['maxExtraOffSpread']) is not int or not 0 <= p['maxExtraOffSpread'] <= p['days']:
        raise ValueError('maxExtraOffSpread must be an integer from 0 to period length.')
    p['start'] = date(year, month, 16)
    # 通常画面では週上限を使わない。項目がない旧入力は当時の判定を維持する。
    if type(p.get('periodBalance', False)) is not bool:
        raise ValueError('月内の配分設定を確認してください。')
    reference = p.get('periodPreferenceReference')
    if reference is not None and (type(reference) is not int or not 0 <= reference <= 40 * p['days']):
        raise ValueError('夜勤明け希望の比較件数を確認してください。')
    if type(p.get('periodPreferenceTrade', False)) is not bool:
        raise ValueError('月内配分と夜勤明け希望の設定を確認してください。')
    severe = p.get('periodSevereReference')
    if severe is not None and (type(severe) is not int or not 0 <= severe <= 40):
        raise ValueError('月内配分の比較人数を確認してください。')
    # 旧表・旧クライアントからの検査は作成当時の勤務可否を維持する。
    p.setdefault('requestOverrides', False)
    if type(p['requestOverrides']) is not bool:
        raise ValueError('希望勤務の例外設定を確認してください。')
    p.setdefault('overtimeGapTiers', False)
    if type(p['overtimeGapTiers']) is not bool:
        raise ValueError('残業間隔の設定を確認してください。')
    p.setdefault('maxConsecutiveOff', None)
    if p['maxConsecutiveOff'] is not None and (type(p['maxConsecutiveOff']) is not int or p['maxConsecutiveOff'] != 3):
        raise ValueError('maxConsecutiveOff must be 3 when enabled.')
    p.setdefault('partWeeklyLimit', True)
    if type(p['partWeeklyLimit']) is not bool:
        raise ValueError('partWeeklyLimit must be boolean.')
    # 通常画面が自動で指定する。旧API・旧表の評価は、項目がなければ従来どおり。
    p.setdefault('overtimeSpacing', False)
    if type(p['overtimeSpacing']) is not bool:
        raise ValueError('overtimeSpacing must be boolean.')
    p.setdefault('abDistribution', False)
    if type(p['abDistribution']) is not bool:
        raise ValueError('abDistribution must be boolean.')
    p.setdefault('staffingTargetFirst', False)
    if type(p['staffingTargetFirst']) is not bool:
        raise ValueError('staffingTargetFirst must be boolean.')
    p.setdefault('nightDistribution', False)
    if type(p['nightDistribution']) is not bool:
        raise ValueError('nightDistribution must be boolean.')
    p.setdefault('nightGapSpacing', False)
    if type(p['nightGapSpacing']) is not bool:
        raise ValueError('nightGapSpacing は true か false で指定してください。')
    if p['nightGapSpacing'] and not p['nightDistribution']:
        raise ValueError('nightGapSpacing を使うときは nightDistribution を true にしてください。')
    p.setdefault('overtimeDistribution', False)
    if type(p['overtimeDistribution']) is not bool:
        raise ValueError('overtimeDistribution must be boolean.')
    # 通常画面では全員共通。旧入力・旧表では当時の職員ごとの指定を保つ。
    p.setdefault('excludeNightFromConsecutive', False)
    if type(p['excludeNightFromConsecutive']) is not bool:
        raise ValueError('excludeNightFromConsecutive must be boolean.')
    # A残は1回の出勤サイクルに1回まで（3.40、通常版の画面が送る。人数不足を減らすためだけに2回目を許す）。
    p.setdefault('overtimeCycleLimit', False)
    if type(p['overtimeCycleLimit']) is not bool:
        raise ValueError('overtimeCycleLimit must be boolean.')
    # 連休の設定をした人どうしの連休の回数の差を1回以内に（3.46、通常版の画面が連休の設定をした人がいるときだけ送る）。
    p.setdefault('restCountBalance', False)
    if type(p['restCountBalance']) is not bool:
        raise ValueError('restCountBalance must be boolean.')
    p.setdefault('requiredStaff', [4, 4, 4])
    p.setdefault('maxReducedSundays', 3)
    slots = p.setdefault('sundayReductionSlots', [0, 1])
    if (not isinstance(slots, list) or not slots
            or any(type(i) is not int or i not in range(3) for i in slots)
            or len(set(slots)) != len(slots)):
        raise ValueError('日曜に人数を減らせる時間帯を確認してください。')
    def valid_counts(values):
        return isinstance(values, list) and len(values) == 3 and all(type(v) is int and 0 <= v <= 40 for v in values)
    if not valid_counts(p['requiredStaff']):
        raise ValueError('requiredStaff must contain morning, noon and evening counts (0..40).')
    if type(p['maxReducedSundays']) is not int or not 0 <= p['maxReducedSundays'] <= 5:
        raise ValueError('maxReducedSundays must be an integer from 0 to 5.')
    p.setdefault('dailyRequiredStaff', {})
    if not isinstance(p['dailyRequiredStaff'], dict):
        raise ValueError('dailyRequiredStaff must map period days to three counts.')
    daily = {}
    for key, counts in p['dailyRequiredStaff'].items():
        if (not str(key).isdigit() or not 1 <= int(key) <= p['days']
                or int(key) in daily or not valid_counts(counts)):
            raise ValueError('dailyRequiredStaff contains an invalid day or staffing counts.')
        daily[int(key)] = counts
    p['dailyRequiredStaff'] = daily
    if not isinstance(p.get('staff'), list) or not p['staff']:
        raise ValueError('staff must be a nonempty list.')
    ids = set()
    for st in p['staff']:
        if not isinstance(st, dict):
            raise ValueError('Each staff entry must be an object.')
        sid = st.get('id')
        if not isinstance(sid, str) or not sid or sid in ids:
            raise ValueError('Staff IDs must be nonempty and unique.')
        ids.add(sid)
        if st.get('type') not in ('full', 'fulltime', 'part'):
            raise ValueError(f'{sid}: invalid staff type.')
        st.setdefault('dayShiftType', 'both')
        if st['dayShiftType'] not in ('both', 'early', 'late'):
            raise ValueError(f'{sid}: invalid dayShiftType.')
        st.setdefault('nightShiftType', 'all' if st.get('canNightShift') else 'none')
        if st['nightShiftType'] not in ('none', 'all', 'weekday'):
            raise ValueError(f'{sid}: invalid nightShiftType.')
        for field, default, lo, hi in [('monthlyDaysOff', 9, 0, p['days']), ('minConsecutiveRest', 0, 0, 2), ('overtimePreference', 0, 0, 4), ('maxConsecutive', 0, 0, 6), ('maxDaysPerWeek', 3, 1, 7)]:
            st.setdefault(field, default)
            if type(st[field]) is not int or not lo <= st[field] <= hi:
                raise ValueError(f'{sid}: invalid {field}.')
        # dayShiftFlexible：Aのみ・Bのみの人でも、守ると表が作れないときだけ逆の日勤を許す（中間ルール）。
        # noConsecutiveRest：この人には連休（2日以上続く公休）を作らない。連休の必須回数とは同時に指定できない。
        # nightRemainderPriority：夜勤が割り切れないとき、多いほうの回数を優先して受け持つ（夜勤できるフルタイムだけ有効）。
        # fixedDaysOff：通常版の公休を monthlyDaysOff 日ちょうどにする。明けは含めない。
        for field in ('canOvertime', 'allowConsecutivePlus1', 'dayShiftFlexible', 'noThreeEarly', 'noConsecutiveRest', 'nightRemainderPriority', 'fixedDaysOff', 'excludeNightFromConsecutive', 'avoidIsolatedWork'):
            st.setdefault(field, False)
            if type(st[field]) is not bool:
                raise ValueError(f'{sid}: {field} must be boolean.')
        exact = st.get('overtimeExact')
        if exact is not None:
            if type(exact) is not int or not 0 <= exact <= OVERTIME_MONTHLY_LIMIT:
                raise ValueError(f'{sid}: 残業の確定数は0〜6回で指定してください。')
            if st['type'] == 'part' or not st['canOvertime']:
                raise ValueError(f'{sid}: 残業可能な職員だけ確定数を指定できます。')
            st['overtimePreference'] = 0
        if p['excludeNightFromConsecutive']:
            st['excludeNightFromConsecutive'] = True
        if st['noConsecutiveRest'] and st['minConsecutiveRest']:
            raise ValueError(f'{sid}: noConsecutiveRest cannot be combined with minConsecutiveRest.')
        if st['type'] == 'part':
            try:
                times = []
                for field in ('startTime', 'endTime'):
                    value = st[field]
                    if not isinstance(value, str) or len(value) != 5 or value[2] != ':':
                        raise ValueError()
                    hh, mm = map(int, value.split(':'))
                    if not 0 <= hh <= 23 or not 0 <= mm <= 59:
                        raise ValueError()
                    times.append(hh * 60 + mm)
                if times[0] >= times[1]:
                    raise ValueError()
            except (KeyError, ValueError, TypeError):
                raise ValueError(f'{sid}: valid same-day part-time start/end required.') from None
    p.setdefault('nightRestRequiredStaff', [])
    selected = p['nightRestRequiredStaff']
    if (not isinstance(selected, list) or any(not isinstance(sid, str) or sid not in ids for sid in selected)
            or len(selected) != len(set(selected))):
        raise ValueError('nightRestRequiredStaff must contain unique registered staff IDs.')
    # 希望休を夜勤後にするのは基本機能。旧バックアップのオン・オフは使用しない。
    p['nightRestRequiredStaff'] = [st['id'] for st in p['staff']
                                   if st['type'] != 'part' and st['nightShiftType'] != 'none']
    p.setdefault('fairnessExcludedStaff', [])
    excluded = p['fairnessExcludedStaff']
    if (not isinstance(excluded, list) or any(not isinstance(sid, str) or sid not in ids for sid in excluded)
            or len(excluded) != len(set(excluded))):
        raise ValueError('fairnessExcludedStaff must contain unique registered staff IDs.')
    p.setdefault('requests', {})
    p.setdefault('shiftRequests', {})
    p.setdefault('excludedShifts', {})
    p.setdefault('locked', {})
    p.setdefault('adjustments', {})
    p.setdefault('history', {})
    for field in ('requests', 'shiftRequests', 'excludedShifts', 'locked', 'adjustments', 'history'):
        if not isinstance(p[field], dict) or set(p[field]) - ids:
            raise ValueError(f'{field}: unknown staff ID or invalid mapping.')
    for sid, days in p['requests'].items():
        if not isinstance(days, list) or any(type(d) is not int or not 1 <= d <= p['days'] for d in days):
            raise ValueError(f'{sid}: request days must be period-relative integers.')
    for sid, values in p['excludedShifts'].items():
        if not isinstance(values, dict):
            raise ValueError('除外希望の形式を確認してください。')
        normalized = {}
        for key, shifts in values.items():
            if (type(key) not in (str, int) or not str(key).isdecimal()
                    or not 1 <= int(key) <= p['days'] or int(key) in normalized
                    or not isinstance(shifts, list) or not shifts
                    or any(not isinstance(v, str) or v not in SHIFTS for v in shifts)
                    or len(set(shifts)) != len(shifts)):
                raise ValueError('除外希望の日付と勤務を確認してください。')
            normalized[int(key)] = shifts
        p['excludedShifts'][sid] = normalized
    for sid, values in p['shiftRequests'].items():
        if not isinstance(values, dict):
            raise ValueError(f'{sid}: shiftRequests must map period day to requested shift.')
        normalized = {}
        for key, value in values.items():
            if (type(key) not in (str, int) or not str(key).isdigit()
                    or not 1 <= int(key) <= p['days'] or int(key) in normalized
                    or not isinstance(value, str)
                    or value not in ('early', 'late', 'overtime', 'night', 'part')):
                raise ValueError(f'{sid}: invalid requested shift or day.')
            normalized[int(key)] = value
        p['shiftRequests'][sid] = normalized
    for sid, values in p['adjustments'].items():
        if not isinstance(values, dict):
            raise ValueError('調整指定の形式を確認してください。')
        normalized = {}
        for day, shift in values.items():
            if (type(day) not in (str, int) or not str(day).isdigit()
                    or not 1 <= int(day) <= p['days'] or int(day) in normalized
                    or not isinstance(shift, str) or shift not in SHIFTS):
                raise ValueError('調整指定の日付と勤務を確認してください。')
            normalized[int(day)] = shift
        p['adjustments'][sid] = normalized
    for sid, values in p['locked'].items():
        if not isinstance(values, dict):
            raise ValueError(f'{sid}: locked must map period day to shift.')
        normalized = {}
        for key, value in values.items():
            if (type(key) not in (str, int) or not str(key).isascii() or not str(key).isdigit()
                    or not 1 <= int(key) <= p['days'] or not isinstance(value, str) or value not in SHIFTS):
                raise ValueError(f'{sid}: invalid locked shift.')
            day = int(key)
            if day in normalized:
                raise ValueError(f'{sid}: {day}日目の固定勤務が重複しています。1件にしてください。')
            normalized[day] = value
        p['locked'][sid] = normalized
    for sid, history in p['history'].items():
        if not isinstance(history, list) or len(history) not in (5, 7) or any(v not in SHIFTS for v in history):
            raise ValueError(f'{sid}: history must contain five or seven preceding days, oldest first.')
    p['historyVerification'] = history_verification(p)
    p['boundaryComplete'] = not p['historyVerification']['issues']
    # 実際に前期の勤務が入力された職員。仮定の休み（下の補完）とは区別する。
    p['historyProvided'] = set(p['history'])
    # 既存の計算用の添字は7日分を維持する。未入力部分の公休は計算上の仮定であり、
    # 判定へ影響し得る場合は上の確認結果を未完了にする。元の入力は書き換えない。
    for sid in ids:
        values = p['history'].get(sid, [])
        p['history'][sid] = ['off'] * (7 - len(values)) + values
    p['historyPolicy'] = ('five-day-no-weekly-1' if not p['partWeeklyLimit'] else
                          'five-day-history-1' if any(v == 5 for v in p['historyVerification']['providedDays'].values()) else None)
    if 'plannedOvertime' in p:
        planned = p['plannedOvertime']
        eligible = {st['id'] for st in p['staff'] if st['type'] != 'part' and st['canOvertime']}
        if (not isinstance(planned, dict) or set(planned) != eligible
                or any(type(v) is not int or not 0 <= v <= 6 for v in planned.values())):
            raise ValueError('職員別の残業配分を確認してください。')
    return p

