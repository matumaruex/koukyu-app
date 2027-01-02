"""職員別の近接残業を、負担が大きい順に減らす仕上げ。"""
from collections import Counter, defaultdict
from itertools import combinations
from time import monotonic

from ortools.sat.python import cp_model
from . import period_balance
from .early_streak import EARLY_SHIFTS, three_day_limits
from .search_order import shuffled

from .overtime_cycles import carry_in
from .overtime_distribution import WINDOWS


def burden(dates):
    """中1日の組と、直近7日で3回目以降になった残業日を各1件と数える。"""
    pairs = sum(b - a == 2 for a, b in zip(dates, dates[1:]))
    triples = sum(c - a < 7 for a, c in zip(dates, dates[2:]))
    return pairs + triples


def gap_terms(model, history, flags, count, require):
    """前期の末尾4日をつなぎ、今期に終わる中1日の組だけを数える。"""
    extended = [int(s == 'overtime') for s in history[-4:]] + list(flags)
    close_pairs = []
    for i in range(4, len(extended)):
        pair = extended[i] + extended[i - 2]
        require(pair + extended[i - 4] <= 2, 'chain', '中1日の残業3連続は禁止')
        if count is not None and count <= 3:
            require(pair <= 1, 'gap', '月3回以下の残業は中2日以上')
        else:
            close = model.new_bool_var('')
            model.add_max_equality(close, [0, pair - 1])
            close_pairs.append(close)
    if count is None:
        # 中1日が1組でもあれば、今期の残業が4回以上になる配分だけを許す。
        any_close = model.new_bool_var('')
        model.add_max_equality(any_close, close_pairs)
        require(sum(flags) >= 4 * any_close, 'gap', '月3回以下の残業は中2日以上')
    return close_pairs


def profile(p, rows):
    values = []
    for st in p['staff']:
        if st['type'] != 'part' and st['canOvertime']:
            row = rows[st['id']]
            values.append(burden([d for d in range(1, p['days'] + 1) if row[str(d)] == 'overtime']))
    return sorted(values, reverse=True)


