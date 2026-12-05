"""完成表を壊さず、希望と別の指定を守る最小変更の候補を作る。"""
import math
import time
from copy import deepcopy
from ortools.sat.python import cp_model
from .input_data import normalize, SHIFTS
from .validator import validate
from .allocation import metrics
from .night_distribution import report as night_report
from .night_preferences import report as preference_report
from .ab_distribution import penalty as ab_penalty

POLICY = 'minimum-changes-1'


def balance(p, rows):
    m = metrics(p, rows)
    return {'overtimeTotal': m['overtimeTotal'], 'nightSpread': m['nightSpread'],
            'surplusTotal': m['surplusTotal'], 'abDeviation': m['abRatioBalance']['deviationTotal'],
            'nightGap': night_report(p, rows).get('gapExcessMax', 0),
            'nightPreferenceMisses': len(preference_report(p, rows)['unmet']),
            'abDistribution': ab_penalty(p, rows),
            'overtimeCrowding': m.get('overtimeCrowding', 0),
            'overtimeBalance': m.get('overtimeBalance', 0)}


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
        deadline = min(_deadline or float('inf'), started + seconds)
        from .engine import solve
        result = solve(raw, seconds=max(.000001, deadline - time.monotonic()), seed=seed,
                       optimize=False, _deadline=deadline, _repair_reference=before)
        result['seconds'] = round(time.monotonic() - started, 3)
        result['adjustmentPolicy'] = POLICY
        result['preservedOvertimeCounts'] = bool(p['overtimeGapTiers'])
        return result
    except (ValueError, TypeError, KeyError) as exc:
        return {'status': 'INVALID_INPUT', 'errors': [str(exc)]}


def finish_model(model, p, x, raw, before, seconds, seed, deadline):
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
        return result
    rows = {st['id']: {str(d + 1): next(k for k in SHIFTS if solver.value(x[st['id'], d, k]))
                       for d in range(p['days'])} for st in p['staff']}
    errors = validate(raw, rows)
    if errors:
        return {'status': 'VALIDATION_FAILED', 'validationErrors': errors}
    differences = [{'staff': sid, 'day': int(day), 'before': shift, 'after': rows[sid][day],
                    'specified': int(day) in p['adjustments'].get(sid, {})}
                   for sid, row in before.items() for day, shift in row.items() if shift != rows[sid][day]]
    return {**result, 'assignments': rows, 'differences': differences, 'changeCount': len(differences),
            'minimumChangesProven': status == cp_model.OPTIMAL,
            'balanceBefore': balance(p, before), 'balanceAfter': balance(p, rows)}
