"""夜勤の空白と塊を、回数・日別人數・希望を保って減らす仕上げ。

配置の評価項（窓の上限）だけでは、後半に均等に入った表の前半の空白が見えない。
ここでは夜勤の位置だけを組み替え、窓ペナルティと間隔の超過（gapExcess）を
職員ごとの二乗和で均す。残業の日付と各人の夜勤・公休の回数、日別の勤務人数、
希望・固定、夜勤明けの希望休の入り方は変えない。
"""
from collections import Counter
from datetime import timedelta
from time import monotonic

from ortools.sat.python import cp_model

from . import night_distribution, night_preferences, rest_blocks, rest_streak
from .allocation import metrics as allocation_metrics
from .early_streak import EARLY_SHIFTS, three_day_limits
from .overtime_cycles import report as overtime_cycle_report

PENALTY_WEIGHT = 10
_VARIABLE_KINDS = ('early', 'late', 'night', 'nightOff', 'off')
_ALL_KINDS = ('early', 'late', 'overtime', 'night', 'nightOff', 'off', 'part')


def _scores(p, rows):
    rep = night_distribution.report(p, rows)
    return {sid: {'penalty': row['penalty'], 'gap': row['gapExcess'],
                  'score': PENALTY_WEIGHT * row['penalty'] + row['gapExcess']}
            for sid, row in rep['byStaff'].items()}


def _work_value(st, shift):
    return int(shift not in ('off', 'nightOff')
               and not (shift == 'night' and st.get('excludeNightFromConsecutive')))


def _period_runs(st, hist, values):
    """検証器と同じ数え方で、期間内の連勤の最大と上限+1に達した日数を返す。"""
    limit = st['maxConsecutive'] or 3
    run = 0
    for shift in hist:
        run = run + 1 if _work_value(st, shift) else 0
    longest = extensions = 0
    for shift in values:
        run = run + 1 if _work_value(st, shift) else 0
        longest = max(longest, run)
        extensions += run == limit + 1
    return longest, extensions


def _rest_state(p, rows):
    state = {}
    for st in p['staff']:
        sid, row = st['id'], rows[st['id']]
        state[sid] = {
            'forbidden': len(rest_blocks.forbidden_ranges(p, st, row)),
            'streak': len(rest_streak.ranges(p, st, row)),
            'blocks': len(rest_blocks.ranges(row, p['days'])),
        }
    balance = rest_blocks.balance_report(p, rows)
    cycles = overtime_cycle_report(p, rows)
    return {'staff': state,
            'balanceExcess': balance['excess'] if balance else 0,
            'cycleExcess': cycles['excess'] if cycles else 0}


def _rest_not_worse(before, after):
    if after['balanceExcess'] > before['balanceExcess'] or after['cycleExcess'] > before['cycleExcess']:
        return False
    for sid, old in before['staff'].items():
        new = after['staff'][sid]
        if new['forbidden'] > old['forbidden'] or new['streak'] > old['streak']:
            return False
    return True


