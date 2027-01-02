"""表示中の表を変更せず、選んだ例外だけを再検査する。通常作成からは呼ばない。"""
from copy import deepcopy
from datetime import timedelta
from itertools import combinations
from time import monotonic

from ortools.sat.python import cp_model

from .adjustment import balance, exception_counts
from .allocation import CHECKPOINTS, covers, metrics
from .input_data import SHIFTS, normalize
from .night_preferences import report as preferences
from .overtime_cycles import report as cycles
from .validator import validate, is_rule_exception

LABELS = dict(off='公休', early='A', late='B', overtime='残', part='P', night='夜勤', nightOff='明け')
SOURCES = dict(requests='希望休', shiftRequests='希望勤務', locked='固定', adjustments='調整指定',
               excludedShifts='除外希望')
QUALITY = {'ab', 'nightSpread', 'overtimeBalance', 'cycle', 'gap', 'nightRest'}


def date(p, d):
    dt = p['start'] + timedelta(days=d - 1)
    return f'{dt.month}月{dt.day}日'


def name(sid):
    # 実名を送らず、画面で該当する表の名前に置き換える。
    return f'【{sid}】'


def count(p, rows, d, t):
    return sum(covers(st, rows[st['id']][str(d)], t) for st in p['staff'])


def cycle_count(p, rows):
    return (cycles(p, rows) or {}).get('excess', 0)


def source(p, sid, d):
    if d < 1:
        return '前期実績' if sid in p['historyProvided'] else ''
    return '・'.join(title for key, title in SOURCES.items()
                    if d in p[key].get(sid, ()) and key != 'excludedShifts')


def noon_reason(p):
    # 全日夜勤1人、明けは直前の夜勤と一対一。日勤はA・B・残のどれでも昼1人。
    n = p['days']
    full = [s for s in p['staff'] if s['type'] != 'part']
    parts = [s for s in p['staff'] if s['type'] == 'part' and covers(s, 'part', 600)]
    if not all(s['fixedDaysOff'] for s in full + parts):
        return None
    recovery = n - 1 + sum(p['history'][s['id']][-1] == 'night' for s in full)
    day = sum(n - s['monthlyDaysOff'] for s in full) - n - recovery
    part = sum(n - s['monthlyDaysOff'] for s in parts)
    need = sum(p['dailyRequiredStaff'].get(d, p['requiredStaff'])[1] for d in range(1, n + 1))
    if day + part > need:
        return (f'公休日数が固定のため、夜勤・明けを除く常勤{day}人分とパート{part}人分で、'
                f'昼は延べ{day + part}人分です。必要な{need}人分を少なくとも{day + part - need}人分超えます。'
                '超過する日までは決まりません。')


def part_pattern(p, st):
    """連休と単独出勤を両方避けると公休日が一意に決まる場合の必要条件。"""
    sid = st['id']
    if st['type'] != 'part' or not st['noConsecutiveRest'] or not st['fixedDaysOff']:
        return []
    n, off = p['days'], st['monthlyDaysOff']
    wishes = sorted(set(p['requests'].get(sid, [])))
    if n != 3 * off - 2 or any(p[k].get(sid) for k in ('locked', 'adjustments', 'excludedShifts')):
        return []
    # 連休も単独出勤もなければ、公休の間には最低2日の出勤が必要。
    # 期間がちょうど埋まる場合だけ、全候補が一つの並びに絞れる。
    if any(b == a + 1 for a, b in zip(wishes, wishes[1:])):
        return []
    required = set(range(1, n + 1, 3))
    outside = [d for d in wishes if d not in required]
    if not outside:
        return []
    return [f'公休{off}日を連休にも単独出勤にもしないには、{n}日間では初日から3日ごとに休む必要があります。'
            + '・'.join(date(p, d) for d in outside) + 'の希望休がこの並びから外れます。'
            '他の希望休だけを取り下げても解消しません。']


