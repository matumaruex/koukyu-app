"""未配布の初案だけ、同じ配分条件の人で仮回数を交換し不足を解消する。"""
import time
from .input_data import overtime_profile
from .search_order import ranked
from .validator import fixed_overtime_gaps, validate


def alternatives(p, planned, errors):
    days = {e['day'] for e in errors if e['code'] == 'coverage'}
    if not days:
        return []
    # 期全体の担当条件と比例換算が同じ人の間でのみ交換。
    # 日別の勤務可否は異なってよいが、指定や希望は一切外さない。
    staff = {s['id']: s for s in p['staff'] if s['id'] in planned and s.get('overtimeExact') is None}
    profiles = {sid: (overtime_profile(p, s), s['overtimePreference'], s['nightShiftType'],
                      s['dayShiftType'], s['fixedDaysOff']) for sid, s in staff.items()}
    fixed = {sid: {d for key in ('locked', 'shiftRequests', 'adjustments')
                   for d, shift in p[key].get(sid, {}).items() if shift == 'overtime'} for sid in staff}
    pairs = []
    for low in staff:
        if not any(day not in p['requests'].get(low, []) and
                   'overtime' not in p['excludedShifts'].get(low, {}).get(day, []) and
                   all(day not in p[key].get(low, {}) for key in ('locked', 'shiftRequests', 'adjustments'))
                   for day in days):
            continue
        for high in staff:
            if (planned[low] >= planned[high] or profiles[low] != profiles[high]
                    or planned[low] < len(fixed[high])
                    or (planned[low] < 4 and fixed_overtime_gaps(p, high))):
                continue
            # 中1日の可否が変わる組を優先。同じなら移る回数の少ない順。
            pairs.append((low, high))
    return ranked(pairs, key=lambda pair: (not (planned[pair[0]] < 4 <= planned[pair[1]]),
                                           planned[pair[1]] - planned[pair[0]]))[:2]


def acceptable(raw, draft, candidate):
    if candidate.get('status') not in ('FEASIBLE', 'OPTIMAL') or validate(raw, candidate.get('assignments')):
        return False
    before, after = draft['allocation'], candidate['allocation']
    return (all(after[k] == before[k] for k in ('overtimeTotal', 'overtimeBalance', 'overtimeSpread'))
            and all(after[k] <= before[k] for k in ('surplusTotal', 'nightSpread', 'extraOffSpread'))
            and after['commonExtraDaysOff'] >= before['commonExtraDaysOff']
            and candidate.get('overtimeCycleExcess', 0) <= draft.get('overtimeCycleExcess', 0)
            and len(candidate['nightRestPreferences']['unmet']) <= len(draft['nightRestPreferences']['unmet']))


def previous_pairs(p, rows, sid):
    # 今期内と前期末→今期初回の組。再開・追加改善後の組数は最終表から表示時に数える。
    shifts = p['history'][sid][-2:] + [rows[sid][str(day)] for day in range(1, p['days'] + 1)]
    return sum(a == b == 'overtime' for a, b in zip(shifts, shifts[2:]))


def retry(p, raw, draft, deadline, solve_plan):
    planned = raw['plannedOvertime']
    pairs = alternatives(p, planned, draft['validationErrors'])
    for index, (low, high) in enumerate(pairs):
        remaining = deadline - time.monotonic()
        if remaining < .8:
            break
        # 短い予算では一組に集中。失敗時に元の探索を続けられるよう、一組最大8秒。
        budget = min(8, remaining / (len(pairs) - index) if remaining >= 5 else remaining)
        other = dict(planned)
        other[low], other[high] = planned[high], planned[low]
        trial = dict(raw, plannedOvertime=other)
        candidate = solve_plan(trial, budget)
        if acceptable(trial, draft, candidate):
            pairs_before = {sid: previous_pairs(p, draft['assignments'], sid) for sid in planned}
            candidate['overtimeRetry'] = {
                'attempts': index + 1, 'accepted': True,
                'changes': [{'staff': sid, 'before': planned[sid], 'after': other[sid],
                             'beforePairs': pairs_before[sid]} for sid in (low, high)],
                'otherPairs': [{'staff': sid, 'beforePairs': count} for sid, count in pairs_before.items()
                               if sid not in (low, high)]}
            return candidate, other
        draft['overtimeRetry'] = {'attempts': index + 1, 'accepted': False}
    return draft, planned