def _sections(days, count):
    return [slice(i * days // count, (i + 1) * days // count) for i in range(count)]


def _offset_sections(days, count):
    # 半区間ずらして境界をまたぐ集中も拾う。期首と期末はつなげない。
    cuts = [0, *((2 * i + 1) * days // (2 * count) for i in range(count)), days]
    return [slice(a, b) for a, b in zip(cuts, cuts[1:])]


def placement_cost(model, days, shifts, totals):
    """主探索では月の回数も変わるため、実際の回数に対応する区間の超過だけを評価する。"""
    costs = []
    for sid, total in totals.items():
        flags = [shifts[sid, d, 'overtime'] for d in range(days)]
        by_count = [0, 0]
        for count in (2, 3, 4):
            excesses = []
            for part in _sections(days, count) + _offset_sections(days, count):
                excess = model.new_int_var(0, part.stop - part.start - 1, '')
                model.add_max_equality(excess, [0, sum(flags[part]) - 1])
                excesses.append(excess)
            cost = model.new_int_var(0, 2 * (days - 1), '')
            model.add(cost == sum(excesses))
            by_count.append(cost)
        # 2組の区切りそれぞれで最大「月4回−1」の超過。
        active = model.new_int_var(0, 6, '')
        model.add_element(total, [*by_count, 0, 0], active)
        costs.append(active)
    return sum(costs)


def _close_pairs(dates, days, count):
    """期間日数÷回数を四捨五入した目安より近い組について、不足日数の二乗を返す。"""
    target = (days + count // 2) // count
    for a, b in combinations(dates, 2):
        deficit = target - (b - a)
        if deficit > 0:
            yield a, b, deficit ** 2


def _crowding_bound(p):
    # 1人につき最大6組（4回から2回を選ぶ）、各組の不足は半月以内。
    return len(p['staff']) * 6 * ((p['days'] + 1) // 2) ** 2


def _span_target(days, count):
    return ((days + count // 2) // count) * (count - 1)


def low_count_totals(p, rows):
    worst_span = crowding = empty = offset = 0
    for st in p['staff']:
        if st['type'] == 'part' or not st['canOvertime']:
            continue
        row = rows[st['id']]
        days = p['days']
        flags = [row[str(d)] == 'overtime' for d in range(1, days + 1)]
        dates = [i for i, on in enumerate(flags) if on]
        count = len(dates)
        if 2 <= count <= 4:
            worst_span = max(worst_span, _span_target(days, count) - (dates[-1] - dates[0]))
            crowding += sum(cost for _, _, cost in _close_pairs(dates, days, count))
            empty += sum(not any(flags[part]) for part in _sections(days, count))
            offset += sum(max(0, sum(flags[part]) - 1) for part in _offset_sections(days, count))
    return worst_span, crowding, empty, offset


def _concentration_terms(model, flags, count):
    days = len(flags)
    crowding = []
    # 休み・夜勤など、今回の仕上げで残業にできない日は除く。
    available = [i for i, flag in enumerate(flags) if not isinstance(flag, int) or flag]
    for a, b, cost in _close_pairs(available, days, count):
        if isinstance(flags[a], int):
            both = flags[b]
        elif isinstance(flags[b], int):
            both = flags[a]
        else:
            both = model.new_bool_var('')
            model.add_min_equality(both, [flags[a], flags[b]])
        crowding.append(cost * both)
    first = model.new_int_var(0, days - 1, '')
    last = model.new_int_var(0, days - 1, '')
    model.add_min_equality(first, [i + days * (1 - flags[i]) for i in available])
    model.add_max_equality(last, [i * flags[i] for i in available])
    span = model.new_int_var(0, days, '')
    model.add_max_equality(span, [0, _span_target(days, count) - (last - first)])
    return span, crowding


def _section_terms(model, flags, count):
    days = len(flags)
    empty = []
    for part in _sections(days, count):
        missing = model.new_bool_var('')
        model.add_max_equality(missing, [0, 1 - sum(flags[part])])
        empty.append(missing)
    offset = []
    for part in _offset_sections(days, count):
        excess = model.new_int_var(0, count - 1, '')
        model.add_max_equality(excess, [0, sum(flags[part]) - 1])
        offset.append(excess)
    return empty, offset


def refine_placement(model, p, shifts, rows, new_solver, extract, seconds):
    """元の勤務モデルで各人の残業・公休・夜勤回数を保って配置を探す。"""
    old_span, original, _, _ = low_count_totals(p, rows)
    period_cost = period_balance.profile(p, rows)[1] if p.get('periodBalance') else 0
    if not (period_cost or old_span or original):
        return rows
    deadline = monotonic() + seconds
    local = model.clone()
    local.clear_hints()
    costs, spans = [], []
    from .allocation import covers, CHECKPOINTS
    daily = defaultdict(list)
    changes = []
    baseline = profile(p, rows)
    burden_scores = []
    for st in p['staff']:
        sid = st['id']
        row = [rows[sid][str(i + 1)] for i in range(p['days'])]
        counts = Counter(row)
        flags = []
        monthly = defaultdict(list)
        for i, shift in enumerate(row):
            flags.append(shifts[sid, i, 'overtime'] if counts['overtime'] else 0)
            changes.append(1 - shifts[sid, i, shift])
            for kind in ('off', 'part', 'early', 'late', 'night', 'nightOff', 'overtime'):
                var = shifts[sid, i, kind]
                local.add_hint(var, int(kind == shift))
                monthly[kind].append(var)
                for t in CHECKPOINTS:
                    if not period_cost and covers(st, kind, t):
                        daily[i, t].append(var - int(kind == shift))
        for kind, terms in monthly.items():
            if kind not in ('early', 'late'):
                local.add(sum(terms) == counts[kind])
        if counts['overtime'] and not period_cost:
            burden_scores.append(_burden_expr(local, flags, baseline[0]))
        if not period_cost and 2 <= counts['overtime'] <= 4:
            span, terms = _concentration_terms(local, flags, counts['overtime'])
            spans.append(span)
            costs.extend(terms)
    for terms in daily.values():
        local.add(sum(terms) == 0)
    # 中1日・7日間の近接負担を、どの順位でも元の表より大きくしない。
    for level in range(1, (max(baseline, default=0) if not period_cost else 0) + 1):
        above = []
        for score in burden_scores:
            flag = local.new_bool_var('')
            local.add(score >= level).only_enforce_if(flag)
            local.add(score < level).only_enforce_if(flag.Not())
            above.append(flag)
        local.add(sum(above) <= sum(s >= level for s in baseline))
    if period_cost:
        by_shift = {kind: [sid for sid, row in rows.items() if kind in row.values()]
                    for kind in ('night', 'overtime')}
        objective = period_balance.build(local, p['days'], shifts, by_shift)
        local.add(objective < period_balance.WEIGHT * period_cost)
    else:
        worst_span = local.new_int_var(0, p['days'], '')
        local.add_max_equality(worst_span, [0, *spans])
        unit = _crowding_bound(p) + 1
        objective = worst_span * unit + sum(costs)
        local.add(objective < old_span * unit + original)
    local.minimize(objective * (len(changes) + 1) + sum(changes))
    remaining = deadline - monotonic()
    if remaining <= 0:
        return rows
    solver = new_solver(remaining)
    if solver.solve(local) in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return extract(solver)
    return rows


def _cycle_limits(model, p, sid, row, flags):
    previous = int(p['history'][sid][-1] == 'overtime')
    carried = carry_in(p, sid)
    original = carried
    cycle = [carried]
    for shift, flag in zip([*row, 'off'], [*flags, 0]):
        model.add(previous + flag <= 1)
        previous = flag
        if shift in ('off', 'nightOff'):
            if p['overtimeCycleLimit']:
                if original > 1:
                    model.add(sum(cycle) == original)
                else:
                    model.add(sum(cycle) <= 1)
            cycle, original = [], 0
        else:
            cycle.append(flag)
            original += int(shift == 'overtime')


def _burden_expr(model, flags, maximum):
    events = []
    for i in range(2, len(flags)):
        pair = model.new_bool_var('')
        model.add_min_equality(pair, [flags[i], flags[i - 2]])
        events.append(pair)
        if i >= 4:
            prior = sum(flags[max(0, i - 6):i])
            multiple = model.new_bool_var('')
            model.add(prior >= 2).only_enforce_if(multiple)
            model.add(prior <= 1).only_enforce_if(multiple.Not())
            third = model.new_bool_var('')
            model.add_min_equality(third, [flags[i], multiple])
            events.append(third)
    score = model.new_int_var(0, maximum, '')
    model.add(score == sum(events))
    return score


def polish(p, rows, seconds):
    """勤務日、日別の勤務人数と各人の月間回数を固定した小さなモデル。"""
    deadline = monotonic() + seconds
    baseline = profile(p, rows)
    if seconds <= 0 or not baseline:
        return rows
    model = cp_model.CpModel()
    daily, choices = defaultdict(list), {}
    changes, severity, rolling = [], [], []
    old_rolling = 0
    four_pairs, old_four = [], 0
    period_costs, old_costs = [], []
    spans, crowding, empty_sections, offset_sections = [], [], [], []
    old_span, old_crowding, old_empty, old_offset = low_count_totals(p, rows)
    # 負担が t 件以上の人数を桁ごとに格納する。上位の1人を下位の合計で逆転できない。
    base = len(baseline) + 1
    maximum = baseline[0]
    original_score = sum(base ** level for value in baseline for level in range(value))
    day_order = shuffled(range(1, p['days'] + 1))
    for st in shuffled(p['staff']):
        if st['type'] == 'part' or not st['canOvertime']:
            continue
        sid = st['id']
        row = [rows[sid][str(i)] for i in range(1, p['days'] + 1)]
        counts = Counter(row)
        if not counts['overtime']:
            continue
        allowed = [s for s in ('early', 'late', 'overtime') if counts[s]
                   and (s == 'overtime' or st['dayShiftType'] in ('both', s))]
        monthly = defaultdict(list)
        flags = [0] * len(row)
        for i in day_order:
            shift = row[i - 1]
            flag = int(shift == 'overtime')
            if (shift in allowed and len(allowed) > 1 and i not in p['locked'].get(sid, {})
                    and i not in p['shiftRequests'].get(sid, {})
                    and i not in p.get('adjustments', {}).get(sid, {})):
                cell = {s: model.new_bool_var('') for s in allowed}
                choices[sid, i] = cell
                for excluded in p.get('excludedShifts', {}).get(sid, {}).get(i, ()):
                    if excluded in cell:
                        model.add(cell[excluded] == 0)
                model.add_exactly_one(cell.values())
                changes.append(1 - cell[shift])
                for s, var in cell.items():
                    delta = var - int(shift == s)
                    daily[i, s].append(delta)
                    monthly[s].append(delta)
                    model.add_hint(var, int(shift == s))
                flag = cell['overtime']
            flags[i - 1] = flag
        if st['noThreeEarly']:
            flags_a = (sum(choices[sid, day].get(s, 0) for s in EARLY_SHIFTS)
                       if (sid, day) in choices else int(shift in EARLY_SHIFTS)
                       for day, shift in enumerate(row, 1))
            for constraint in three_day_limits(p['history'][sid], flags_a):
                model.add(constraint)
        for terms in monthly.values():
            model.add(sum(terms) == 0)
        _cycle_limits(model, p, sid, row, flags)
        if p.get('overtimeGapTiers'):
            history = p['history'][sid]
            pairs = gap_terms(model, history, flags, counts['overtime'], lambda expr, *_: model.add(expr))
            if counts['overtime'] == 4:
                four_pairs.extend(pairs)
                shifts = history[-4:] + row
                old_four += sum(shifts[i] == shifts[i-2] == 'overtime' for i in range(4, len(shifts)))
        if p.get('periodBalance'):
            period_costs.append(period_balance.shift_cost(model, flags))
            old_costs.append(period_balance.row_cost(p['days'], rows[sid], 'overtime'))
        score = _burden_expr(model, flags, maximum)
        for level in range(maximum):
            above = model.new_bool_var('')
            model.add(score > level).only_enforce_if(above)
            model.add(score <= level).only_enforce_if(above.Not())
            severity.append(above * base ** level)
        if 2 <= counts['overtime'] <= 4:
            span, costs = _concentration_terms(model, flags, counts['overtime'])
            empty, offset = _section_terms(model, flags, counts['overtime'])
            spans.append(span)
            crowding.extend(costs)
            empty_sections.extend(empty)
            offset_sections.extend(offset)
        if p['overtimeDistribution']:
            for length in WINDOWS:
                cap = (counts['overtime'] * length + len(row) - 1) // len(row)
                for start in range(len(row) - length + 1):
                    excess = model.new_int_var(0, length, '')
                    model.add_max_equality(excess, [0, sum(flags[start:start + length]) - cap])
                    rolling.append(excess)
                    old_rolling += max(0, row[start:start + length].count('overtime') - cap)
    old_period = 2 * max(old_costs, default=0) + sum(old_costs)
    if not changes or not (old_period or old_four or original_score or old_span or old_crowding or old_empty or old_offset or old_rolling):
        return rows
    for terms in daily.values():
        model.add(sum(terms) == 0)
    rolling_bound = len(rolling) * max(WINDOWS)
    severity, rolling = sum(severity), sum(rolling)
    worst_span = model.new_int_var(0, p['days'], '')
    model.add_max_equality(worst_span, [0, *spans])
    period = 0
    if period_costs:
        worst = model.new_int_var(0, 2 * p['days'], '')
        model.add_max_equality(worst, period_costs)
        period = 2 * worst + sum(period_costs)
    best, best_key = rows, (old_four, old_period, old_span, old_crowding, original_score, old_empty, old_offset, old_rolling, 0)
    # 目的を分けて、40人でも重みを掛け合わせた整数が大きくなり過ぎないようにする。
    unit = _crowding_bound(p) + 1
    concentration = worst_span * unit + sum(crowding)
    detail = sum(empty_sections) * (3 * len(offset_sections) + 1) + sum(offset_sections)
    detail = (detail * (rolling_bound + 1) + rolling) * (len(changes) + 1) + sum(changes)
    stages = []
    if old_four:
        stages.append(('four_pairs', sum(four_pairs)))
    if old_period:
        stages.append(('period', period))
    if spans and (old_span or old_crowding):
        stages.append(('concentration', concentration))
    if original_score:
        stages.append(('severity', severity))
    stages.append(('detail', detail))
    for stage, objective in stages:
        remaining = deadline - monotonic()
        if remaining <= 0:
            break
        model.add(sum(four_pairs) <= best_key[0])
        if stage != 'four_pairs':
            model.add(period <= best_key[1])
        if stage not in ('four_pairs', 'period'):
            model.add(severity <= best_key[4])
            model.add(concentration <= best_key[2] * unit + best_key[3])
        model.minimize(objective)
        solver = cp_model.CpSolver()
        solver.parameters.num_search_workers = 1
        solver.parameters.max_time_in_seconds = remaining * (1 if stage == 'detail' else 0.6)
        if solver.solve(model) not in (cp_model.FEASIBLE, cp_model.OPTIMAL):
            continue
        key = (solver.value(sum(four_pairs)), solver.value(period), solver.value(worst_span), solver.value(sum(crowding)), solver.value(severity), solver.value(sum(empty_sections)),
               solver.value(sum(offset_sections)), solver.value(rolling), solver.value(sum(changes)))
        if key < best_key:
            best_key = key
            best = {sid: dict(row) for sid, row in rows.items()}
            for (sid, day), cell in choices.items():
                best[sid][str(day)] = next(s for s, var in cell.items() if solver.value(var))
    return best
