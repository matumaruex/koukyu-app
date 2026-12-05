"""勤務期間を2分割・3分割し、同じ職員・勤務の区間別回数の偏りを測る。"""
from collections import Counter
from itertools import combinations
from time import monotonic

WEIGHT = 100


def sections(days, parts):
    return [range(i * days // parts, (i + 1) * days // parts) for i in range(parts)]


def build(model, days, x, staff_by_shift):
    terms = []
    for shift, staff_ids in staff_by_shift.items():
        staff_costs = []
        for sid in staff_ids:
            costs = []
            for parts in (2, 3):
                counts = [sum(x[sid, d, shift] for d in block) for block in sections(days, parts)]
                high = model.new_int_var(0, days, '')
                low = model.new_int_var(0, days, '')
                model.add_max_equality(high, counts)
                model.add_min_equality(low, counts)
                excess = model.new_int_var(0, days, '')
                model.add_max_equality(excess, [0, high - low - 1])
                costs.append(excess)
            staff_costs.append(sum(costs))
        if staff_costs:
            worst = model.new_int_var(0, 2 * days, '')
            model.add_max_equality(worst, staff_costs)
            terms.extend([*staff_costs, 2 * worst])
    return WEIGHT * sum(terms)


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
    """同じ日付で2人の残業か夜勤の並びを交換し、各職員の月間勤務数を維持する。"""
    deadline = monotonic() + seconds
    staff = [st['id'] for st in p['staff'] if st['type'] != 'part']
    days = p['days']
    while monotonic() < deadline:
        moves = []
        for first, second in combinations(staff, 2):
            a, b = rows[first], rows[second]
            for shift, length in [('night', 3), ('overtime', 1)]:
                before = sorted([row_cost(days, a, shift), row_cost(days, b, shift)], reverse=True)
                if not before[0]:
                    continue
                left = [d for d in range(1, days + 1) if a[str(d)] == shift != b[str(d)]]
                right = [d for d in range(1, days + 1) if b[str(d)] == shift != a[str(d)]]
                for i in left:
                    for j in right:
                        if monotonic() >= deadline:
                            return rows
                        if abs(i-j) < length:
                            continue
                        dates = [str(d) for start in (i,j) for d in range(start,min(start+length,days+1))]
                        if Counter(a[d] for d in dates) != Counter(b[d] for d in dates):
                            continue
                        ar = {**a, **{d:b[d] for d in dates}}
                        br = {**b, **{d:a[d] for d in dates}}
                        after = sorted([row_cost(days, ar, shift), row_cost(days, br, shift)], reverse=True)
                        if after < before:
                            gain = (before[0]-after[0], sum(before)-sum(after))
                            moves.append((gain, first, second, ar, br))
        for _, first, second, ar, br in sorted(moves, key=lambda v:v[0], reverse=True):
            if monotonic() >= deadline:
                return rows
            candidate = {**rows, first:ar, second:br}
            if accept(rows, candidate):
                rows = candidate
                break
        else:
            break
    return rows
