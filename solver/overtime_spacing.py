"""職員別の近接残業を、負担が大きい順に減らす仕上げ。"""
from collections import Counter, defaultdict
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


def _thirds(days):
    # 31日なら10・10・11日、28日なら9・9・10日に分ける。
    return [slice(i * days // 3, (i + 1) * days // 3) for i in range(3)]


def _three_shift_penalties(flags):
    dates = [i for i, on in enumerate(flags) if on]
    if len(dates) != 3:
        return 0, 0
    days = len(flags)
    empty = sum(not any(flags[part]) for part in _thirds(days))
    short = sum(max(0, days // 3 - (b - a)) for a, b in zip(dates, dates[1:]))
    return empty, short


def three_shift_totals(p, rows):
    empty = short = 0
    for st in p['staff']:
        if st['type'] != 'part' and st['canOvertime']:
            row = rows[st['id']]
            a, b = _three_shift_penalties([row[str(d)] == 'overtime' for d in range(1, p['days'] + 1)])
            empty += a
            short += b
    return empty, short


def _three_shift_terms(model, flags):
    days = len(flags)
    empty, short = [], []
    for part in _thirds(days):
        missing = model.new_bool_var('')
        model.add_max_equality(missing, [0, 1 - sum(flags[part])])
        empty.append(missing)
    first = model.new_int_var(0, days - 1, '')
    last = model.new_int_var(0, days - 1, '')
    model.add_min_equality(first, [i + days * (1 - flag) for i, flag in enumerate(flags)])
    model.add_max_equality(last, [i * flag for i, flag in enumerate(flags)])
    middle = sum(i * flag for i, flag in enumerate(flags)) - first - last
    for gap in (middle - first, last - middle):
        deficit = model.new_int_var(0, days // 3, '')
        model.add_max_equality(deficit, [0, days // 3 - gap])
        short.append(deficit)
    return empty, short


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
    empty_thirds, short_gaps = [], []
    old_empty, old_short = three_shift_totals(p, rows)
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
        if counts['overtime'] == 3:
            empty, short = _three_shift_terms(model, flags)
            empty_thirds.extend(empty)
            short_gaps.extend(short)
        if p['overtimeDistribution']:
            for length in WINDOWS:
                cap = (counts['overtime'] * length + len(row) - 1) // len(row)
                for start in range(len(row) - length + 1):
                    excess = model.new_int_var(0, length, '')
                    model.add_max_equality(excess, [0, sum(flags[start:start + length]) - cap])
                    rolling.append(excess)
                    old_rolling += max(0, row[start:start + length].count('overtime') - cap)
    if not changes or not (original_score or old_empty or old_rolling or old_short):
        return rows
    for terms in daily.values():
        model.add(sum(terms) == 0)
    rolling_bound = len(rolling) * max(WINDOWS)
    severity, rolling = sum(severity), sum(rolling)
    best, best_key = rows, (original_score, old_empty, old_rolling, old_short, 0)
    # 空の区間、従来の移動窓、約10日間隔からの不足、変更マスの順に比較する。
    detail = sum(empty_thirds) * (rolling_bound + 1) + rolling
    detail = detail * (len(short_gaps) * (p['days'] // 3) + 1) + sum(short_gaps)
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
        key = (solver.value(severity), solver.value(sum(empty_thirds)), solver.value(rolling),
               solver.value(sum(short_gaps)), solver.value(sum(changes)))
        if key < best_key:
            best_key = key
            best = {sid: dict(row) for sid, row in rows.items()}
            for (sid, day), cell in choices.items():
                best[sid][str(day)] = next(s for s, var in cell.items() if solver.value(var))
    return best
