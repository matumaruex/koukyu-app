"""同日のA・B交換で月間比率を近づけ、次に各人の回数を保って月内の集中を減らす。"""
from time import monotonic

from ortools.sat.python import cp_model
from .allocation import ab_ratio_report, early_percent
from .early_streak import EARLY_SHIFTS, three_day_limits
from .search_order import shuffled

WINDOW = 10


def _daily(p, rows):
    for st in p['staff']:
        if st['type'] != 'part' and st['dayShiftType'] == 'both':
            sid = st['id']
            yield st, [rows[sid][str(d)] for d in range(1, p['days'] + 1)]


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


def _balance_by_swaps(p, rows, deadline):
    report = ab_ratio_report(p, rows)
    target = report['targetAPercent']
    if not report['deviationTotal']:
        return rows
    choices = [[] for _ in range(p['days'])]
    calendars, counts, costs = {}, {}, {}
    restricted = set()
    for st, shifts in _daily(p, rows):
        sid = st['id']
        stats = report['byStaff'][sid]
        n = stats['days']
        if not n:
            continue
        counts[sid] = stats['early']
        costs[sid] = [abs(early_percent(a, n) - target) for a in range(n + 1)]
        calendars[sid] = p['history'][sid][-2:] + shifts + ['off', 'off']
        if st['noThreeEarly']:
            restricted.add(sid)
        for i, shift in enumerate(shifts):
            if (shift in ('early', 'late') and i + 1 not in p['locked'].get(sid, {})
                    and i + 1 not in p['shiftRequests'].get(sid, {})
                    and not {'early', 'late'}.intersection(p.get('excludedShifts', {}).get(sid, {}).get(i + 1, ()))
                    and i + 1 not in p.get('adjustments', {}).get(sid, {})):
                choices[i].append(sid)

    # 改善量が同じ場合は最初の組を採るので、日付と各日の候補を先に並べ替える。
    candidates = [(i, shuffled(choices[i])) for i in shuffled(range(p['days']))]
    improved = rows
    while monotonic() < deadline:
        best_gain, best = 0, None
        for i, staff in candidates:
            # 別々に最良の出し手・受け手を探すと、全ペアを調べず同じ最大改善が得られる。
            at = i + 2
            donor = recipient = None
            give = take = -1  # 差が広がる職員（改善量が負）は交換に含めない。
            for sid in staff:
                row, a, cost = calendars[sid], counts[sid], costs[sid]
                if row[at] == 'early':
                    delta = cost[a] - cost[a - 1]
                    if delta > give:
                        give, donor = delta, sid
                else:
                    if sid in restricted and any(row[at + x] in EARLY_SHIFTS and row[at + y] in EARLY_SHIFTS
                                                 for x, y in ((-2, -1), (-1, 1), (1, 2))):
                        continue
                    delta = cost[a] - cost[a + 1]
                    if delta > take:
                        take, recipient = delta, sid
            if donor is not None and recipient is not None and give + take > best_gain:
                best_gain, best = give + take, (i, donor, recipient)
        if best is None:
            break
        if improved is rows:
            improved = {sid: dict(row) for sid, row in rows.items()}
        i, donor, recipient = best
        counts[donor] -= 1
        counts[recipient] += 1
        calendars[donor][i + 2], calendars[recipient][i + 2] = 'late', 'early'
        improved[donor][str(i + 1)], improved[recipient][str(i + 1)] = 'late', 'early'
    return improved


def polish(p, rows, seconds):
    if seconds <= 0:
        return rows
    start = monotonic()
    deadline = start + seconds
    rows = _balance_by_swaps(p, rows, start + seconds / 3)
    original = penalty(p, rows)
    if not original or monotonic() >= deadline:
        return rows
    model = cp_model.CpModel()
    daily = [[] for _ in range(p['days'])]
    variables, changes, excesses = {}, [], []
    day_order = shuffled(range(p['days']))
    for st, row in shuffled(_daily(p, rows)):
        sid = st['id']
        early = [0] * len(row)
        for i in day_order:
            shift = row[i]
            day = i + 1
            is_early = int(shift == 'early')
            if (shift in ('early', 'late') and day not in p['locked'].get(sid, {})
                    and day not in p['shiftRequests'].get(sid, {})
                    and not {'early', 'late'}.intersection(p.get('excludedShifts', {}).get(sid, {}).get(day, ()))
                    and day not in p.get('adjustments', {}).get(sid, {})):
                var = model.new_bool_var(f'{sid}_{day}_A')
                variables[sid, day] = var
                changes.append(1 - var if is_early else var)
                daily[i].append(var - is_early)
                early[i] = var
            else:
                early[i] = is_early
        if st['noThreeEarly']:
            flags = (a + int(shift == 'overtime') for shift, a in zip(row, early))
            for constraint in three_day_limits(p['history'][sid], flags):
                model.add(constraint)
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
