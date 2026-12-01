"""勤務日・月のA/B回数・毎日の必要人数を保つ、通常作成の仕上げ。"""
from time import monotonic

from ortools.sat.python import cp_model

WINDOW = 10


def _daily(p, rows):
    for st in p['staff']:
        if st['type'] != 'part' and st['dayShiftType'] == 'both':
            sid = st['id']
            yield sid, [rows[sid][str(d)] for d in range(1, p['days'] + 1)]


def _limit(total, days):
    return (WINDOW * total + days - 1) // days


def penalty(p, rows):
    score = 0
    for _, row in _daily(p, rows):
        for shift in ('early', 'late'):
            limit = _limit(row.count(shift), len(row))
            for start in range(len(row) - WINDOW + 1):
                score += max(0, row[start:start + WINDOW].count(shift) - limit)
    return score


def polish(p, rows, seconds):
    """各10日間の集中を減らせる場合だけ入れ替え、同じ改善なら変更マスを少なくする。"""
    deadline = monotonic() + seconds
    original = penalty(p, rows)
    if not original or seconds <= 0:
        return rows
    model = cp_model.CpModel()
    daily = [[] for _ in range(p['days'])]
    variables, changes, excesses = {}, [], []
    for sid, row in _daily(p, rows):
        early = []
        for i, shift in enumerate(row):
            day = i + 1
            is_early = int(shift == 'early')
            if (shift in ('early', 'late') and day not in p['locked'].get(sid, {})
                    and day not in p['shiftRequests'].get(sid, {})):
                var = model.new_bool_var(f'{sid}_{day}_A')
                variables[sid, day] = var
                changes.append(1 - var if is_early else var)
                daily[i].append(var - is_early)
                early.append(var)
            else:
                early.append(is_early)
        model.add(sum(early) == row.count('early'))
        cap_a = _limit(row.count('early'), len(row))
        cap_b = _limit(row.count('late'), len(row))
        for start in range(len(row) - WINDOW + 1):
            window = row[start:start + WINDOW]
            total = window.count('early') + window.count('late')
            count_a = sum(early[start:start + WINDOW])
            for over in (count_a - cap_a, total - count_a - cap_b):
                excess = model.new_int_var(0, WINDOW, '')
                model.add(excess >= over)
                excesses.append(excess)
    for terms in daily:
        model.add(sum(terms) == 0)
    model.add(sum(excesses) < original)
    model.minimize(sum(excesses) * (len(changes) + 1) + sum(changes))
    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    remaining = deadline - monotonic()
    if remaining <= 0:
        return rows
    solver.parameters.max_time_in_seconds = remaining
    if solver.solve(model) not in (cp_model.FEASIBLE, cp_model.OPTIMAL):
        return rows
    improved = {sid: dict(row) for sid, row in rows.items()}
    for (sid, day), var in variables.items():
        improved[sid][str(day)] = 'early' if solver.value(var) else 'late'
    return improved