def facts(p, rows, e, m):
    code, sid, day = e['code'], e.get('staff'), e.get('day')
    st = next((s for s in p['staff'] if s['id'] == sid), None)
    notes = []
    if code in ('surplus', 'coverage'):
        t = e['time']
        active = [name(s['id']) + '（' + LABELS[rows[s['id']][str(day)]] + '）'
                  for s in p['staff'] if covers(s, rows[s['id']][str(day)], t)]
        notes.append('この時間の勤務者は' + ('、'.join(active) if active else '0人') + 'です。')
        if code == 'surplus' and t == 600 and (reason := noon_reason(p)):
            notes.append(reason)
        fixed = [name(s['id']) + ' ' + source(p, s['id'], day) for s in p['staff']
                 if source(p, s['id'], day) and
                 covers(s, rows[s['id']][str(day)], t) == (code == 'surplus')]
        if fixed:
            notes.append('当日の指定に該当する職員は' + '、'.join(fixed) + 'です。')
        if code == 'coverage':
            unavailable = []
            for person in p['staff']:
                k = person['id']
                prev = p['history'][k][-1] if day == 1 else rows[k][str(day-1)]
                if prev == 'nightOff':
                    unavailable.append(name(k) + 'は明けの翌日で公休')
                elif prev == 'night' and t >= 540:
                    unavailable.append(name(k) + 'は夜勤明けで9時まで')
                elif person['type'] == 'part' and not covers(person, 'part', t):
                    unavailable.append(name(k) + 'は勤務時間外')
            if unavailable:
                notes.append('この配置で勤務に入れない理由　' + '、'.join(unavailable))
    if code == 'isolated_work':
        d = e.get('workDay', day)
        a, b = source(p, sid, d-1), source(p, sid, d+1)
        if a and b and d >= 1:
            notes.append(f'{date(p,d-1)}は{a}、{date(p,d+1)}は{b}です。')
            if st['noConsecutiveRest'] and not source(p, sid, d):
                notes.append('間の日を自動で公休にすると「連休なし」に反するため、出勤が1日だけ残ります。')
        notes.extend(part_pattern(p, st))
    if code in ('consecutive', 'consecutive_plus_one', 'isolated_work', 'rest_streak',
                'no_consecutive_rest', 'day_shift_eligibility', 'gap', 'nightRest', 'ab'):
        start, end = window(e, p['days'])
        row = rows[sid]
        span = []
        for d in range(max(-6, start), min(p['days'], end) + 1):
            shift = row[str(d)] if d > 0 else p['history'][sid][d+6]
            why = source(p, sid, d)
            if d <= 0 and not why:
                continue
            if end-start <= 7 or why:
                span.append(date(p, d) + ' ' + LABELS[shift] + (f'（{why}）' if why else ''))
        if span:
            notes.append('勤務の内訳　' + '、'.join(span))
        if code == 'consecutive' and start <= 0:
            notes.append(f'前期末からの{1-start}日分も連勤日数に含まれています。')
        if code in ('consecutive', 'no_consecutive_rest', 'day_shift_eligibility', 'isolated_work') and all(
                source(p, sid, d) for d in range(start, end+1)):
            notes.append('この並びは希望・固定・調整指定または前期実績で決まっています。')
        if code == 'ab':
            lo, hi = ab_limits(m, sid)
            notes.append(f'各人の日勤回数と全体のA・B比率を保ち、本人のAを{lo}〜{hi}回にできるか調べます。')
    if code in ('consecutive', 'consecutive_plus_one', 'isolated_work', 'no_consecutive_rest', 'rest_streak'):
        notes.append(f'本人の条件は公休{st["monthlyDaysOff"]}日' + ('固定' if st['fixedDaysOff'] else '以上')
                     + f'、最大{st["maxConsecutive"] or 3}連勤' + ('（月1回は＋1日可）' if st['allowConsecutivePlus1'] else '') + 'です。')
    if code == 'rest_balance':
        notes.append('2日以上続く公休を1回として数えます。' +
                     '、'.join(f'{name(k)} {v}回' for k, v in e['counts'].items()))
    if code in ('nightSpread', 'night_remainder'):
        notes.append('夜勤回数と条件　' + '、'.join(
            f'{name(s["id"])} {list(rows[s["id"]].values()).count("night")}回'
            + ('（曜日制限あり）' if s['nightShiftType'] == 'weekday' else '')
            + ('（端数優先）' if s['nightRemainderPriority'] else '')
            for s in p['staff'] if s['type'] != 'part' and s['nightShiftType'] != 'none'))
    if code == 'overtimeBalance':
        notes.append('残業合計を保ち、確定回数・出勤可能日数・多めの希望を考慮して配分の差を調べます。')
        if m['overtimeBalance'] == 0:
            notes.append('希望の上乗せ分などを差し引いた配分の差はすでに0です。')
    if code == 'night_coverage':
        notes.append('夜勤は毎日1人必要です。前日の勤務と翌日の明け・公休も合わせて確認します。')
    if code == 'cycle':
        notes.append('公休か明けまでに残業が重なった回数は' + str(cycle_count(p, rows)) + '回です。')
    if not p['boundaryComplete']:
        notes.append('前期の情報が不完全です。以下の判定は計算上の仮定を含みます。')
    return notes


