"""完成表を壊さず、希望と別の指定を守る最小変更の候補を作る。"""
import math
import time
from copy import deepcopy
from collections import Counter
from ortools.sat.python import cp_model
from .input_data import normalize, SHIFTS
from .validator import validate, is_rule_exception
from .allocation import metrics
from .isolated_work import WORK_SHIFTS
from .rest_streak import LIMIT as REST_LIMIT
from .night_distribution import report as night_report
from .night_preferences import report as preference_report
from .ab_distribution import penalty as ab_penalty
from .adjustment_impact import personal_changes, refine

POLICY = 'minimum-changes-3'


def balance(p, rows, preferences=None):
    if preferences is None:
        preferences = preference_report(p, rows)
    m = metrics(p, rows)
    return {'overtimeTotal': m['overtimeTotal'], 'nightSpread': m['nightSpread'],
            'surplusTotal': m['surplusTotal'], 'abDeviation': m['abRatioBalance']['deviationTotal'],
            'nightGap': night_report(p, rows).get('gapExcessMax', 0),
            'nightPreferenceMisses': len(preferences['unmet']),
            'abDistribution': ab_penalty(p, rows),
            'overtimeCrowding': m.get('overtimeCrowding', 0),
            'overtimeBalance': m.get('overtimeBalance', 0)}


RULE_FIELDS = {
    'consecutive': ('maxConsecutive', 'allowConsecutivePlus1', 'excludeNightFromConsecutive'),
    'consecutive_plus_one': ('maxConsecutive', 'allowConsecutivePlus1', 'excludeNightFromConsecutive'),
    'day_shift_eligibility': ('dayShiftType', 'dayShiftFlexible'),
    'no_consecutive_rest': ('noConsecutiveRest',),
    'isolated_work': ('avoidIsolatedWork',),
    'rest_streak': (),
    'rest_balance': ('minConsecutiveRest',),
    'night_remainder': ('nightRemainderPriority', 'nightShiftType', 'type'),
}


def counts_as_work(st, shift):
    return shift in WORK_SHIFTS and not (shift == 'night' and st['excludeNightFromConsecutive'])


def boundary_state(p, st):
    """前期のうち、各判定に効く部分だけ。日付は連休の末日、単独出勤の中心日。"""
    sid = st['id']
    history = p['history'][sid]
    actual = sid in p['historyProvided']
    carry = 0
    for shift in reversed(history):
        if not counts_as_work(st, shift):
            break
        carry += 1
    off = actual and history[-1] == 'off'
    state = {(sid, 'consecutive', 0): carry,
             (sid, 'no_consecutive_rest', 1): off,
             (sid, 'isolated_work', 0): actual and history[-2] == 'off' and history[-1] in WORK_SHIFTS,
             (sid, 'isolated_work', 1): off}
    for end in range(1, REST_LIMIT + 1):
        state[sid, 'rest_streak', end] = actual and all(
            shift == 'off' for shift in history[-(REST_LIMIT + 1 - end):])
    return state


def affected_count(error, changed):
    """検査結果にまとめられた複数日のうち、前期の変更が効く件数。"""
    sid, code = error.get('staff'), error['code']
    if code == 'consecutive':
        return int((sid, code, 0) in changed and error['actual'] > error['day'])
    if code == 'isolated_work':
        return int((sid, code, error['workDay']) in changed)
    if code in ('no_consecutive_rest', 'rest_streak'):
        return sum((sid, code, day) in changed
                   for day in range(error['end'] - error['count'] + 1, error['end'] + 1))
    return 0


def exception_counts(p, errors, changed=()):
    counts = Counter()
    for error in errors:
        if is_rule_exception(p, error):
            counts[error.get('staff'), error['code']] += error.get('count', 1) - affected_count(error, changed)
    return counts


