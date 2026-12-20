"""勤務期間を2分割・3分割し、同じ職員・勤務の区間別回数の偏りを測る。"""
from collections import Counter
from itertools import combinations
from time import monotonic
from .search_order import ranked

WEIGHT = 100


def sections(days, parts):
    return [range(i * days // parts, (i + 1) * days // parts) for i in range(parts)]


def shift_cost(model, flags):
    days = len(flags)
    costs = []
    for parts in (2, 3):
        counts = [sum(flags[d] for d in block) for block in sections(days, parts)]
        high = model.new_int_var(0, days, '')
        low = model.new_int_var(0, days, '')
        model.add_max_equality(high, counts)
        model.add_min_equality(low, counts)
        excess = model.new_int_var(0, days, '')
        model.add_max_equality(excess, [0, high - low - 1])
        costs.append(excess)
    return sum(costs)


def build(model, days, x, staff_by_shift):
    terms = []
    for shift, staff_ids in staff_by_shift.items():
        staff_costs = []
        for sid in staff_ids:
            flags = [x[sid, d, shift] for d in range(days)]
            staff_costs.append(shift_cost(model, flags))
        if staff_costs:
            worst = model.new_int_var(0, 2 * days, '')
            model.add_max_equality(worst, staff_costs)
            terms.extend([*staff_costs, 2 * worst])
    return WEIGHT * sum(terms)


def eligible_shifts(st):
    if st['type'] != 'part':
        if st['nightShiftType'] != 'none':
            yield 'night'
        if st['canOvertime']:
            yield 'overtime'


def severe_staff(p, rows):
    """2区間・3区間のどちらかで回数差3以上。夜勤と残業で同じ人を二重に数えない。"""
    def severe(st):
        row = rows[st['id']]
        for shift in eligible_shifts(st):
            for parts in (2, 3):
                counts = [sum(row.get(str(d + 1), row.get(d + 1)) == shift for d in block)
                          for block in sections(p['days'], parts)]
                if max(counts) - min(counts) >= 3:
                    return True
        return False
    return sum(severe(st) for st in p['staff'])


def extra_misses_allowed(baseline, current):
    return 2 if baseline is not None and current is not None and current <= baseline - 2 else 1


def constrain_misses(model, p, x, misses, target_count):
    reference = p['periodPreferenceReference']
    baseline = p['periodSevereReference']
    if baseline < 2 or target_count <= reference + 1:
        model.add(misses <= reference + 1)
        return
    model.add(misses <= reference + 2)
    extra = model.new_bool_var('second_extra_miss')
    model.add(misses <= reference + 1).only_enforce_if(extra.Not())
    severe = []
    for st in p['staff']:
        shifts = tuple(eligible_shifts(st))
        if not shifts:
            continue
        flag = model.new_bool_var('')
        severe.append(flag)
        for shift in shifts:
            for parts in (2, 3):
                counts = [sum(x[st['id'], d, shift] for d in block) for block in sections(p['days'], parts)]
                for a, b in combinations(counts, 2):
                    model.add_linear_constraint(a - b, -2, 2).only_enforce_if([extra, flag.Not()])
    model.add(sum(severe) <= baseline - 2).only_enforce_if(extra)


def refine_requests(model, p, x, rows, surplus, misses, new_solver, extract, seconds):
    """各人の月間回数を保ったまま、夜勤後の希望と月内配分を一緒に探す。"""
    from ortools.sat.python import cp_model
    from .allocation import metrics
    deadline = monotonic() + seconds
    baseline = metrics(p, rows)
    local = model.clone()
    days = p['days']
    kinds = {'night': [], 'overtime': []}
    for sid, row in rows.items():
        counts = Counter(row.values())
        for kind in ('night', 'overtime', 'off'):
            local.add(sum(x[sid, day, kind] for day in range(days)) == counts[kind])
            if kind in kinds and counts[kind]:
                kinds[kind].append(sid)
    local.add(surplus <= baseline['surplusTotal'])
    # 条件付きの上限は元モデルから引き継ぐ。旧方式は1件まで。
    if p.get('periodSevereReference') is None:
        local.add(misses <= p['periodPreferenceReference'] + 1)
    cost = build(local, days, x, kinds)
    local.add(cost < WEIGHT * baseline['periodBalancePenalty'])
    # まず分散を良くし、同じ点なら夜勤明けに続く希望休を多くする。
    local.minimize(cost * (p['periodPreferenceReference'] + 3) + misses)
    remaining = deadline - monotonic()
    if remaining > 0:
        solver = new_solver(remaining)
        if solver.solve(local) in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            return extract(solver)
    return rows


def profile(p, assignments):
    costs = {'night': [], 'overtime': []}
    for st in p['staff']:
        if st['type'] == 'part':
            continue
        row = assignments[st['id']]
        for shift, eligible in [('night', st['nightShiftType'] != 'none'), ('overtime', st['canOvertime'])]:
            if not eligible:
                continue
            costs[shift].append(row_cost(p['days'], row, shift))
    people = sorted(costs['night'] + costs['overtime'], reverse=True)
    weighted = sum(people) + 2 * sum(max(values, default=0) for values in costs.values())
    return people, weighted


def row_cost(days, row, shift):
    score = 0
    for parts in (2, 3):
        counts = [sum(row[str(d + 1)] == shift for d in block) for block in sections(days, parts)]
        score += max(0, max(counts) - min(counts) - 1)
    return score


def polish(p, rows, seconds, accept):
    """同じ日付で2人の勤務を交換し、職員別の夜勤・残業・公休数を維持する。"""
    deadline = monotonic() + seconds
    staff = [st['id'] for st in p['staff'] if st['type'] != 'part']
    days = p['days']
    protected = {sid: {str(d) for field in ('requests', 'shiftRequests', 'locked', 'adjustments')
                       for d in p.get(field, {}).get(sid, ())} for sid in staff}
    while monotonic() < deadline:
        moves = []
        for first, second in combinations(staff, 2):
            a, b = rows[first], rows[second]
            for shift, length in [('night', 3), ('overtime', 1)]:
                before = sorted([row_cost(days, a, shift), row_cost(days, b, shift)], reverse=True)
                if not before[0]:
                    continue
                left = [d for d in range(1, days + 1) if a[str(d)] == shift and b[str(d)] != shift]
                right = [d for d in range(1, days + 1) if b[str(d)] == shift and a[str(d)] != shift]
                for i in left:
                    for j in right:
                        if monotonic() >= deadline:
                            return rows
                        if abs(i - j) < length:
                            continue
                        dates = [str(d) for start in (i, j) for d in range(start, min(start + length, days + 1))]
                        changed = [d for d in dates if a[d] != b[d]]
                        if any(d in protected[first] or d in protected[second]
                               or b[d] in p.get('excludedShifts', {}).get(first, {}).get(int(d), ())
                               or a[d] in p.get('excludedShifts', {}).get(second, {}).get(int(d), ())
                               for d in changed):
                            continue
                        fixed_counts = ('night', 'off', 'overtime', 'nightOff')
                        if (Counter(a[d] for d in changed if a[d] in fixed_counts)
                                != Counter(b[d] for d in changed if b[d] in fixed_counts)):
                            continue
                        ar = {**a, **{d: b[d] for d in changed}}
                        br = {**b, **{d: a[d] for d in changed}}
                        after = sorted([row_cost(days, ar, shift), row_cost(days, br, shift)], reverse=True)
                        if after < before:
                            gain = (before[0]-after[0], sum(before)-sum(after))
                            moves.append((gain, first, second, ar, br))
        for _, first, second, ar, br in ranked(moves, key=lambda v: v[0], reverse=True):
            if monotonic() >= deadline:
                return rows
            candidate = {**rows, first:ar, second:br}
            if accept(rows, candidate):
                rows = candidate
                break
        else:
            break
    return rows