def polish(p, rows, seconds):
    if seconds <= 0 or not night_distribution.eligible(p):
        return rows
    n = p['days']
    baseline = _scores(p, rows)
    if not baseline or not sum(v['score'] for v in baseline.values()):
        return rows
    worst = max(v['score'] for v in baseline.values())
    deadline = monotonic() + seconds
    eligible = night_distribution.eligible(p)
    elig_ids = {st['id'] for st in eligible}
    model = cp_model.CpModel()
    cells, changes = {}, []

    def flag(sid, day, kind):
        cell = cells.get((sid, day))
        return cell.get(kind, 0) if cell is not None else int(rows[sid][str(day)] == kind)

    for st in eligible:
        sid = st['id']
        fixed = (set(p['requests'].get(sid, [])) | set(p['locked'].get(sid, {}))
                 | {int(k) for k in p['shiftRequests'].get(sid, {})})
        for day in range(1, n + 1):
            current = rows[sid][str(day)]
            if day in fixed or current not in _VARIABLE_KINDS:
                continue
            weekday = (p['start'] + timedelta(days=day - 1)).weekday()
            allowed = [k for k in _VARIABLE_KINDS
                       if not (k == 'early' and st['dayShiftType'] == 'late')
                       and not (k == 'late' and st['dayShiftType'] == 'early')
                       and not (k == 'night' and st['nightShiftType'] == 'weekday'
                                and weekday >= 4)]
            cell = {k: model.new_bool_var(f'{sid}_{day}_{k}') for k in allowed}
            model.add_exactly_one(cell.values())
            for k, var in cell.items():
                model.add_hint(var, int(k == current))
            changes.append(1 - cell[current])
            cells[sid, day] = cell
    if not cells:
        return rows
    # 各人の夜勤・公休の回数と、日別の勤務人数を保つ。
    for st in eligible:
        sid = st['id']
        counts = Counter(rows[sid][str(d)] for d in range(1, n + 1))
        for kind in ('night', 'off'):
            model.add(sum(flag(sid, d, kind) for d in range(1, n + 1)) == counts[kind])
    for day in range(1, n + 1):
        for kind in _ALL_KINDS:
            total = sum(rows[st['id']][str(day)] == kind for st in p['staff'])
            terms = [flag(st['id'], day, kind) if st['id'] in elig_ids
                     else int(rows[st['id']][str(day)] == kind) for st in p['staff']]
            model.add(sum(terms) == total)
    for st in eligible:
        sid = st['id']
        hist = p['history'][sid]
        # 夜勤→明け→公休の並び（検証器の night_link / night_rest と同じ）。
        for day in range(1, n + 1):
            prev_night = flag(sid, day - 1, 'night') if day > 1 else int(hist[-1] == 'night')
            model.add(flag(sid, day, 'nightOff') == prev_night)
            prev_off = flag(sid, day - 1, 'nightOff') if day > 1 else int(hist[-1] == 'nightOff')
            model.add(flag(sid, day, 'off') >= prev_off)
        # 連勤は元の表より悪くしない。
        limit = st['maxConsecutive'] or 3
        plus = 1 if st['allowConsecutivePlus1'] else 0
        values = [rows[sid][str(d)] for d in range(1, n + 1)]
        base_longest, base_extensions = _period_runs(st, hist, values)
        cap = max(limit + plus, base_longest)
        run = 0
        for shift in hist:
            run = run + 1 if _work_value(st, shift) else 0
        over_limit = []
        for day in range(1, n + 1):
            work = sum(flag(sid, day, k) for k in ('early', 'late', 'overtime'))
            if not st.get('excludeNightFromConsecutive'):
                work = work + flag(sid, day, 'night')
            worked = model.new_bool_var(f'{sid}_{day}_work')
            model.add(worked == work)
            current_run = model.new_int_var(0, day + len(hist), f'{sid}_{day}_run')
            model.add(current_run == run + 1).only_enforce_if(worked)
            model.add(current_run == 0).only_enforce_if(worked.Not())
            model.add(current_run <= cap)
            over = model.new_bool_var(f'{sid}_{day}_over')
            model.add(current_run >= limit + 1).only_enforce_if(over)
            model.add(current_run <= limit).only_enforce_if(over.Not())
            over_limit.append(over)
            run = current_run
        model.add(sum(over_limit) <= max(base_extensions, plus))
        if st['noThreeEarly']:
            def early_flag(day, sid=sid):
                if (sid, day) in cells:
                    return sum(cells[sid, day][k] for k in EARLY_SHIFTS if k in cells[sid, day])
                return int(rows[sid][str(day)] in EARLY_SHIFTS)
            for constraint in three_day_limits(hist, (early_flag(d) for d in range(1, n + 1))):
                model.add(constraint)
        # 連休（2日以上の公休の並び）の回数は減らさない。
        offs = [flag(sid, d, 'off') for d in range(1, n + 1)]
        blocks = []
        for day in range(1, n):
            if day == 1:
                start = offs[0]
            else:
                start = model.new_bool_var(f'{sid}_{day}_rest_start')
                model.add(start <= offs[day - 1])
                model.add(start <= 1 - offs[day - 2])
                model.add(start >= offs[day - 1] - offs[day - 2])
            block = model.new_bool_var(f'{sid}_{day}_rest_block')
            model.add(block <= start)
            model.add(block <= offs[day])
            model.add(block >= start + offs[day] - 1)
            blocks.append(block)
        model.add(sum(blocks) >= len(rest_blocks.ranges(rows[sid], n)))
        # 連休なしの人の、計算が作る公休の連続は増やさない。
        if st.get('noConsecutiveRest'):
            pairs = []
            for day in range(1, n + 1):
                prev = offs[day - 2] if day >= 2 else int(
                    sid in p['historyProvided'] and hist[-1] == 'off')
                if (rest_blocks.user_fixed_off(p, sid, day - 1)
                        and rest_blocks.user_fixed_off(p, sid, day)):
                    continue
                pair = model.new_bool_var(f'{sid}_{day}_rest_pair')
                model.add(pair <= offs[day - 1])
                model.add(pair <= prev)
                model.add(pair >= offs[day - 1] + prev - 1)
                pairs.append(pair)
            model.add(sum(pairs) <= len(rest_blocks.forbidden_pairs(p, st, rows[sid])))
    # 希望休直前の夜勤の入り方は変えない（作成後の確認と一致させるため）。
    unmet = {(u['staff'], u['day']) for u in night_preferences.report(p, rows)['unmet']}
    for sid, day in night_preferences.targets(p):
        if sid not in elig_ids:
            continue
        hist = p['history'][sid]

        def night_at(k, sid=sid, hist=hist):
            if k <= 0:
                return int(hist[len(hist) + k - 1] == 'night')
            return flag(sid, k, 'night')

        model.add(night_at(day - 2) + night_at(day - 3) == (0 if (sid, day) in unmet else 1))
    # 職員ごとの窓ペナルティと間隔の超過。
    squared_scores = []
    for st in eligible:
        sid = st['id']
        count = sum(rows[sid][str(d)] == 'night' for d in range(1, n + 1))
        if not count:
            continue
        flags = [flag(sid, d, 'night') for d in range(1, n + 1)]
        prefix = [0]
        for day in range(n):
            cumulative = model.new_int_var(0, day + 1, f'{sid}_np_{day}')
            model.add(cumulative == prefix[-1] + flags[day])
            prefix.append(cumulative)
        penalty_terms = []
        for length in night_distribution.windows(n):
            cap = (length * count + n - 1) // n
            for start in range(n - length + 1):
                excess = model.new_int_var(0, length, f'{sid}_nc_{length}_{start}')
                model.add_max_equality(excess, [prefix[start + length] - prefix[start] - cap, 0])
                penalty_terms.append(excess)
        penalty = model.new_int_var(0, 999, f'{sid}_penalty')
        model.add(penalty == sum(penalty_terms))
        model.add(penalty <= baseline[sid]['penalty'])
        target = -(-n // count)
        # 間隔の超過は「直近 target 日に夜勤が無い日」の数で近似する。
        # 間隔 L の空白は max(0, L - target - 1) 日を数え、回数が固定なら
        # 真の超過と単調に動く。受け入れ検査は真の gapExcess で行う。
        gap_terms = []
        for day in range(1, n + 1):
            stale = model.new_bool_var(f'{sid}_stale_{day}')
            # 区間 [day-target, day] の夜勤数。0日目は仮想の夜勤として数える。
            window = prefix[day] - (prefix[day - target - 1] if day - target - 1 >= 1 else 0)
            if day <= target:
                window = window + 1
            model.add(window == 0).only_enforce_if(stale)
            model.add(window >= 1).only_enforce_if(stale.Not())
            gap_terms.append(stale)
        gap = model.new_int_var(0, n + 1, f'{sid}_gap')
        model.add(gap == sum(gap_terms))
        score = model.new_int_var(0, PENALTY_WEIGHT * 999 + n + 1, f'{sid}_score')
        model.add(score == PENALTY_WEIGHT * penalty + gap)
        model.add(score <= worst)
        squared = model.new_int_var(0, (PENALTY_WEIGHT * 999 + n + 1) ** 2, f'{sid}_sq')
        model.add_multiplication_equality(squared, [score, score])
        squared_scores.append(squared)
    if not squared_scores:
        return rows
    model.minimize(sum(squared_scores))
    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    remaining = deadline - monotonic()
    if remaining <= 0:
        return rows
    solver.parameters.max_time_in_seconds = remaining * 0.7
    if solver.solve(model) not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return rows
    best = _extract(rows, cells, solver)
    if best == rows:
        return rows
    achieved = sum(solver.value(s) for s in squared_scores)
    # 目的が改善した範囲で、変更マスを減らす。
    model.add(sum(squared_scores) <= achieved)
    model.minimize(sum(changes))
    solver2 = cp_model.CpSolver()
    solver2.parameters.num_search_workers = 1
    remaining = deadline - monotonic()
    if remaining > 0:
        solver2.parameters.max_time_in_seconds = remaining
        if solver2.solve(model) in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            candidate = _extract(rows, cells, solver2)
            if candidate != rows:
                best = candidate
    # 受け入れ検査：スコア改善・連休と残業サイクル・配置の他項目を悪化させない。
    after = _scores(p, best)
    if sum(v['score'] for v in after.values()) >= sum(v['score'] for v in baseline.values()):
        return rows
    if not _rest_not_worse(_rest_state(p, rows), _rest_state(p, best)):
        return rows
    for st in p['staff']:
        if st['minConsecutiveRest']:
            sid = st['id']
            if (len(rest_blocks.ranges(best[sid], n))
                    < len(rest_blocks.ranges(rows[sid], n))):
                return rows
    before_m = allocation_metrics(p, rows)
    after_m = allocation_metrics(p, best)

    def rest_of_minor(m):
        return (m['minor'] - night_distribution.WEIGHT * m['nightDistributionPenalty']
                - night_distribution.GAP_WEIGHT * m['nightGapExcess'])

    if rest_of_minor(after_m) > rest_of_minor(before_m):
        return rows
    return best


def _extract(rows, cells, solver):
    best = {sid: dict(row) for sid, row in rows.items()}
    for (sid, day), cell in cells.items():
        best[sid][str(day)] = next(k for k, var in cell.items() if solver.value(var))
    return best