def transferable_counts(p, errors, before, changed):
    counts = exception_counts(p, errors, changed)
    for st in p['staff']:
        sid = st['id']
        if (sid, 'consecutive', 0) not in changed or not counts[sid, 'consecutive_plus_one']:
            continue
        # ＋1は今期中に上限＋1日に達した回数を月単位で集計する。前期をまたぐ分だけ外す。
        carry = boundary_state(p, st)[sid, 'consecutive', 0]
        day = (st['maxConsecutive'] or 3) + 1 - carry
        if carry and day > 0 and all(counts_as_work(st, before[sid][str(d)]) for d in range(1, day + 1)):
            counts[sid, 'consecutive_plus_one'] -= 1
    return counts


def repair_policy(previous, raw, before):
    if not isinstance(previous, dict):
        return Counter(), set()
    try:
        old = normalize(previous)
    except (ValueError, TypeError, KeyError):
        return Counter(), set()
    new = normalize(raw)
    old_staff = {st['id']: st for st in old['staff']}
    new_staff = {st['id']: st for st in new['staff']}
    if old_staff.keys() != new_staff.keys() or old['start'] != new['start']:
        return Counter(), set()
    changed = set()
    for sid in new_staff:
        prior = boundary_state(old, old_staff[sid])
        current = boundary_state(new, new_staff[sid])
        changed.update(key for key in prior if prior[key] != current[key])
    available = (transferable_counts(old, validate(previous, before), before, changed)
                 & transferable_counts(new, validate(raw, before), before, changed))
    for sid, code in list(available):
        shared = code in ('rest_balance', 'night_remainder')
        fields = RULE_FIELDS[code]
        if any(old_staff[i][k] != new_staff[i][k] for i in (new_staff if shared else [sid]) for k in fields):
            del available[sid, code]
        elif (code == 'rest_streak' and old['maxConsecutiveOff'] != new['maxConsecutiveOff']
              or code == 'rest_balance' and (old['restCountBalance'] != new['restCountBalance']
                                              or old['fairnessExcludedStaff'] != new['fairnessExcludedStaff'])):
            del available[sid, code]
    return available, changed


def adjust(payload, *, _deadline=None):
    started = time.monotonic()
    try:
        seconds = payload.get('seconds', 15)
        seed = payload.get('seed', 1)
        if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0 < seconds <= 60:
            raise ValueError('調整の計算時間は60秒以内で指定してください。')
        if type(seed) is not int or not 1 <= seed <= 1000:
            raise ValueError('探し方の番号を確認してください。')
        raw = deepcopy(payload['input'])
        p = normalize(raw)
        if len(p['staff']) > 40:
            raise ValueError('職員は40人以内にしてください。')
        before = payload.get('baseAssignments')
        errors = validate(raw, before)
        if any(e['code'] == 'structure' for e in errors):
            raise ValueError('調整元の表に未入力や不明な勤務があります。')
        before = {sid: {str(d): v for d, v in row.items()} for sid, row in before.items()}
        # 指定は今回の一覧で置き換える。本来の希望・固定マスは触らない。
        raw['adjustments'] = deepcopy(payload.get('adjustments', {}))
        p = normalize(raw)
        conflicts = []
        for sid, row in p['adjustments'].items():
            for day, shift in row.items():
                if ((day in p['requests'].get(sid, []) and shift != 'off')
                        or shift in p['excludedShifts'].get(sid, {}).get(day, ())
                        or p['shiftRequests'].get(sid, {}).get(day, shift) != shift
                        or p['locked'].get(sid, {}).get(day, shift) != shift):
                    conflicts.append({'staff': sid, 'day': day})
        if conflicts:
            return {'status': 'CONFLICT', 'conflicts': conflicts,
                    'errors': ['本来の希望または固定勤務と調整指定が重なっています。希望は変更していません。']}
        # 通常の追加改善と同じく、残業間隔の段階で決まった各人の回数を維持する。
        if p['overtimeGapTiers']:
            raw['plannedOvertime'] = {
                st['id']: st['overtimeExact'] if st.get('overtimeExact') is not None else
                list(before[st['id']].values()).count('overtime')
                for st in p['staff'] if st['type'] != 'part' and st['canOvertime']}
        policy = repair_policy(payload.get('previousInput'), raw, before)
        deadline = min(_deadline or float('inf'), started + seconds)
        from .engine import solve
        result = solve(raw, seconds=max(.000001, deadline - time.monotonic()), seed=seed,
                       optimize=False, _deadline=deadline, _repair_reference=before, _repair_policy=policy)
        if result.get('assignments'):
            # 最少マス数が同じ交換だけを本案にする。別案の許可は今回の操作に限る。
            first = result['assignments']
            result['personalChanges'] = personal_changes(p, before, first)
            if result['minimumChangesProven'] and result['changeCount'] and not result['retainedExceptions']:
                best, wider = refine(raw, normalize(raw), before, first, deadline, payload.get('allowWider') is True)
                if best is not first:
                    result.update(candidate_details(p, before, best))
                    result['personalChanges'] = personal_changes(p, before, best)
                if wider is not None:
                    result['alternative'] = {
                        **result, **candidate_details(p, before, wider),
                        'status': 'FEASIBLE', 'minimumChangesProven': False,
                        'personalChanges': personal_changes(p, before, wider),
                        'vsMinimum': personal_changes(p, best, wider)}
        elapsed = round(time.monotonic() - started, 3)
        for item in (result, result.get('alternative')):
            if item is not None:
                item.update(seconds=elapsed, adjustmentPolicy=POLICY, preservedOvertimeCounts=bool(p['overtimeGapTiers']))
        return result
    except (ValueError, TypeError, KeyError) as exc:
        return {'status': 'INVALID_INPUT', 'errors': [str(exc)]}