def window(e, n):
    d = e.get('workDay', e.get('day'))
    if e['code'] == 'isolated_work':
        return d-1, d+1
    if e['code'] == 'consecutive':
        return d-e['actual']+1, d
    if e['code'] in ('gap', 'nightRest'):
        return d-3, d
    return e.get('start', d or 1), e.get('end', d or n)


def alternative_inputs(p, rows, e):
    """本人と当日の指定を優先。設定の変更と希望の取り下げは仮定としてのみ試す。"""
    start, end = window(e, p['days'])
    people = sorted(p['staff'], key=lambda s: (s['id'] != e.get('staff'),
                    not bool(source(p, s['id'], start)), s['type'] != 'part'))
    for st in people:
        sid = st['id']
        if e.get('staff') and sid != e['staff']:
            continue
        if st['fixedDaysOff'] and e['code'] == 'surplus' and covers(st, rows[sid][str(e['day'])], e['time']):
            yield (sid, 'fixedDaysOff', None)
        for d in range(max(1, start), min(end, p['days']) + 1):
            for field in SOURCES:
                if d in p[field].get(sid, ()) and not (e['code'] == 'nightRest' and d == end and field == 'requests'):
                    yield (sid, field, d)
        if st['fixedDaysOff'] and e['code'] not in ('surplus', 'coverage', 'night_coverage'):
            yield (sid, 'fixedDaysOff', None)
        if st['noConsecutiveRest'] and e['code'] == 'isolated_work':
            yield (sid, 'noConsecutiveRest', None)
        if e['code'] in ('coverage', 'consecutive', 'consecutive_plus_one') and not st['allowConsecutivePlus1']:
            yield (sid, 'allowConsecutivePlus1', None)
    if e.get('staff'):
        for st in people:
            sid = st['id']
            if sid == e['staff']:
                continue
            for field in SOURCES:
                for d in sorted(p[field].get(sid, ())):
                    if start <= d <= end:
                        yield (sid, field, d)


def change(raw, p, edits):
    trial, labels = deepcopy(raw), []
    for sid, field, d in edits:
        st = next(s for s in trial['staff'] if s['id'] == sid)
        if field == 'requests':
            trial[field][sid] = [x for x in trial[field][sid] if x != d]
        elif field in SOURCES:
            mapping = trial[field][sid]
            del mapping[next(k for k in mapping if int(k) == d)]
        else:
            st[field] = field == 'allowConsecutivePlus1'
        if field in SOURCES:
            label = date(p, d) + 'の' + SOURCES[field] + 'を外す'
        elif field == 'fixedDaysOff':
            label = f'公休{st["monthlyDaysOff"]}日固定を「{st["monthlyDaysOff"]}日以上」にする'
        elif field == 'noConsecutiveRest':
            label = '「連休なし」を外す'
        else:
            label = '連勤＋1日を月1回許可する'
        labels.append(name(sid) + 'の' + label)
    return trial, '、'.join(labels) or '今の条件のまま'

