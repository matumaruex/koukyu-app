"""職員別の近接残業を、負担が大きい順に減らす仕上げ。"""
from collections import Counter, defaultdict
from itertools import combinations
from time import monotonic

from ortools.sat.python import cp_model

from .overtime_cycles import carry_in
from .overtime_distribution import WINDOWS


def burden(dates):
    """中1日の組と、直近7日で3回目以降になった残業日を各1件と数える。"""
    pairs = sum(b - a == 2 for a, b in zip(dates, dates[1:]))
    triples = sum(c - a < 7 for a, c in zip(dates, dates[2:]))
    return pairs + triples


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


def low_count_totals(p, rows):
    crowding = empty = offset = 0
    for st in p['staff']:
        if st['type'] == 'part' or not st['canOvertime']:
            continue
        row = rows[st['id']]
        days = p['days']
        flags = [row[str(d)] == 'overtime' for d in range(1, days + 1)]
        dates = [i for i, on in enumerate(flags) if on]
        count = len(dates)
        if 2 <= count <= 4:
            crowding += sum(cost for _, _, cost in _close_pairs(dates, days, count))
            empty += sum(not any(flags[part]) for part in _sections(days, count))
            offset += sum(max(0, sum(flags[part]) - 1) for part in _offset_sections(days, count))
    return crowding, empty, offset


def _low_count_terms(model, flags, count):
    days = len(flags)
    crowding, empty = [], []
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
    for part in _sections(days, count):
        missing = model.new_bool_var('')
        model.add_max_equality(missing, [0, 1 - sum(flags[part])])
        empty.append(missing)
    offset = []
    for part in _offset_sections(days, count):
        excess = model.new_int_var(0, count - 1, '')
        model.add_max_equality(excess, [0, sum(flags[part]) - 1])
        offset.append(excess)
    return crowding, empty, offset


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
    crowding, empty_sections, offset_sections = [], [], []
    old_crowding, old_empty, old_offset = low_count_totals(p, rows)
    # 負担が t 件以上の人数を桁ごとに格納する。上位の1人を下位の合計で逆転できない。
    base = len(baseline) + 1
    maximum = baseline[0]
    original_score = sum(base ** level for value in baseline for level in range(value))
    for st in p['staff']:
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
        flags = []
        for i, shift in enumerate(row, 1):
            flag = int(shift == 'overtime')
            if (shift in allowed and len(allowed) > 1 and i not in p['locked'].get(sid, {})
                    and i not in p['shiftRequests'].get(sid, {})):
                cell = {s: model.new_bool_var('') for s in allowed}
                choices[sid, i] = cell
                model.add_exactly_one(cell.values())
                changes.append(1 - cell[shift])
                for s, var in cell.items():
                    delta = var - int(shift == s)
                    daily[i, s].append(delta)
                    monthly[s].append(delta)
                    model.add_hint(var, int(shift == s))
                flag = cell['overtime']
            flags.append(flag)
        for terms in monthly.values():
            model.add(sum(terms) == 0)
        _cycle_limits(model, p, sid, row, flags)
        score = _burden_expr(model, flags, maximum)
        for level in range(maximum):
            above = model.new_bool_var('')
            model.add(score > level).only_enforce_if(above)
            model.add(score <= level).only_enforce_if(above.Not())
            severity.append(above * base ** level)
        if 2 <= counts['overtime'] <= 4:
            costs, empty, offset = _low_count_terms(model, flags, counts['overtime'])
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
    if not changes or not (original_score or old_crowding or old_empty or old_offset or old_rolling):
        return rows
    for terms in daily.values():
        model.add(sum(terms) == 0)
    rolling_bound = len(rolling) * max(WINDOWS)
    severity, rolling = sum(severity), sum(rolling)
    best, best_key = rows, (original_score, old_crowding, old_empty, old_offset, old_rolling, 0)
    # 近い残業の組、空の区間、移動窓、変更マスの順に改善する。
    detail = sum(crowding) * (len(empty_sections) + 1) + sum(empty_sections)
    detail = detail * (3 * len(offset_sections) + 1) + sum(offset_sections)
    detail = detail * (rolling_bound + 1) + rolling
    detail = detail * (len(changes) + 1) + sum(changes)
    # 二段に分け、大人数でも桁数の大きい評価値に別の重みを掛けない。
    for first in ([True, False] if original_score else [False]):
        remaining = deadline - monotonic()
        if remaining <= 0:
            break
        model.add(severity <= best_key[0])
        model.minimize(severity if first else detail)
        solver = cp_model.CpSolver()
        solver.parameters.num_search_workers = 1
        solver.parameters.max_time_in_seconds = remaining * (0.65 if first else 1)
        if solver.solve(model) not in (cp_model.FEASIBLE, cp_model.OPTIMAL):
            continue
        key = (solver.value(severity), solver.value(sum(crowding)), solver.value(sum(empty_sections)),
               solver.value(sum(offset_sections)), solver.value(rolling), solver.value(sum(changes)))
        if key < best_key:
            best_key = key
            best = {sid: dict(row) for sid, row in rows.items()}
            for (sid, day), cell in choices.items():
                best[sid][str(day)] = next(s for s, var in cell.items() if solver.value(var))
    return best