def finish_model(model, p, x, raw, before, seconds, seed, deadline, limits, labels, changed):
    change_count = sum(1 - x[sid, int(day) - 1, shift]
                       for sid, row in before.items() for day, shift in row.items())
    model.minimize(change_count)
    for (sid, day, shift), variable in x.items():
        model.add_hint(variable, int(before[sid][str(day + 1)] == shift))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max(.000001, min(seconds, (deadline or float('inf')) - time.monotonic()))
    solver.parameters.random_seed = seed
    # 厳密条件の仮定を保持し、最少の証明と時間切れを区別する。
    solver.parameters.num_search_workers = 1
    status = solver.solve(model)
    result = {'status': solver.status_name(status), 'boundaryComplete': p['boundaryComplete'],
              'historyVerification': p['historyVerification']}
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        if status == cp_model.INFEASIBLE:
            core = solver.sufficient_assumptions_for_infeasibility()
            remaining = deadline - time.monotonic() if deadline else 0
            if remaining > .05:
                model.clear_objective()
                model.clear_hints()
                solver.parameters.max_time_in_seconds = min(3, remaining)
                if solver.solve(model) == cp_model.INFEASIBLE:
                    core = solver.sufficient_assumptions_for_infeasibility()
            result['conflictGroups'] = [labels[i] for i in core if i in labels]
        return result
    rows = {st['id']: {str(d + 1): next(k for k in SHIFTS if solver.value(x[st['id'], d, k]))
                       for d in range(p['days'])} for st in p['staff']}
    errors = validate(raw, rows)
    if (any(not is_rule_exception(p, e) for e in errors)
            or any(affected_count(e, changed) for e in errors)
            or exception_counts(p, errors) - limits):
        return {'status': 'VALIDATION_FAILED', 'validationErrors': errors}
    return {**result, **candidate_details(p, before, rows), 'minimumChangesProven': status == cp_model.OPTIMAL,
            'retainedExceptions': errors, 'balanceBefore': balance(p, before)}


def candidate_details(p, before, rows):
    differences = [{'staff': sid, 'day': int(day), 'before': shift, 'after': rows[sid][day],
                    'specified': int(day) in p['adjustments'].get(sid, {})}
                   for sid, row in before.items() for day, shift in row.items() if shift != rows[sid][day]]
    # 検査済みの候補から明細と比較用件数を同時に求める。証明の対象は変更マス数だけ。
    preferences = preference_report(p, rows)
    return {'assignments': rows, 'differences': differences, 'changeCount': len(differences),
            'nightRestPreferences': preferences,
            'balanceAfter': balance(p, rows, preferences)}