def check_target(payload, p, rows, errors):
    spec = payload.get('issue')
    if not isinstance(spec, dict) or not isinstance(spec.get('code'), str):
        raise ValueError('調べる例外を選んでください。')
    code, sid, d = spec['code'], spec.get('staff'), spec.get('day')
    if sid is not None and (not isinstance(sid, str) or sid not in rows):
        raise ValueError('対象職員を確認してください。')
    if d is not None and (type(d) is not int or not 1 <= d <= p['days']):
        raise ValueError('対象日を確認してください。')
    for e in errors:
        if (e['code'] == code and e.get('staff') == sid and e.get('day') == d
                and e.get('time') == spec.get('time') and
                (is_rule_exception(p, e) or code in ('coverage', 'night_coverage'))):
            return e
    if code == 'surplus' and d and spec.get('time') in CHECKPOINTS:
        t = spec['time']
        need = p['dailyRequiredStaff'].get(d, p['requiredStaff'])[CHECKPOINTS.index(t)]
        actual = count(p, rows, d, t)
        if actual > need:
            return dict(code=code, day=d, time=t, actual=actual, required=need)
    if code in QUALITY:
        if code in ('nightSpread', 'overtimeBalance') or (code == 'cycle' and cycle_count(p, rows)):
            return dict(code=code)
        if sid and code == 'ab':
            ab_limits(metrics(p, rows), sid)
            return dict(code=code, staff=sid)
        if sid and d and code == 'nightRest' and any(x['staff'] == sid and x['day'] == d
                                                    for x in preferences(p, rows)['unmet']):
            return dict(code=code, staff=sid, day=d)
        if sid and d and code == 'gap' and rows[sid][str(d)] == 'overtime' and (
                rows[sid][str(d-2)] if d > 2 else p['history'][sid][d+4]) == 'overtime':
            return dict(code=code, staff=sid, day=d)
    raise ValueError('表示中の表と確認項目が一致しません。')


def ab_limits(m, sid):
    group = m['abRatioBalance']['byStaff']
    days = group.get(sid, {}).get('days', 0)
    total = sum(x['days'] for x in group.values())
    early = sum(x['early'] for x in group.values())
    if not days:
        raise ValueError('日勤の回数を確認してください。')
    both = int(days >= 2 and 0 < early < total)
    return max(both, early * days // total), min(days-both, (early * days + total-1)//total)


def candidate(raw, p, before, e, original, limits, deadline):
    """勤務条件の例外は元の職員別件数を上限に、該当項目を減らす。人数不足は許さない。"""
    from .engine import solve
    code, sid, d = e['code'], e.get('staff'), e.get('day')
    n = p['days']
    old_cycles = cycle_count(p, before)
    old_misses = len(preferences(p, before)['unmet'])

    def search(model, x, excess, cycle_terms, missed, nights, scaled):
        def term(person, day, k):
            if day < 1:
                return int(p['history'][person][day+6] == k)
            return x[person, day-1, k]

        def total(person, k):
            return sum(term(person, day, k) for day in range(1, n+1))

        def spread(items, bound):
            for a, b in combinations(items, 2):
                model.add(a - b <= bound)
                model.add(b - a <= bound)

        # 不足を埋める場合は、新しい超過を許す。変化した人数は結果で報告する。
        if code not in ('coverage', 'night_coverage'):
            model.add(sum(excess) <= original['surplusTotal'] - int(code == 'surplus'))
        model.add(sum(cycle_terms) <= old_cycles - int(code == 'cycle'))
        if code == 'surplus':
            model.add(excess[(d-1)*3 + CHECKPOINTS.index(e['time'])] == 0)
        if code in QUALITY:
            model.add(sum(missed) <= old_misses - int(code == 'nightRest'))
            spread(nights, original['nightSpread'] - int(code == 'nightSpread'))
            if code == 'overtimeBalance':
                spread(scaled, original['overtimeBalance'] - 1)
                model.add(sum(total(k, 'overtime') for k in before) == original['overtimeTotal'])
            if code == 'ab':
                lo, hi = ab_limits(original, sid)
                group = original['abRatioBalance']['byStaff']
                for k in group:
                    model.add(total(k, 'early') + total(k, 'late') == group[k]['days'])
                model.add(sum(total(k, 'early') for k in group) == sum(v['early'] for v in group.values()))
                model.add_linear_constraint(total(sid, 'early'), lo, hi)
            if code == 'gap':
                model.add(term(sid, d-2, 'overtime') + term(sid, d, 'overtime') <= 1)
                model.add(total(sid, 'overtime') == 4)
            if code == 'nightRest':
                model.add(term(sid, d-2, 'night') + term(sid, d-3, 'night') >= 1)
        if code == 'consecutive':
            width = e['limit'] + int(e['plusOne']) + 1
            who = next(s for s in p['staff'] if s['id'] == sid)
            reset = ('off', 'nightOff', 'night') if who['excludeNightFromConsecutive'] else ('off', 'nightOff')
            model.add(sum(term(sid, day, k) for k in reset for day in range(d-width+1, d+1)) >= 1)
        if code in ('rest_streak', 'no_consecutive_rest'):
            length = 4 if code == 'rest_streak' else 2
            for last in range(e['end'] - e['count'] + 1, e['end']+1):
                model.add(sum(term(sid, last-j, 'off') for j in range(length)) < length)
        if code == 'isolated_work':
            day = e['workDay']
            model.add(term(sid, day-1, 'off') + term(sid, day+1, 'off')
                      <= 1 + term(sid, day, 'off') + term(sid, day, 'nightOff'))
        if code == 'day_shift_eligibility':
            model.add(term(sid, d, e['actual']) == 0)
        changes = [1 - term(k, int(day), shift) for k, row in before.items() for day, shift in row.items()]
        model.minimize(sum(changes))
        for (k, day, shift), var in x.items():
            model.add_hint(var, int(before[k][str(day+1)] == shift))
        solver = cp_model.CpSolver()
        solver.parameters.num_search_workers = 1
        solver.parameters.max_time_in_seconds = max(.001, deadline - monotonic())
        status = solver.solve(model)
        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            return {'status': solver.status_name(status)}
        return {'status': 'FOUND', 'rows': {
            k: {str(day): next(shift for shift in SHIFTS if solver.value(term(k, day, shift)))
                for day in range(1, n+1)} for k in before}}

    return solve(raw, optimize=False, seconds=max(.001, deadline - monotonic()), _deadline=deadline,
                 _repair_reference=before, _repair_policy=(limits, set()), _diagnostic=search)


def verified(raw, before, after, e, original, limits):
    p = normalize(raw)
    errors = validate(raw, after)
    if any(not is_rule_exception(p, err) for err in errors) or exception_counts(p, errors) - limits:
        return False
    code, sid, d = e['code'], e.get('staff'), e.get('day')
    if any(err['code'] == code and err.get('staff') == sid and err.get('day') == d for err in errors):
        return False
    m = metrics(p, after)
    if code not in ('coverage', 'night_coverage') and m['surplusTotal'] > original['surplusTotal']:
        return False
    if code == 'surplus':
        return m['surplusTotal'] < original['surplusTotal'] and count(p, after, d, e['time']) <= e['required']
    if code in ('nightSpread', 'overtimeBalance'):
        return m[code] < original[code] and (code != 'overtimeBalance' or m['overtimeTotal'] == original['overtimeTotal'])
    if code == 'ab':
        lo, hi = ab_limits(m, sid)
        return lo <= m['abRatioBalance']['byStaff'][sid]['early'] <= hi
    if code == 'cycle':
        return cycle_count(p, after) < cycle_count(p, before)
    if code == 'nightRest':
        return not any(v['staff'] == sid and v['day'] == d for v in preferences(p, after)['unmet'])
    if code == 'gap':
        return after[sid][str(d)] != 'overtime' or (after[sid][str(d-2)] if d > 2 else p['history'][sid][d+4]) != 'overtime'
    return True


def impact(p, before, trial, after):
    changes = [{'staff': k, 'day': int(day), 'before': old, 'after': after[k][day]}
               for k in before for day, old in before[k].items() if old != after[k][day]]
    changes.sort(key=lambda v: v['day'])
    first, last = balance(p, before), balance(trial, after)
    differences = []
    for d in sorted({c['day'] for c in changes}):
        for i, t in enumerate(CHECKPOINTS):
            old, new = count(p, before, d, t), count(trial, after, d, t)
            if old != new:
                differences.append(f'{date(p,d)}の{"朝昼夕"[i]} {old}→{new}人')
    for k, label in [('overtimeTotal', '残業合計'), ('surplusTotal', '人数超過'), ('nightSpread', '夜勤回数差'),
                     ('nightPreferenceMisses', '夜勤後にできない希望休'), ('overtimeBalance', '残業の換算後の差'),
                     ('abDeviation', 'A・B比率の偏り'), ('overtimeCrowding', '残業の集中度')]:
        if first[k] != last[k]:
            differences.append(f'{label} {first[k]}→{last[k]}')
    for sid in before:
        for shift, label in [('off', '公休'), ('night', '夜勤'), ('overtime', '残業')]:
            a, b = (list(rows[sid].values()).count(shift) for rows in (before, after))
            if a != b:
                differences.append(f'{name(sid)}の{label} {a}→{b}')
    return dict(changes=changes, effects=differences)


def quick_surplus(raw, p, rows, e, m, limits, deadline):
    # 公休を増やし、同日のAまたはBを通しにする少変更案を先に確認する。
    d = str(e['day'])
    for st in sorted(p['staff'], key=lambda s: s['type'] != 'part'):
        sid = st['id']
        if not covers(st, rows[sid][d], e['time']) or rows[sid][d] not in ('early', 'late', 'overtime', 'part'):
            continue
        edits = [(sid, 'fixedDaysOff', None)] if st['fixedDaysOff'] else []
        trial, label = change(raw, p, edits)
        q = normalize(trial)
        for k in [None] + [s['id'] for s in p['staff'] if s['canOvertime'] and rows[s['id']][d] in ('early', 'late')]:
            if monotonic() >= deadline:
                return None
            if k == sid:
                continue
            after = deepcopy(rows)
            after[sid][d] = 'off'
            if k:
                after[k][d] = 'overtime'
            if (cycle_count(q, after) <= cycle_count(p, rows)
                    and verified(trial, rows, after, e, m, limits)):
                return dict(label=label, **impact(p, rows, q, after))


def inspect_issue(payload, p, outer_deadline=None):
    started = monotonic()
    stage = payload.get('stage', 'quick')
    if stage not in ('quick', 'search', 'pairs'):
        raise ValueError('調査方法を確認してください。')
    # 端末で中止したときは次の区間を送信しない。実行中の区間も最長5秒。
    cursor = payload.get('cursor', 0)
    if type(cursor) is not int or not 0 <= cursor <= 28:
        raise ValueError('調査の続きの番号を確認してください。')
    deadline = min(outer_deadline or float('inf'), started + 5)
    raw, rows = payload['input'], payload.get('assignments')
    errors = validate(raw, rows)
    if any(err['code'] == 'structure' for err in errors):
        raise ValueError('勤務が入っている表で調べてください。')
    rows = {k: {str(d): v for d, v in row.items()} for k, row in rows.items()}
    e = check_target(payload, p, rows, errors)
    code, sid = e['code'], e.get('staff')
    m = metrics(p, rows)
    limits = exception_counts(p, errors)
    if limits[sid, code]:
        limits[sid, code] -= e.get('count', 1)
    result = dict(status='INSPECTED', notes=[], trials=[], options=[])
    if any(not is_rule_exception(p, err) and err['code'] not in ('coverage', 'night_coverage', 'sunday_limit')
           for err in errors):
        result['notes'].append('表に未解決の違反があります。表を確認してから調べてください。')
        return result
    if stage == 'quick':
        result['notes'] = facts(p, rows, e, m)
        if code == 'overtimeBalance' and not m['overtimeBalance']:
            result['done'] = True
            return result
        if code == 'surplus':
            option = quick_surplus(raw, p, rows, e, m, limits, deadline)
            if option:
                result['options'].append(option)
        proved = code == 'surplus' and e['time'] == 600 and noon_reason(p)
        result['more'] = not result['options'] or (not proved and result['options'][0]['label'] != '今の条件のまま')
        return result

    edits = list(alternative_inputs(p, rows, e))
    groups = [()] + [(x,) for x in edits[:9]] if stage == 'search' else list(combinations(edits[:8], 2))
    for i, group in enumerate(groups[cursor:], cursor):
        if monotonic() + .1 >= deadline:
            result['next'] = i
            break
        trial, label = change(raw, p, group)
        try:
            q = normalize(trial)
            attempt = candidate(trial, q, rows, e, m, limits, min(deadline, monotonic() + (5 if not group else 3)))
        except ValueError:
            result['trials'].append(dict(label=label, outcome='UNKNOWN'))
            continue
        if attempt['status'] == 'FOUND' and verified(trial, rows, attempt['rows'], e, m, limits):
            result['options'].append(dict(label=label, **impact(p, rows, q, attempt['rows'])))
            if not group or len(result['options']) >= 2:
                break
        else:
            outcome = 'INFEASIBLE' if attempt['status'] == 'INFEASIBLE' else 'UNKNOWN'
            result['trials'].append(dict(label=label, outcome=outcome))
    result['more'] = stage == 'search' and len(edits) >= 2
    return result
