"""期間全体を同時に解く CP-SAT 試作。違反のある表は返さない。"""
import argparse
import json
import math
import threading
import time
from collections import Counter
from datetime import timedelta
from pathlib import Path
from ortools.sat.python import cp_model
from .early_streak import EARLY_SHIFTS, three_day_limits
from .input_data import normalize, SHIFTS, overtime_profile
from .validator import validate, is_rule_exception, exception_count, rest_exception_count, SHORTFALL_CODES
from . import ab_distribution, interval_spacing, night_distribution, overtime_spacing
from .background_normal import allocation_rank
from .allocation import covers, metrics, weights, quality_value, minor_unit, optimization_policy, overtime_scales, REMAINDER_POLICY
from .night_preferences import report as preference_report
from . import period_balance
from .night_distribution import build as distribution_build, report as distribution_report
from .overtime_distribution import build as overtime_distribution_build, report as overtime_distribution_report, POLICY as OVERTIME_DISTRIBUTION_POLICY, WEIGHT as OVERTIME_DISTRIBUTION_WEIGHT
from .quality_search import search as quality_search, reconcile_proofs
from .isolated_work import count as isolated_count, WORK_SHIFTS, POLICY as ISOLATED_POLICY
from .rest_streak import candidate_ends as streak_ends, count as streak_count, POLICY as STREAK_POLICY
from .rest_blocks import report as rest_report, user_fixed_off, balance_report as rest_balance_report
from .overtime_cycles import eligible as cycle_eligible, carry_in, report as overtime_cycle_report
from .night_remainder import plan as night_remainder_plan, report as night_remainder_report, max_nights
from .overtime_preference import offsets, score_bounds, active as preference_active, arithmetic_proven, fixed_total_lower_bound
from .table_rank import table_rank
from .search_order import shuffled


# 連休なしの最少回数を確かめる計算の上限（1回の通信ごと）。確かめられなければ例外のある表は出さない。
REST_PROOF_SECONDS = 20
ISOLATED_PROOF_SECONDS = 20
REST_STREAK_PROOF_SECONDS = 20
# 夜勤の端数：連勤などの例外を0件にした範囲で先に確かめる時間（残りは例外を許した範囲の確認に使う）。
REMAINDER_STRICT_SECONDS = 5
# 通常版の作成で並行して探す数（3.41）。2026年10月の測定で、4から8にすると残業の段階が最少に届く速さと確実さが上がった
# （偽名データの3月・12月、CPU1つで最少28回に届いたのは 4：3回中1回 → 8：3回中3回、67〜81秒）。おまかせは従来の4のまま。
SEARCH_WORKERS = 8


def _confirm_zero_exceptions(model, x, assignments, totals, budget):
    """現行モデル上で同じ勤務がすべての例外を同時に0にできるかだけ確かめる。"""
    check = model.clone()
    for (sid, d, shift), variable in x.items():
        if assignments[sid][str(d + 1)] == shift:
            # 各人・各日は必ず1勤務。固定は確認用の複製だけに加える。
            check.add(variable == 1)
    for total in totals:
        check.add(total == 0)
    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    solver.parameters.max_time_in_seconds = budget
    return solver.solve(check) in (cp_model.OPTIMAL, cp_model.FEASIBLE)


def _checked_swap(raw, p, deadline, allow_staffing_shortfall, permitted_shortfall):
    """交換前後で独立検査と上位の条件を照合し、従来の採用順位でも改善することを確認する。"""
    def checked_errors(rows):
        if time.monotonic() >= deadline:
            return None
        errors = validate(raw, rows)
        if time.monotonic() >= deadline or (errors and (
                not allow_staffing_shortfall or any(not permitted_shortfall(error) for error in errors))):
            return None
        return errors

    def error_counts(errors):
        return Counter(json.dumps(error, sort_keys=True) for error in errors)

    def evaluate(rows):
        preferences = preference_report(p, rows)
        cycle_excess = (overtime_cycle_report(p, rows) or {}).get('excess', 0)
        allocation = metrics(p, rows)
        if p['abDistribution']:
            allocation['abDistributionPenalty'] = ab_distribution.penalty(p, rows)
        return preferences, cycle_excess, allocation

    def preference_days(preferences):
        return {(item['staff'], item['day']) for item in preferences['unmet']}

    def protected_scores(allocation):
        keys = ('fourOvertimePairs', 'abDistributionPenalty', 'overtimeDistributionPenalty', 'overtimeSpanDeficit',
                'overtimeCrowding', 'overtimeEmptySections', 'overtimeOffsetExcess')
        return (allocation['abRatioBalance']['deviationTotal'],
                *(allocation.get(key, 0) for key in keys),
                *allocation.get('overtimeSpacingProfile', ()))

    def score(rows, errors, evaluated):
        preferences, excess, allocation = evaluated
        return table_rank(p, rows, errors, allocation=allocation, cycle_excess=excess,
                          night_rest_preferences=preferences)

    checked_rows, baseline = None, None

    def accept(before, candidate):
        nonlocal checked_rows, baseline
        errors = checked_errors(candidate)
        if errors is None:
            return False
        counts = error_counts(errors)
        if before is not checked_rows:
            old_errors = checked_errors(before)
            if old_errors is None:
                return False
            old_scores = evaluate(before)
            if time.monotonic() >= deadline:
                return False
            baseline = error_counts(old_errors), old_scores, score(before, old_errors, old_scores)
            checked_rows = before
        old_counts, old_scores, old_rank = baseline
        if counts != old_counts or time.monotonic() >= deadline:
            return False
        old_preferences, old_excess, old_allocation = old_scores
        scores = evaluate(candidate)
        preferences, excess, allocation = scores
        old_protected, new_protected = protected_scores(old_allocation), protected_scores(allocation)
        if (time.monotonic() >= deadline or preference_days(preferences) != preference_days(old_preferences)
                or excess != old_excess or len(new_protected) != len(old_protected)
                or any(new > old for new, old in zip(new_protected, old_protected))):
            return False
        rank = score(candidate, errors, scores)
        if rank < old_rank and time.monotonic() < deadline:
            checked_rows, baseline = candidate, (counts, scores, rank)
            return True
        return False

    return accept


def _polish_nights(raw, p, rows, deadline, allow_staffing_shortfall, permitted_shortfall):
    accept = _checked_swap(raw, p, deadline, allow_staffing_shortfall, permitted_shortfall)
    return night_distribution.polish(p, rows, deadline, accept)


class _FirstSolution(cp_model.CpSolverSolutionCallback):
    """最初の表が見つかった時刻だけを記録する。"""

    def __init__(self):
        super().__init__()
        self.first = None

    def on_solution_callback(self):
        if self.first is None:
            self.first = time.monotonic()


def _solve_with_stop_rule(solver, model, min_seconds, after_first, *, tracker=None, start=None):
    """min_seconds 経過し、かつ最初の表から after_first 秒たったら探索を止める。
    表が見つからない間は max_time_in_seconds まで探す。最適・不成立を証明できればその時点で終わる。"""
    # 複数段階でも、全体の開始時刻と最初の採用可能な表を引き継ぐ。
    tracker = tracker if tracker is not None else _FirstSolution()
    start = time.monotonic() if start is None else start
    done = threading.Event()
    stopped = []

    def watch():
        while not done.wait(0.1):
            now = time.monotonic()
            if tracker.first is not None and now - start >= min_seconds and now - tracker.first >= after_first:
                stopped.append(True)
                solver.stop_search()
                return

    thread = threading.Thread(target=watch, daemon=True)
    thread.start()
    try:
        status = solver.solve(model, tracker)
    finally:
        done.set()
        thread.join()
    first = None if tracker.first is None else round(tracker.first - start, 3)
    return status, bool(stopped), first


def _explain(model, dropped, night_missing, violations, violation_cap, seconds, seed, rest_shortfalls=()):
    """作れないときだけ使う。夜勤の未配置日数 → 外す希望・固定 → 連休の不足 → 中間ルールの例外、の順に最小化する。
    missingNights は候補内の未配置日。proven は優先順に沿った最少化の証明で、個別日の配置不能を示さない。"""
    rest_weight = violation_cap + 1
    keep_weight = (sum(target for _, target, _, _ in rest_shortfalls) + 1) * rest_weight
    night_weight = (len(dropped) + 1) * keep_weight
    model.minimize(sum(night_missing) * night_weight
                   + sum(1 - keep for keep, _ in dropped) * keep_weight
                   + sum(missing for _, _, missing, _ in rest_shortfalls) * rest_weight
                   + (sum(violations) if violations else 0))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = seconds
    solver.parameters.random_seed = seed
    solver.parameters.num_search_workers = 4
    status = solver.solve(model)
    if status not in (cp_model.FEASIBLE, cp_model.OPTIMAL):
        return {'status': 'INFEASIBLE' if status == cp_model.INFEASIBLE else 'UNKNOWN', 'seconds': round(solver.wall_time, 3)}
    result = {'status': 'EXPLAINED', 'proven': status == cp_model.OPTIMAL, 'seconds': round(solver.wall_time, 3),
            'missingNights': [d + 1 for d, v in enumerate(night_missing) if solver.value(v)],
            'droppedWishes': [item for keep, item in dropped if not solver.value(keep)]}
    if rest_shortfalls:
        result['restShortfalls'] = [{'staff': sid, 'required': target,
                                    'actual': sum(solver.value(v) for v in blocks),
                                    'missing': solver.value(missing)}
                                   for sid, target, missing, blocks in rest_shortfalls if solver.value(missing)]
    return result


def solve(raw, seconds=15, seed=1, optimize=True, initial_assignments=None, min_seconds=None, after_first=None, allow_staffing_shortfall=False, allow_night_shortfall=False, quality_first=False, allow_rule_exceptions=False, resume=None, relax_wishes=False, _holiday_plan=None, _holiday_actual_off=None, _deadline=None, improvement_pass=False, _workers=None, _repair_reference=None, _repair_policy=None, _minimum_four=(), _new_creation=False, _pause_after_conditions=None, _diagnostic=None):
    """seconds は上限。min_seconds と after_first を両方指定すると、表が早く見つかった場合に上限より前に止める。
    allow_rule_exceptions：連勤上限・連勤＋1・日勤の種類（許可した人のみ）を、守ると表が作れないときだけ最小限破る中間ルールにする。
    resume：quality_first の続きの計算（段階と、最後に良くなってからの経過秒）。
    relax_wishes：作れないときの理由調べ専用。希望・固定・夜勤を外せる形で解き、外す件数が最小の組合せを返す。"""
    if not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or seconds <= 0:
        return {'status': 'INVALID_INPUT', 'errors': ['seconds must be finite and positive']}
    if type(allow_staffing_shortfall) is not bool:
        return {'status': 'INVALID_INPUT', 'errors': ['allow_staffing_shortfall must be boolean.']}
    if type(quality_first) is not bool or (quality_first and not optimize):
        return {'status': 'INVALID_INPUT', 'errors': ['quality_first requires optimized calculation.']}
    if type(allow_night_shortfall) is not bool or (allow_night_shortfall and not allow_staffing_shortfall):
        return {'status': 'INVALID_INPUT', 'errors': ['夜勤未配置は人数不足の下書きでのみ指定できます。']}
    if type(allow_rule_exceptions) is not bool or (allow_rule_exceptions and not allow_staffing_shortfall):
        return {'status': 'INVALID_INPUT', 'errors': ['中間ルールの例外は人数不足を許す作成でのみ指定できます。']}
    if resume is not None and not quality_first:
        return {'status': 'INVALID_INPUT', 'errors': ['続きの計算は qualityFirst でのみ指定できます。']}
    try:
        p = normalize(raw)
    except (ValueError, TypeError) as exc:
        return {'status': 'INVALID_INPUT', 'errors': [str(exc)]}

    night_policy = night_distribution.policy(p)
    current_policy = optimization_policy(p)
    needs_policy = p['nightGapSpacing'] or current_policy == REMAINDER_POLICY
    if resume is not None and (resume.get('nightDistributionPolicy') != night_policy
                               or resume.get('optimizationPolicy', None if needs_policy else current_policy) != current_policy):
        if p['nightGapSpacing']:
            # 旧方式の新規作成はやり直し、手動改善の比較元は現在の条件で採点する。
            resume = None
            if not improvement_pass:
                initial_assignments = None
        else:
            resume = dict(resume, stage='conditions', idle=0, proven={}, proofValues={})
    # 公平性の数え方が異なる旧版の続きからは、段階と最少証明を引き継がない。
    early_streak_staff = sorted(st['id'] for st in p['staff'] if st['noThreeEarly'])
    exact_overtime = {st['id']: st['overtimeExact'] for st in p['staff'] if st.get('overtimeExact') is not None}
    if resume is not None and (resume.get('noThreeEarlyStaff', []) != early_streak_staff
                               or resume.get('exactOvertime', {}) != exact_overtime):
        resume = None
    if p['restCountBalance'] and resume is not None and resume.get('restBalancePolicy') != 'actual-rest-1':
        resume = dict(resume, stage='conditions', idle=0, proven={}, proofValues={})
    overtime_policy = OVERTIME_DISTRIBUTION_POLICY if p['overtimeDistribution'] else None
    if p['overtimeSpacing']:
        overtime_policy = (overtime_policy or 'spacing') + '+gaps-2'
    redistribute = p['overtimeGapTiers'] and 'plannedOvertime' not in p and preference_active(p)
    if p['overtimeGapTiers']:
        overtime_policy = (overtime_policy or 'spacing') + ('+tiers-2' if redistribute else '+tiers-1')
    if p.get('periodBalance'):
        overtime_policy = (overtime_policy or 'spacing') + '+periods-2'
    reference = p.get('periodPreferenceReference') if p.get('periodBalance') else None
    if reference is not None:
        overtime_policy += f'+pref-{reference}'
    severe_reference = p.get('periodSevereReference') if p.get('periodPreferenceTrade') and reference is not None else None
    if p.get('periodPreferenceTrade'):
        overtime_policy = (overtime_policy or '') + f'+trade-{severe_reference}'
    if resume is not None and resume.get('overtimeDistributionPolicy') != overtime_policy:
        resume = dict(resume, stage='conditions', idle=0, proven={}, proofValues={})
    if resume is not None and resume.get('nightConsecutivePolicy') != ('exclude-night-1' if p['excludeNightFromConsecutive'] else None):
        resume = dict(resume, stage='conditions', idle=0, proven={}, proofValues={})

    if resume is not None and (resume.get('staffingTargetFirst', False) != p['staffingTargetFirst']
                                   or resume.get('abDistribution', False) != p['abDistribution']
                                   or resume.get('overtimeSpacing', False) != p['overtimeSpacing']):
        resume = dict(resume, stage='conditions', idle=0, proven={}, proofValues={})

    isolated_policy = ISOLATED_POLICY if any(st['avoidIsolatedWork'] for st in p['staff']) else None
    if resume is not None and resume.get('isolatedWorkPolicy') != isolated_policy:
        resume = dict(resume, stage='conditions', idle=0, proven={}, proofValues={})

    streak_policy = STREAK_POLICY if p['maxConsecutiveOff'] else None
    if resume is not None and resume.get('restStreakPolicy') != streak_policy:
        resume = dict(resume, stage='conditions', idle=0, proven={}, proofValues={})

    def rule_exception(e):
        return allow_rule_exceptions and is_rule_exception(p, e)

    def permitted_shortfall(e):
        return (e['code'] in SHORTFALL_CODES or rule_exception(e)
                or (allow_night_shortfall and e['code'] == 'night_coverage' and e.get('actual') == 0 and e.get('required') == 1))

    def exceptions_of(errors):
        return exception_count(p, errors) if allow_rule_exceptions else 0
    if (min_seconds is None) != (after_first is None):
        return {'status': 'INVALID_INPUT', 'errors': ['min_seconds and after_first must be given together']}
    if min_seconds is not None:
        for v in (min_seconds, after_first):
            if type(v) not in (int, float) or not math.isfinite(v) or v < 0:
                return {'status': 'INVALID_INPUT', 'errors': ['min_seconds and after_first must be finite and non-negative']}
        if min_seconds > seconds:
            return {'status': 'INVALID_INPUT', 'errors': ['min_seconds must not exceed seconds']}
    initial_errors = validate(raw, initial_assignments) if initial_assignments is not None else []
    if initial_assignments is not None:
        if initial_errors and (not allow_staffing_shortfall or any(not permitted_shortfall(e) for e in initial_errors)):
            return {'status': 'INVALID_INPUT', 'errors': ['比較する元の表が現在の条件に合いません。'], 'validationErrors': initial_errors}
        initial_assignments = {sid: {str(d): k for d, k in row.items()} for sid, row in initial_assignments.items()}
    comparison_assignments = initial_assignments
    requested_seconds = seconds
    ab_seconds = min(1.0, seconds * 0.02) if p['abDistribution'] and optimize and not relax_wishes else 0
    spacing_seconds = min(1.5, seconds * 0.04) if p['overtimeSpacing'] and optimize and not relax_wishes else 0
    night_seconds = 0
    if p['nightGapSpacing'] and optimize and not relax_wishes and len(night_distribution.eligible(p)) >= 2:
        night_seconds = min(1.0, seconds * 0.02)
        if _deadline is not None:
            night_seconds = min(night_seconds, max(0, _deadline - time.monotonic()))
    finishing_seconds = ab_seconds + spacing_seconds + night_seconds
    seconds -= finishing_seconds

    def search_budget(limit):
        if _deadline is not None and p['nightGapSpacing']:
            # 外部期限が短い場合も、予備証明と主探索は仕上げの予約分を使わない。
            return max(.000001, min(limit, _deadline - time.monotonic() - .15 - finishing_seconds))
        return limit

    model = cp_model.CpModel()
    # おまかせ経路だけで使う。通常の計算・署名・優先順位は従来どおり。
    holiday_plan = _holiday_plan.bind(model, p) if _holiday_plan is not None else None
    n = p['days']
    x = {}
    limits, changed_boundary = _repair_policy or (Counter(), set())
    assumptions = {}
    groups = {}

    def guard(key, label):
        if key not in groups:
            bit = model.new_bool_var(key)
            if allow_staffing_shortfall:
                # 下書きでも必須条件をすべて有効に固定する。
                # 原因集合の抽出用の仮定を外し、複数の探索を使えるようにする。
                model.add(bit == 1)
            else:
                model.add_assumption(bit)
            assumptions[bit.index] = label
            groups[key] = bit
        return groups[key]

    def required(expr, key, label):
        model.add(expr).only_enforce_if(guard(key, label))

    # 同点解の選択は探索の乱数だけでなく変数番号にも依存する。
    # 作成・調整とも変数の登録順だけを変え、勤務条件は元の職員・日付で組み立てる。
    # 最適化も指定調整もしない成立確認は、短時間での再現性を保つ。
    order = shuffled if optimize or _repair_reference is not None else list
    day_order = order(range(n))
    for st in order(p['staff']):
        sid = st['id']
        for d in day_order:
            for shift in SHIFTS:
                x[sid, d, shift] = model.new_bool_var(f'{sid}_{d}_{shift}')
            model.add(sum(x[sid, d, k] for k in SHIFTS) == 1)

    def value(sid, d, shift):
        return x[sid, d, shift] if d >= 0 else int(p['history'][sid][d + 7] == shift)

    exempt_nights = {st['id'] for st in p['staff'] if st['excludeNightFromConsecutive']}

    def working(sid, d):
        return (1 - value(sid, d, 'off') - value(sid, d, 'nightOff')
                - (value(sid, d, 'night') if sid in exempt_nights else 0))

    # 中間ルールの違反（連勤上限を超えた日、＋1の超過、許可した人の逆の日勤）。
    rule_violations = []
    # 作れないときの理由調べ用：外せる形にした希望・固定。
    dropped = []
    rest_shortfalls = []
    # 連休の回数の差（3.45）：比べる人ごとの、数える連休の回数。
    rest_counts = []
    # 連休なしの人の、計算が作った連続した公休の組（前日・当日がともに公休）。
    rest_forbidden = []
    isolated = []
    rest_streaks = []
    night_soft = allow_night_shortfall or relax_wishes

    def wish(expr, key, label, item):
        if relax_wishes:
            keep = model.new_bool_var(f'keep_wish_{len(dropped)}')
            model.add(expr).only_enforce_if(keep)
            dropped.append((keep, item))
        else:
            required(expr, key, label)

    preference_misses = []
    quality = []
    extra_off = []
    compared_extra_off = []
    night_totals, ab_totals = [], []
    night_total_by_sid = {}
    overtime_totals, overtime_squares = [], []
    overtime_total_by_sid = {}
    # A残の1サイクル1回（3.40）：2回目以降になったA残（人数不足の次に減らす）と、その数の上限。
    cycle_excess, cycle_cap = [], 0
    # 残業回数を比べる値（出勤できる日数で換算した回数）。
    overtime_scaled = []
    ot_scales = overtime_scales(p)
    ot_offsets = offsets(p, ot_scales)
    history_policy = p['historyPolicy']
    for i, st in enumerate(p['staff']):
        sid = st['id']
        label = f'職員{i + 1}'
        ot_profile = overtime_profile(p, st)
        ot_label = label + f'のA残は月{ot_profile["cap"]}回以内・連日不可'
        nt = st['nightShiftType']
        overrides = p['shiftRequests'].get(sid, {}) if p['requestOverrides'] and st['type'] != 'part' else {}
        count_cycles = cycle_eligible(p, st)
        limit = st['maxConsecutive'] or 3
        extensions = []
        repair_over = []
        repair_opposite = []
        rest_start, streak_start, isolated_start = len(rest_forbidden), len(rest_streaks), len(isolated)
        overs = []
        eligible_extensions = []
        # 前期末ですでに＋1に達した連勤には、今期分の許可を使えない。
        carried_extension = (allow_rule_exceptions and st['allowConsecutivePlus1']
                             and all(working(sid, t) for t in range(-limit - 1, 0)))
        if carried_extension:
            history_policy = (p['historyPolicy'] or 'seven-day') + '+carry-1'
        if st['noThreeEarly']:
            flags = (sum(x[sid, d, shift] for shift in EARLY_SHIFTS) for d in range(n))
            for constraint in three_day_limits(p['history'][sid], flags):
                required(constraint, sid + '_three_early', label + 'のA・A残は連続2日まで')
        flexible = (allow_rule_exceptions and st['type'] != 'part' and st['dayShiftFlexible']
                    and st['dayShiftType'] != 'both')
        for d in range(n):
            dt = p['start'] + timedelta(days=d)
            allowed = {'off', 'part'} if st['type'] == 'part' else {'off', 'early', 'late', 'nightOff'}
            if st['type'] != 'part':
                if st['dayShiftType'] == 'early':
                    allowed.remove('late')
                elif st['dayShiftType'] == 'late':
                    allowed.remove('early')
                # 希望した勤務だけ許可する。逆の日勤の自動緩和とは別に扱う。
                override = overrides.get(d + 1)
                if override in ('early', 'late', 'night', 'overtime'):
                    allowed.add(override)
                opposite = 'late' if st['dayShiftType'] == 'early' else 'early'
                if (flexible or limits[sid, 'day_shift_eligibility']) and override != opposite:
                    # 希望した日以外の逆の日勤は中間ルールの違反として数える。
                    allowed.add(opposite)
                    rule_violations.append(x[sid, d, opposite])
                    repair_opposite.append(x[sid, d, opposite])
                if st['canOvertime']:
                    allowed.add('overtime')
                if nt == 'all' or (nt == 'weekday' and dt.weekday() < 4):
                    allowed.add('night')
            for k in sorted(set(SHIFTS) - allowed):
                required(x[sid, d, k] == 0, sid + '_eligibility', label + 'の勤務可能時間・A/Bの可否・夜勤資格')
            required(x[sid, d, 'nightOff'] == value(sid, d - 1, 'night'), sid + '_night_link', label + 'の夜勤翌日は明け（期間境界を含む）')
            required(x[sid, d, 'off'] >= value(sid, d - 1, 'nightOff'), sid + '_night_rest', label + 'の夜勤明け翌日は必ず公休（期間境界を含む）')
            required(x[sid, d, 'overtime'] + value(sid, d - 1, 'overtime') <= 1, sid + '_ot', ot_label)
            if p['overtimeCycleLimit'] and count_cycles:
                if d == 0:
                    # seen：このサイクルに既にA残がある（希望・固定・前期の実績も数える）。
                    seen = carry_in(p, sid)
                    cycle_cap += ot_profile['cap']
                ot_d = x[sid, d, 'overtime']
                rest = x[sid, d, 'off'] + x[sid, d, 'nightOff']
                # 2回目 ＝ 今日A残 かつ このサイクルに既にA残がある。
                excess = model.new_bool_var(f'{sid}_{d}_ot_cycle_excess')
                model.add(excess <= ot_d)
                model.add(excess <= seen)
                model.add(excess >= ot_d + seen - 1)
                cycle_excess.append(excess)
                # 次の日へ持ち越す状態 ＝ 今日のA残 または（前日までの状態 かつ 今日が公休・明けでない）。
                kept = model.new_bool_var(f'{sid}_{d}_ot_cycle_keep')
                model.add(kept <= seen)
                model.add(kept <= 1 - rest)
                model.add(kept >= seen - rest)
                state = model.new_bool_var(f'{sid}_{d}_ot_cycle_seen')
                model.add(state >= ot_d)
                model.add(state >= kept)
                model.add(state <= ot_d + kept)
                seen = state
            if d + 1 in p['requests'].get(sid, []):
                wish(x[sid, d, 'off'] == 1, sid + '_requests', label + 'の希望休',
                     {'kind': 'request', 'staff': sid, 'day': d + 1, 'shift': 'off'})
                if sid in p['nightRestRequiredStaff'] and d not in p['requests'].get(sid, []):
                    # 直結と、公休を1日挟む形を同列に達成扱い。実際の夜勤後の休みは必須。
                    patterns = []
                    for gap in (0, 1):
                        terms = [value(sid, d - 2 - gap, 'night'),
                                 value(sid, d - 1 - gap, 'nightOff')]
                        if gap:
                            terms.append(value(sid, d - 1, 'off'))
                        met = model.new_bool_var(f'{sid}_preferred_night_rest_{d}_gap_{gap}')
                        for term in terms:
                            model.add(met <= term)
                        model.add(met >= sum(terms) - len(terms) + 1)
                        patterns.append(met)
                    missed = model.new_bool_var(f'{sid}_preferred_night_rest_{d}')
                    model.add_max_equality(1 - missed, patterns)
                    preference_misses.append(missed)
            for excluded in p['excludedShifts'].get(sid, {}).get(d + 1, ()):
                title = {'early': 'A（早出）', 'late': 'B（遅出）', 'overtime': '残（通し）',
                         'night': '夜勤', 'nightOff': '明け', 'part': 'P', 'off': '公休'}[excluded]
                wish(x[sid, d, excluded] == 0, f'{sid}_exclude_{d}_{excluded}',
                     label + f'の{dt}の除外希望「{title}にしない」',
                     {'kind': 'excludeShift', 'staff': sid, 'day': d + 1, 'shift': excluded})
            requested = p['shiftRequests'].get(sid, {}).get(d + 1)
            if requested is not None:
                shift_label = {'early': 'A（早出）', 'late': 'B（遅出）', 'overtime': 'A残', 'night': '夜勤', 'part': 'P'}[requested]
                wish(x[sid, d, requested] == 1, f'{sid}_shift_request_{d}',
                     label + f'の{dt}の希望勤務「{shift_label}」',
                     {'kind': 'shiftRequest', 'staff': sid, 'day': d + 1, 'shift': requested})
            adjusted = p['adjustments'].get(sid, {}).get(d + 1)
            if adjusted is not None:
                required(x[sid, d, adjusted] == 1, f'{sid}_adjustment_{d}' if _repair_reference is not None else sid + '_adjustment', label + (f'の{dt}の調整指定' if _repair_reference is not None else 'の調整指定'))
            locked = p['locked'].get(sid, {}).get(d + 1)
            if locked is not None:
                wish(x[sid, d, locked] == 1, sid + '_locked', label + 'の固定済み勤務',
                     {'kind': 'locked', 'staff': sid, 'day': d + 1, 'shift': locked})
            window = sum(working(sid, t) for t in range(d - limit, d + 1))
            if allow_rule_exceptions:
                # 中間ルール：上限を超えて働く日を1件として数える（明けで連勤は途切れる）。
                over = model.new_bool_var(f'{sid}_over_limit_{d}')
                model.add(window - limit <= over)
                overs.append(over)
                if carried_extension:
                    # 今期中にちょうど「上限＋1」に達した日だけが、月1回の許可の対象。
                    extension = model.new_bool_var(f'{sid}_eligible_extension_{d}')
                    model.add(window - working(sid, d - limit - 1) >= limit + 1).only_enforce_if(extension)
                    eligible_extensions.append(extension)
            elif limits[sid, 'consecutive'] or limits[sid, 'consecutive_plus_one']:
                maximum = limit + int(st['allowConsecutivePlus1'])
                long_window = sum(working(sid,t) for t in range(d-maximum,d+1))
                over = model.new_bool_var('')
                model.add(long_window <= maximum).only_enforce_if(over.Not())
                # 前期を含む窓での超過に、今期内の例外枠を転用させない。
                if d < maximum and (sid, 'consecutive', 0) in changed_boundary:
                    required(over == 0, sid+'_boundary_run', label+'の前期実績変更後の連勤上限')
                repair_over.append(over)
                if st['allowConsecutivePlus1']:
                    start = model.new_bool_var('')
                    model.add(window - working(sid,d-limit-1) <= limit).only_enforce_if(start.Not())
                    extensions.append(start)
            elif st['allowConsecutivePlus1']:
                extra = model.new_bool_var(f'{sid}_extension_{d}')
                model.add(window == limit + 1).only_enforce_if(extra)
                model.add(window <= limit).only_enforce_if(extra.Not())
                extensions.append(extra)
                required(sum(working(sid, t) for t in range(d - limit - 1, d + 1)) <= limit + 1, sid + '_consecutive', label + 'の連勤上限（+1は月1回）')
            else:
                required(window <= limit, f'{sid}_consecutive_{d}' if _repair_reference is not None else sid + '_consecutive', label + (f'の{dt}までの連勤上限{limit}日' if _repair_reference is not None else 'の連勤上限'))
        if repair_opposite and _repair_reference is not None:
            required(sum(repair_opposite) <= limits[sid, 'day_shift_eligibility'], sid+'_repair_shift', label+'の日勤の種類の例外上限')
        if repair_over:
            required(sum(repair_over) <= limits[sid, 'consecutive'], sid+'_repair_run', label+'の連勤例外の上限')
        if extensions:
            required(sum(extensions) <= 1 + limits[sid, 'consecutive_plus_one'], sid + '_consecutive', label + 'の連勤上限（+1は月1回）')
        if overs:
            if st['allowConsecutivePlus1']:
                # ＋1を許可した人は、上限を1日超える分を月1回まで違反に数えない。
                used = model.new_bool_var(f'{sid}_plus_one_used')
                model.add(used <= sum(eligible_extensions if carried_extension else overs))
                rule_violations.append(sum(overs) - used)
            else:
                rule_violations.append(sum(overs))
        off = sum(x[sid, d, 'off'] for d in range(n))
        minimum_off = holiday_plan.minimum(sid) if holiday_plan is not None else st['monthlyDaysOff']
        if st['fixedDaysOff'] and holiday_plan is None:
            required(off == minimum_off, sid + '_off', label + f'の公休{minimum_off}日固定')
        else:
            required(off >= minimum_off, sid + '_off', label + f'の公休{st["monthlyDaysOff"]}日以上')
        if st['minConsecutiveRest']:
            blocks = []
            for d in range(n - 1):
                start = model.new_bool_var(f'{sid}_rest_block_{d}')
                model.add(start <= x[sid, d, 'off'])
                model.add(start <= x[sid, d + 1, 'off'])
                if d:
                    model.add(start <= 1 - x[sid, d - 1, 'off'])
                    model.add(start >= x[sid, d, 'off'] + x[sid, d + 1, 'off'] - x[sid, d - 1, 'off'] - 1)
                else:
                    model.add(start >= x[sid, d, 'off'] + x[sid, d + 1, 'off'] - 1)
                blocks.append(start)
            if relax_wishes:
                # 理由調べだけで不足を許す。完成表では必須条件として固定する。
                missing = model.new_int_var(0, st['minConsecutiveRest'], sid + '_rest_missing')
                model.add(sum(blocks) + missing >= st['minConsecutiveRest'])
                rest_shortfalls.append((sid, st['minConsecutiveRest'], missing, blocks))
            else:
                required(sum(blocks) >= st['minConsecutiveRest'], sid + '_rest_blocks',
                         label + f'の2日以上の連休を{st["minConsecutiveRest"]}回以上')
            if p['restCountBalance'] and not relax_wishes and sid not in p['fairnessExcludedStaff']:
                # 表に表示する実際の連休をすべて比較する。
                count = model.new_int_var(0, n, sid + '_rest_count')
                model.add(count == sum(blocks))
                rest_counts.append(count)
        if st['noConsecutiveRest']:
            # 連休なし：前日と当日がともに公休なら1件。明けは休みに数えない。希望休・固定の公休・前期の実績どうしは数えない。
            # 前期の最終日は、実際に入力された前期の勤務が公休のときだけつなげる（仮定の休みではつなげない）。
            for d in range(n):
                if user_fixed_off(p, sid, d) and user_fixed_off(p, sid, d + 1):
                    continue
                if d == 0:
                    if sid not in p['historyProvided'] or p['history'][sid][6] != 'off':
                        continue
                    previous = 1
                else:
                    previous = x[sid, d - 1, 'off']
                pair = model.new_bool_var(f'{sid}_rest_pair_{d}')
                model.add(pair >= previous + x[sid, d, 'off'] - 1)
                rest_forbidden.append(pair)
                if (sid, 'no_consecutive_rest', d + 1) in changed_boundary:
                    required(pair == 0, sid+'_boundary_no_consecutive_rest', label+'の前期実績変更後の「連休なし」')
        for end in streak_ends(p, sid):
            bits = [value(sid, day - 1, 'off') for day in range(end - 3, end + 1)]
            over = model.new_bool_var(f'{sid}_rest_streak_{end}')
            model.add(over >= sum(bits) - 3)
            for bit in bits:
                model.add(over <= bit)
            rest_streaks.append(over)
            if (sid, 'rest_streak', end) in changed_boundary:
                required(over == 0, sid+'_boundary_rest_streak', label+'の前期実績変更後の「3連休まで」')
        if st['avoidIsolatedWork']:
            for d in range(-1, n - 1):
                if d <= 0 and sid not in p['historyProvided']:
                    continue
                previous = value(sid, d - 1, 'off')
                worked = sum(value(sid, d, k) for k in WORK_SHIFTS)
                single = model.new_bool_var(f'{sid}_isolated_work_{d}')
                model.add(single >= previous + worked + x[sid, d + 1, 'off'] - 2)
                model.add(single <= previous)
                model.add(single <= worked)
                model.add(single <= x[sid, d + 1, 'off'])
                isolated.append(single)
                if (sid, 'isolated_work', d + 1) in changed_boundary:
                    required(single == 0, sid+'_boundary_isolated_work', label+'の前期実績変更後の「単独出勤を避ける」')
        if _repair_reference is not None:
            for code, terms, name in [('no_consecutive_rest', rest_forbidden[rest_start:], '連休なし'),
                                      ('rest_streak', rest_streaks[streak_start:], '3連休まで'),
                                      ('isolated_work', isolated[isolated_start:], '単独出勤を避ける')]:
                if terms:
                    required(sum(terms) <= limits[sid, code], sid+'_'+code, label+'の「'+name+'」の例外上限')
        if _holiday_actual_off is not None:
            model.add(off >= _holiday_actual_off[sid])
        ot = sum(x[sid, d, 'overtime'] for d in range(n))
        # 月6回まで。希望休が公休の最低日数を超える人は、出勤できる日数の比率で縮めた回数まで。
        required(ot <= (holiday_plan.cap(sid) if holiday_plan is not None else ot_profile['cap']), sid + '_ot', ot_label)
        if st.get('overtimeExact') is not None:
            required(ot == st['overtimeExact'], sid + '_ot_exact', label + f"の残業は月{st['overtimeExact']}回ちょうど")
        if sid in _minimum_four:
            # 新規作成の仮配分だけ。残業希望などで避けられない中1日を成立させる下限。
            required(ot >= 4, sid + '_ot_minimum_four', label + 'の中1日の残業には月4回以上が必要')
        if count_cycles and not st['canOvertime']:
            # 例外の残業は全体の合計・間隔に含め、配分と公平性の比較から外す。
            overtime_totals.append(ot)
            if p['overtimeGapTiers']:
                count = sum(v == 'overtime' for v in overrides.values())
                flags = [x[sid, d, 'overtime'] for d in range(n)]
                overtime_spacing.gap_terms(model, p['history'][sid], flags, count,
                    lambda expr, key, detail: required(expr, sid + '_ot_' + key, label + 'の' + detail))
        if p['overtimeGapTiers'] and st['canOvertime'] and st['type'] != 'part':
            target = p.get('plannedOvertime', {}).get(sid, st.get('overtimeExact'))
            if target is None and not redistribute and _diagnostic is None:
                return {'status': 'INVALID_INPUT', 'errors': ['残業配分を決めてから配置してください。']}
            # 確定数は上で制約済み。仮配分がある場合だけ、その回数も固定する。
            if 'plannedOvertime' in p:
                if _repair_reference is None:
                    model.add(ot == target)
                elif st.get('overtimeExact') is None:
                    required(ot == target, sid + '_repair_ot_count', label + f'の残業を月{target}回に保つ')
            flags = [x[sid, d, 'overtime'] for d in range(n)]
            quality.extend(overtime_spacing.gap_terms(model, p['history'][sid], flags, target,
                           lambda expr, key, detail: required(expr, sid + '_ot_' + key, label + 'の' + detail)))
        extra = model.new_int_var(-n, n, sid + '_extra_off')
        model.add(extra == off - minimum_off)
        extra_off.append(extra)
        # 固定の人は追加公休だけ比較から外す。残業や連休の公平さには引き続き含める。
        if sid not in p['fairnessExcludedStaff'] and not st['fixedDaysOff']:
            compared_extra_off.append(extra)
        if st['type'] != 'part' and st['canOvertime']:
            total_ot = model.new_int_var(0, min(6, n), sid + '_ot_total')
            model.add(total_ot == ot)
            square = model.new_int_var(0, min(6, n) ** 2, sid + '_ot_square')
            model.add_multiplication_equality(square, [total_ot, total_ot])
            overtime_totals.append(total_ot)
            overtime_total_by_sid[sid] = total_ot
            if sid in ot_scales:
                offset = 0 if holiday_plan is not None else ot_offsets[sid]
                scaled = model.new_int_var(-offset, holiday_plan.balance_bound if holiday_plan is not None else min(ot_profile['cap'], n) * ot_scales[sid] - offset, sid + '_ot_scaled')
                if holiday_plan is not None:
                    model.add_multiplication_equality(scaled, [holiday_plan.scale(sid), total_ot])
                else:
                    model.add(scaled == ot_scales[sid] * total_ot - offset)
                overtime_scaled.append(scaled)
            overtime_squares.append(square)
        if st['type'] == 'part' and p['partWeeklyLimit']:
            mondays = {d - (p['start'] + timedelta(days=d)).weekday() for d in range(n)}
            for monday in sorted(mondays):
                required(sum(1 - value(sid, d, 'off') - value(sid, d, 'nightOff') for d in range(monday, min(n, monday + 7))) <= st['maxDaysPerWeek'], sid + '_weekly', label + f'の週{st["maxDaysPerWeek"]}日以内（月曜始まり）')
        elif st['type'] != 'part':
            if st['dayShiftType'] == 'both' and (optimize or allow_staffing_shortfall):
                a = model.new_int_var(0, n, sid + '_a_total')
                b = model.new_int_var(0, n, sid + '_b_total')
                model.add(a == sum(x[sid, d, 'early'] for d in range(n)))
                model.add(b == sum(x[sid, d, 'late'] for d in range(n)))
                ab_totals.append((sid, a, b))
            if nt != 'none':
                total = model.new_int_var(0, n, sid + '_night_total')
                model.add(total == sum(x[sid, d, 'night'] for d in range(n)))
                night_totals.append(total)
                night_total_by_sid[sid] = total

    placement_costs = []
    # 配置の仕上げだけで評価する。集中が残っても必須違反にはしない。
    if not relax_wishes and (optimize or allow_staffing_shortfall):
        if p.get('periodBalance'):
            def period_cost():
                return period_balance.build(model, n, x, {'night': night_total_by_sid, 'overtime': overtime_total_by_sid})
            if quality_first:
                placement_costs.append(period_cost)
            else:
                quality.append(period_cost())
        def night_cost():
            return distribution_build(model, p, x, night_total_by_sid)

        if quality_first and p['nightGapSpacing']:
            placement_costs.append(night_cost)
        else:
            quality.append(night_cost())
        if p['overtimeSpacing']:
            def spacing_cost():
                return OVERTIME_DISTRIBUTION_WEIGHT * overtime_spacing.placement_cost(model, n, x, overtime_total_by_sid)
            if quality_first:
                # 必要人数・残業回数を計算中は、まだ使わない配置用の変数を作らない。
                placement_costs.append(spacing_cost)
            else:
                quality.append(spacing_cost())
        else:
            quality.append(overtime_distribution_build(model, p, x, overtime_total_by_sid))

    def placement_addend():
        return sum(cost() for cost in placement_costs)
    night_spread = 0
    if night_totals:
        high, low = model.new_int_var(0, n, 'night_high'), model.new_int_var(0, n, 'night_low')
        model.add_max_equality(high, night_totals)
        model.add_min_equality(low, night_totals)
        night_spread = high - low
        quality.append((100 * len(p['staff']) + 1) * night_spread)
    # 夜勤の端数優先（中間ルール）：目安（優先する人は基準＋1、ほかは基準）を超えた夜勤の数。
    # 夜勤未配置を許す旧来の下書きと、おまかせ（入口で設定を除去）では使わない。
    night_excess = []
    remainder_plan = night_remainder_plan(p) if not allow_night_shortfall and holiday_plan is None else None
    if remainder_plan:
        staff_by_id = {st['id']: st for st in p['staff']}
        for sid, fair in remainder_plan['fair'].items():
            over = model.new_int_var(0, n, sid + '_night_over')
            model.add(over >= night_total_by_sid[sid] - fair)
            night_excess.append(over)
            # 1人ずつの夜勤の最大回数を、表を狭めない補助の上限として加える（最少の証明を速くするため）。
            most = max_nights(p, staff_by_id[sid])
            if most < n:
                model.add(night_total_by_sid[sid] <= most)

    if ab_totals:
        def percentage(a, b, maximum, name):
            days = model.new_int_var(0, maximum, name + '_days')
            denominator = model.new_int_var(1, max(1, maximum), name + '_denominator')
            percent = model.new_int_var(0, 100, name + '_percent')
            model.add(days == a + b)
            model.add_max_equality(denominator, [1, days])
            # 1%単位で四捨五入。A残・明け・公休は分母に含めない。
            model.add_division_equality(percent, 200 * a + days, 2 * denominator)
            return days, percent
        _, target = percentage(sum(a for _, a, _ in ab_totals),
                               sum(b for _, _, b in ab_totals), n * len(ab_totals), 'ab_pool')
        for sid, a, b in ab_totals:
            days, percent = percentage(a, b, n, sid + '_ab')
            active = model.new_bool_var(sid + '_ab_active')
            model.add(days >= 1).only_enforce_if(active)
            model.add(days == 0).only_enforce_if(active.Not())
            difference = model.new_int_var(0, 100, sid + '_ab_difference')
            model.add_abs_equality(difference, percent - target)
            deviation = model.new_int_var(0, 100, sid + '_ab_deviation')
            model.add(deviation == difference).only_enforce_if(active)
            model.add(deviation == 0).only_enforce_if(active.Not())
            quality.append(deviation)

    reduced = []
    shortfalls = []
    surpluses = []
    night_missing = []
    shortfall_cap = 0
    for d in range(n):
        dt = p['start'] + timedelta(days=d)
        night_count = sum(x[st['id'], d, 'night'] for st in p['staff'])
        if night_soft:
            missing_night = model.new_bool_var(f'missing_night_{d}')
            model.add(night_count + missing_night == 1)
            night_missing.append(missing_night)
            if allow_night_shortfall:
                shortfalls.append(missing_night)
                shortfall_cap += 1
        else:
            required(night_count == 1, f'night_{d}', f'{dt}の夜勤1人')
        counts_required = p['dailyRequiredStaff'].get(d + 1, p['requiredStaff'])
        can_reduce = dt.weekday() == 6 and d + 1 not in p['dailyRequiredStaff'] and p['maxReducedSundays'] > 0
        relax = model.new_bool_var(f'reduced_{d}') if can_reduce else 0
        if can_reduce:
            reduced.append(relax)
        for j, t in enumerate((420, 600, 1065)):
            count = sum(x[st['id'], d, k] for st in p['staff'] for k in SHIFTS if covers(st, k, t))
            need = counts_required[j]
            target = need - (relax if j in p['sundayReductionSlots'] and need > 0 else 0)
            surplus = model.new_int_var(0, len(p['staff']), f'surplus_{d}_{t}')
            model.add_max_equality(surplus, [0, count - need])
            surpluses.append(surplus)
            if allow_staffing_shortfall:
                missing = model.new_int_var(0, need, f'shortfall_{d}_{t}')
                model.add(count + missing >= target)
                shortfalls.append(missing)
                shortfall_cap += need
            else:
                required(count >= target, f'coverage_{d}_{t}', f'{dt} {t // 60:02}:{t % 60:02}の必要人数{need}人')
    required(sum(reduced) <= p['maxReducedSundays'], 'sundays', f'日曜の選択した時間帯を各1人減らせる日は月{p["maxReducedSundays"]}日以内')
    max_extra = model.new_int_var(-n, n, 'max_extra_off')
    min_extra = model.new_int_var(-n, n, 'min_extra_off')
    if compared_extra_off:
        model.add_max_equality(max_extra, compared_extra_off)
        model.add_min_equality(min_extra, compared_extra_off)
    else:
        model.add(max_extra == 0)
        model.add(min_extra == 0)
    required(max_extra - min_extra <= p['maxExtraOffSpread'], 'fairness', f'余分な公休の差は{p["maxExtraOffSpread"]}日以内')
    if _repair_reference is None and rest_forbidden and not relax_wishes and (not allow_rule_exceptions or holiday_plan is not None):
        # 厳密な作成とおまかせでは、連休なしは必ず守る条件。
        required(sum(rest_forbidden) == 0, 'no_consecutive_rest', '連休なしの職員に連休を作らない')
    if _repair_reference is None and isolated and not relax_wishes and not allow_rule_exceptions:
        required(sum(isolated) == 0, 'isolated_work', '公休に挟まれた1日だけの出勤を作らない')
    if _repair_reference is None and rest_streaks and not relax_wishes and not allow_rule_exceptions:
        required(sum(rest_streaks) == 0, 'rest_streak', '希望休だけの並びを除き、公休は3連休まで')
    rest_spread_excess = None
    if len(rest_counts) >= 2:
        # 連休の回数の差が1回を超えた分。
        high_rest, low_rest = model.new_int_var(0, n, 'rest_count_high'), model.new_int_var(0, n, 'rest_count_low')
        model.add_max_equality(high_rest, rest_counts)
        model.add_min_equality(low_rest, rest_counts)
        rest_gap = model.new_int_var(-1, n, 'rest_count_gap')
        model.add(rest_gap == high_rest - low_rest - 1)
        rest_spread_excess = model.new_int_var(0, n, 'rest_count_excess')
        model.add_max_equality(rest_spread_excess, [0, rest_gap])
        if not allow_rule_exceptions:
            # 厳密な作成では必ず守る条件。
            required(rest_spread_excess <= limits[None, 'rest_balance'], 'rest_balance', '連休の設定をした人どうしの連休の回数の差は1回以内')
    if night_excess and not relax_wishes and not allow_rule_exceptions:
        # 厳密な作成では、夜勤の端数は必ず優先する人へ（避けられない分を除く）。
        allowance = remainder_plan['allowance']
        if _repair_reference is not None and any(limits[sid, 'night_remainder'] for sid in remainder_plan['fair']):
            # 許容端数の範囲内なら誰が担当してもよい。超える場合だけ各人の以前の件数を適用。
            extra = model.new_bool_var('')
            model.add(sum(night_excess) <= allowance).only_enforce_if(extra.Not())
            for sid, over in zip(remainder_plan['fair'], night_excess):
                model.add(over <= limits[sid, 'night_remainder']).only_enforce_if(extra)
            allowance = max(allowance, sum(limits[sid, 'night_remainder'] for sid in remainder_plan['fair']))
        required(sum(night_excess) <= allowance, 'night_remainder', '夜勤の端数は優先する人へ')
    if _repair_reference is not None:
        # 通常の配置評価・仕上げを通さず、変更数の評価と独立検査で返す。
        if _diagnostic is not None:
            # 診断は調整と同じ必須条件を使い、対象の例外を減らせるかだけを試す。
            return _diagnostic(model, x, surpluses, cycle_excess, preference_misses, night_totals, overtime_scaled)
        from .adjustment import finish_model
        return finish_model(model, p, x, raw, _repair_reference, requested_seconds, seed, _deadline, limits, assumptions, changed_boundary)
    if relax_wishes:
        if _deadline is not None:
            seconds = max(.000001, min(seconds, _deadline - time.monotonic() - .15))
        # 理由調べでは、連休なしの例外も中間ルールと同じく最後に許す。
        return _explain(model, dropped, night_missing, rule_violations + rest_forbidden + night_excess + isolated + rest_streaks, len(p['staff']) * 4 * n + len(isolated) + len(rest_streaks), seconds, seed, rest_shortfalls)
    overtime_range = 0
    if overtime_scaled:
        # 換算した回数の最大と最小の差。普通の人だけの月は「回数の差」そのもの。
        bottom, top = (0, holiday_plan.balance_bound) if holiday_plan is not None else score_bounds(p, ot_scales)
        high_ot, low_ot = model.new_int_var(bottom, top, 'ot_high'), model.new_int_var(bottom, top, 'ot_low')
        model.add_max_equality(high_ot, overtime_scaled)
        model.add_min_equality(low_ot, overtime_scaled)
        overtime_range = high_ot - low_ot
    initial_metric = metrics(p, initial_assignments) if initial_assignments is not None else None
    before_metric = initial_metric
    repaired_initial = False
    initial_shortage = sum(e['required'] - e['actual'] for e in initial_errors
                           if e['code'] in ('coverage', 'night_coverage'))
    preserved_night_spread = None
    if resume is not None and resume.get('historyPolicy') != history_policy:
        resume = dict(resume, stage='conditions', idle=0, proven={}, proofValues={})
    preserved_extra = initial_metric['commonExtraDaysOff'] if initial_metric is not None and resume is None else None
    if resume is not None:
        preserved_extra = resume.get('preservedCommonExtraDaysOff')
        if 'preservedCommonExtraDaysOff' not in resume:
            # 旧通信の証明は、追加公休を維持した範囲かどうか分からない。
            resume = dict(resume, proven={}, proofValues={})
        if preserved_extra is not None and (initial_metric is None or initial_metric['commonExtraDaysOff'] < preserved_extra):
            return {'status': 'INVALID_INPUT', 'errors': ['維持する追加公休と、比較する元の表が一致しません。']}
    if preserved_extra is not None:
        # 全員に配れている追加公休を、残業削減のために取り上げない。
        # 改善の最初に決めた日数を、通信をまたいでも維持する。
        # 新規作成の途中の表ではnullを引き継ぎ、たまたま増えた公休を固定しない。
        model.add(min_extra >= preserved_extra)
    missed_count = sum(preference_misses)
    preference_cost = missed_count
    if severe_reference is not None and not relax_wishes:
        period_balance.constrain_misses(model, p, x, missed_count, len(preference_misses))
        preference_cost = 0
    elif reference is not None:
        # 月全体で基準+1件までを同列にし、同じ月内配分なら未達が少ない表を採用する。
        preference_cost = model.new_int_var(0, len(preference_misses), 'preference_over_limit')
        model.add_max_equality(preference_cost, [0, missed_count - reference - 1])
    if p.get('periodBalance'):
        quality.append(missed_count)

    def preference_priority(count, rows):
        if severe_reference is not None and not relax_wishes:
            if count <= reference + 1:
                return 0
            return max(0, count - reference - period_balance.extra_misses_allowed(
                severe_reference, period_balance.severe_staff(p, rows)))
        return count if reference is None else max(0, count - reference - 1)

    shortage_weight = weights(p)[1]
    objective = None
    if optimize or allow_staffing_shortfall:
        minor = ((max_extra - min_extra) * minor_unit(p)
                 + sum(overtime_squares) + sum(quality))
        terms = (sum(overtime_totals), sum(surpluses), overtime_range, n - min_extra, minor)
        objective = sum(term * weight for term, weight in zip(terms, weights(p)[0]))
    # 第1段階は小さな整数だけで優先順を確定する。
    # 不足合計 → 未配置夜勤 → 希望休の夜勤後配置 → 夜勤回数の差。
    # 下位項の最大値より1大きい係数なので、上位の1件を下位で逆転できない。
    balance_nights = bool(night_totals and objective is not None)
    preference_weight = n + 1 if balance_nights else 1
    # A残の1サイクル1回は人数不足のすぐ下（人数不足を減らすためだけに2回目を許す）。
    # 係数は希望休の件数を取り出す計算（preference_weight の倍数・余り）を崩さない値。
    cycle_weight = (len(preference_misses) + 1) * preference_weight
    gap_weight = (cycle_cap + 1) * cycle_weight if cycle_excess else cycle_weight
    shortage_priority_weight = (n + 1 if allow_night_shortfall else 1) * gap_weight
    night_gaps = sum(v for v in shortfalls if v.name.startswith('missing_night_'))
    priority = (sum(shortfalls) * shortage_priority_weight + night_gaps * gap_weight
                + sum(cycle_excess) * cycle_weight
                + preference_cost * preference_weight
                + (night_spread if balance_nights else 0))
    # 中間ルールの違反は人数不足より上。係数は下位全体の上限より大きく、
    # 希望休の件数を取り出す計算（gap_weight の倍数）を崩さない値にする。
    lower_max = (shortfall_cap * shortage_priority_weight + n * gap_weight + cycle_cap * cycle_weight
                 + len(preference_misses) * preference_weight + n)
    balance_weight = 0
    if rest_spread_excess is not None and allow_rule_exceptions and holiday_plan is None:
        # 連休の回数の差は人数不足より上・連勤などの例外より下。夜勤の端数のように証明した最少で固定すると、
        # 人数不足が出る月に条件段階が悪い所で行き詰まる回があった（偽名データの長期休暇の例で不足14・16、
        # 固定しなければ5〜7）。そのため最少の証明は先に行い、その値は表の採用の確認に使い、探索中は優先順位で守る。
        balance_weight = (lower_max // gap_weight + 1) * gap_weight
        priority = rest_spread_excess * balance_weight + priority
        lower_max += n * balance_weight
    violation_weight = 0
    if rule_violations:
        violation_weight = (lower_max // gap_weight + 1) * gap_weight
        priority = sum(rule_violations) * violation_weight + priority
    has_priority = bool(preference_misses or shortfalls or balance_nights or rule_violations or cycle_excess or balance_weight)

    def balance_of(a):
        found = rest_balance_report(p, a) if balance_weight else None
        return found['excess'] if found else 0

    def cycle_excess_of(a):
        found = overtime_cycle_report(p, a)
        return found['excess'] if found else 0
    def extract(solver):
        return {st['id']: {str(d + 1): next(k for k in SHIFTS if solver.value(x[st['id'], d, k]))
                           for d in range(n)} for st in p['staff']}

    def priority_of(a):
        errors = validate(raw, a)
        shortage = sum(e['required'] - e['actual'] for e in errors if e['code'] in ('coverage', 'night_coverage'))
        gaps = sum(e['required'] - e['actual'] for e in errors if e['code'] == 'night_coverage')
        return (exceptions_of(errors) * violation_weight
                + balance_of(a) * balance_weight
                + shortage * shortage_priority_weight + gaps * gap_weight
                + cycle_excess_of(a) * cycle_weight
                + preference_priority(len(preference_report(p, a)['unmet']), a) * preference_weight
                + (metrics(p, a)['nightSpread'] if balance_nights else 0))

    initial_priority = priority_of(initial_assignments) if initial_metric is not None else None

    def decode_bound(bound, assignments):
        """条件段階の下限から、例外と人数不足の理論上の最少を取り出す（例外が下限に達している場合のみ）。"""
        if bound is None or not math.isfinite(bound):
            return None, None
        b = int(math.floor(bound + 1e-6))
        errors = validate(raw, assignments)
        found_exceptions = exceptions_of(errors)
        exceptions_bound = b // violation_weight if violation_weight else 0
        if exceptions_bound != found_exceptions:
            return exceptions_bound, None
        rest = b - found_exceptions * violation_weight
        if balance_weight:
            found_balance = balance_of(assignments)
            if rest // balance_weight != found_balance:
                return exceptions_bound, None
            rest -= found_balance * balance_weight
        return exceptions_bound, max(0, rest // shortage_priority_weight)
    # 通常作成の続きでは、例外のない元表そのものが各段階の下限0の証拠になる。
    # 過去の証明は信用せず、現条件で同時に成立しない場合・時間切れは従来の順で解く。
    zero_proven = False
    zero_seconds = 0
    if (quality_first and p['overtimeGapTiers'] and _deadline is not None and allow_rule_exceptions
            and holiday_plan is None and _repair_reference is None and initial_assignments is not None
            and (isolated or rest_streaks) and search_budget(seconds) >= 1
            and not initial_errors):
        started = time.monotonic()
        totals = [sum(terms) for terms in (rest_forbidden, rule_violations, night_excess, isolated, rest_streaks) if terms]
        if rest_spread_excess is not None:
            totals.append(rest_spread_excess)
        zero_proven = _confirm_zero_exceptions(model, x, initial_assignments, totals, min(.5, search_budget(seconds)))
        zero_seconds = time.monotonic() - started
        seconds = max(.000001, seconds - zero_seconds)

    rest_minimum = rest_proof_seconds = None
    if zero_proven and rest_forbidden:
        rest_minimum = rest_proof_seconds = 0
        model.add(sum(rest_forbidden) <= 0)
    elif rest_forbidden and allow_rule_exceptions and holiday_plan is None:
        # 連休なしは「見つけられなかった」では破らない。まず連休の数だけを最小化し、最少回数を証明してから上限として固定する。
        # 普通は0回の表がすぐ見つかり、その場で0回が最少と確定する（以後は連休を作らない）。
        total_rest = sum(rest_forbidden)
        model.minimize(total_rest)
        if initial_assignments is not None:
            for (sid, d, shift), variable in x.items():
                model.add_hint(variable, int(initial_assignments[sid][str(d + 1)] == shift))
        proof = cp_model.CpSolver()
        proof.parameters.max_time_in_seconds = search_budget(min(REST_PROOF_SECONDS, seconds))
        proof.parameters.random_seed = seed
        proof.parameters.num_search_workers = SEARCH_WORKERS
        proof_status = proof.solve(model)
        model.clear_hints()
        rest_proof_seconds = proof.wall_time
        if proof_status == cp_model.OPTIMAL:
            rest_minimum = int(round(proof.objective_value))
            model.add(total_rest <= rest_minimum)
        elif proof_status != cp_model.INFEASIBLE:
            # 最少回数を確かめられないまま例外を入れた表は出さない。画面は別の探し方で続きを計算する。
            return {'status': 'UNKNOWN', 'seconds': round(rest_proof_seconds, 3), 'boundaryComplete': p['boundaryComplete'],
                    'timing': {'mode': 'quality' if quality_first else 'full', 'maxSeconds': requested_seconds, 'reason': 'rest_unconfirmed'},
                    'search': {'stages': [], 'done': False, 'continueRecommended': True, 'resume': None, 'reason': 'rest_unconfirmed'},
                    'explanation': '連休なしの設定を守れるか、時間内に確認できませんでした。不可能と判定したわけではありません。'}
        seconds = max(.000001, seconds - rest_proof_seconds)
    def use_proof_candidate(proof):
        # 旧表が上位の最少件数を満たさないとき、下位の目的値や証明を制約に持ち込まない。
        nonlocal initial_assignments, initial_metric, initial_shortage, initial_priority, repaired_initial, resume
        initial_assignments = extract(proof)
        initial_metric = metrics(p, initial_assignments)
        initial_shortage = sum(e['required'] - e['actual'] for e in validate(raw, initial_assignments)
                               if e['code'] in ('coverage', 'night_coverage'))
        initial_priority = priority_of(initial_assignments)
        repaired_initial = True
        resume = None

    rule_minimum = night_minimum = night_proof_seconds = None
    if zero_proven and night_excess:
        rule_minimum = night_minimum = night_proof_seconds = 0
        model.add(sum(rule_violations) <= 0)
        model.add(sum(night_excess) <= 0)
    elif night_excess and allow_rule_exceptions:
        # 夜勤は毎日1人なので実際の超過の合計は最大n。連勤・逆日勤の1件を
        # 端数の改善で相殺できない重みにし、この順で両方の最少を一度に証明する。
        total_rules, total_over = sum(rule_violations), sum(night_excess)
        model.minimize(total_rules * (n + 1) + total_over)
        if initial_assignments is not None:
            for (sid, d, shift), variable in x.items():
                model.add_hint(variable, int(initial_assignments[sid][str(d + 1)] == shift))
        proof = cp_model.CpSolver()
        proof.parameters.max_time_in_seconds = search_budget(min(REST_PROOF_SECONDS, seconds))
        proof.parameters.random_seed = seed
        proof.parameters.num_search_workers = SEARCH_WORKERS
        proof_status = proof.solve(model)
        model.clear_hints()
        night_proof_seconds = proof.wall_time
        if proof_status == cp_model.OPTIMAL or (proof_status == cp_model.FEASIBLE and proof.objective_value == 0):
            rule_minimum = int(proof.value(total_rules))
            night_minimum = int(proof.value(total_over))
            model.add(total_rules <= rule_minimum)
            model.add(total_over <= night_minimum)
            if initial_assignments is not None:
                errors = validate(raw, initial_assignments)
                if (exceptions_of(errors) != rule_minimum
                        or night_remainder_report(p, initial_assignments)['excess'] != night_minimum
                        or (rest_minimum is not None and rest_exception_count(errors) != rest_minimum)):
                    use_proof_candidate(proof)
        elif proof_status != cp_model.INFEASIBLE:
            return {'status': 'UNKNOWN', 'seconds': round(night_proof_seconds + (rest_proof_seconds or 0), 3), 'boundaryComplete': p['boundaryComplete'],
                    'timing': {'mode': 'quality' if quality_first else 'full', 'maxSeconds': requested_seconds, 'reason': 'night_remainder_unconfirmed'},
                    'search': {'stages': [], 'done': False, 'continueRecommended': True, 'resume': None, 'reason': 'night_remainder_unconfirmed'},
                    'explanation': '連勤・日勤の種類と夜勤端数の例外の最少回数を、時間内に確認できませんでした。不可能と判定したわけではありません。'}
        seconds = max(.000001, seconds - night_proof_seconds)
    balance_minimum = balance_proof_seconds = None
    balance_strict = False
    if zero_proven and rest_spread_excess is not None:
        balance_minimum = balance_proof_seconds = 0
        balance_strict = True
    elif rest_spread_excess is not None and allow_rule_exceptions:
        # 連休の回数の差も「見つけられなかった」では破らない。中間ルールの中では一番最後
        # （連休なし・夜勤の端数は固定済み。連勤・日勤の種類の例外0件の範囲で先に確かめる）。
        strict = model.new_bool_var('rest_balance_without_exceptions')
        if rule_violations:
            model.add(sum(rule_violations) == 0).only_enforce_if(strict)
        balance_proof_seconds, proof_status = 0, cp_model.UNKNOWN
        attempts = ([True] if rule_violations and rule_minimum is None else []) + [False]
        for without_exceptions in attempts:
            budget = search_budget(min(REMAINDER_STRICT_SECONDS if without_exceptions and len(attempts) > 1 else REST_PROOF_SECONDS,
                                       REST_PROOF_SECONDS - balance_proof_seconds, seconds - balance_proof_seconds))
            if budget <= 0.01:
                break
            model.minimize(rest_spread_excess)
            model.clear_assumptions()
            if without_exceptions:
                model.add_assumptions([strict])
            if initial_assignments is not None:
                for (sid, d, shift), variable in x.items():
                    model.add_hint(variable, int(initial_assignments[sid][str(d + 1)] == shift))
            proof = cp_model.CpSolver()
            proof.parameters.max_time_in_seconds = budget
            proof.parameters.random_seed = seed
            proof.parameters.num_search_workers = SEARCH_WORKERS
            proof_status = proof.solve(model)
            model.clear_hints()
            model.clear_assumptions()
            balance_proof_seconds += proof.wall_time
            if proof_status == cp_model.OPTIMAL:
                balance_minimum = int(round(proof.objective_value))
                # 連勤などの例外0件の範囲で確かめた最少なら、表は必ずこの値に届く（例外は差より上の優先順位）。
                balance_strict = rule_minimum is not None or without_exceptions or not rule_violations
                break
        if balance_minimum is None and proof_status != cp_model.INFEASIBLE:
            return {'status': 'UNKNOWN', 'seconds': round(balance_proof_seconds + (rest_proof_seconds or 0) + (night_proof_seconds or 0), 3),
                    'boundaryComplete': p['boundaryComplete'],
                    'timing': {'mode': 'quality' if quality_first else 'full', 'maxSeconds': requested_seconds, 'reason': 'rest_balance_unconfirmed'},
                    'search': {'stages': [], 'done': False, 'continueRecommended': True, 'resume': None, 'reason': 'rest_balance_unconfirmed'},
                    'explanation': '連休の回数の差を1回以内にできるか、時間内に確認できませんでした。不可能と判定したわけではありません。'}
        seconds = max(.000001, seconds - balance_proof_seconds)
    isolated_minimum = isolated_proof_seconds = None
    streak_minimum = None
    isolated_scope = isolated_scope_value = None
    if (isolated or rest_streaks) and allow_rule_exceptions:
        # 上位の例外数→連休差→1日だけの出勤→3連休超過を、人数不足を含めずに確かめる。
        # 時間切れの正の値は採用しない。最少を証明した上位条件の範囲でのみ例外を許す。
        isolated_unit = len(isolated) + 1
        balance_term = rest_spread_excess if balance_weight else 0
        streak_unit = len(rest_streaks) + 1
        isolated_scope = (sum(rule_violations) * (n + 1) * isolated_unit + balance_term * isolated_unit + sum(isolated)) * streak_unit + sum(rest_streaks)
        def arrangement_of(a):
            errors = validate(raw, a)
            return ((exceptions_of(errors) * (n + 1) * isolated_unit
                     + balance_of(a) * isolated_unit + isolated_count(p, a)) * streak_unit
                    + streak_count(p, a))
    if zero_proven:
        # まとめて確認した時間は最後の段階だけに計上する。上位の例外と連休差もこの式に含む。
        isolated_proof_seconds = zero_seconds
        isolated_scope_value = 0
        isolated_minimum = 0 if isolated else None
        streak_minimum = 0 if rest_streaks else None
        model.add(isolated_scope <= 0)
    elif isolated_scope is not None:
        model.minimize(isolated_scope)
        if initial_assignments is not None:
            for (sid, d, shift), variable in x.items():
                model.add_hint(variable, int(initial_assignments[sid][str(d + 1)] == shift))
        proof = cp_model.CpSolver()
        proof.parameters.max_time_in_seconds = search_budget(max(.000001, min(seconds, ISOLATED_PROOF_SECONDS if isolated else REST_STREAK_PROOF_SECONDS, REST_STREAK_PROOF_SECONDS if rest_streaks else ISOLATED_PROOF_SECONDS)))
        proof.parameters.random_seed = seed
        proof.parameters.num_search_workers = SEARCH_WORKERS
        proof_status = proof.solve(model)
        model.clear_hints()
        isolated_proof_seconds = proof.wall_time + zero_seconds
        if proof_status == cp_model.OPTIMAL or (proof_status == cp_model.FEASIBLE and proof.objective_value == 0):
            isolated_scope_value = int(round(proof.objective_value))
            isolated_minimum = int(proof.value(sum(isolated))) if isolated else None
            streak_minimum = int(proof.value(sum(rest_streaks))) if rest_streaks else None
            model.add(isolated_scope <= isolated_scope_value)
            if initial_assignments is not None and arrangement_of(initial_assignments) != isolated_scope_value:
                use_proof_candidate(proof)
        elif proof_status != cp_model.INFEASIBLE:
            return {'status': 'UNKNOWN', 'seconds': round(isolated_proof_seconds + (rest_proof_seconds or 0) + (night_proof_seconds or 0) + (balance_proof_seconds or 0), 3),
                    'boundaryComplete': p['boundaryComplete'],
                    'search': {'stages': [], 'done': False, 'continueRecommended': True, 'resume': None, 'reason': 'rest_streak_unconfirmed' if rest_streaks else 'isolated_work_unconfirmed'},
                    'explanation': ('3連休までのルールを守れるか' if rest_streaks else '1日だけの出勤を避けられるか') + '、時間内に確認できませんでした。不可能と判定したわけではありません。'}
        seconds = max(.000001, seconds - proof.wall_time)
    if has_priority:
        model.minimize(priority)
        if initial_priority is not None:
            model.add(priority <= initial_priority)
    elif objective is not None:
        model.minimize(objective)
        if initial_assignments is not None:
            model.add(objective <= quality_value(p, initial_assignments) + initial_shortage * shortage_weight)
    if initial_assignments is not None:
        for (sid, d, shift), variable in x.items():
            model.add_hint(variable, int(initial_assignments[sid][str(d + 1)] == shift))
    def new_solver(limit):
        solver = cp_model.CpSolver()
        limit = search_budget(limit)
        solver.parameters.max_time_in_seconds = max(.000001, min(limit, _deadline - time.monotonic() - .1)) if _deadline is not None else limit
        solver.parameters.random_seed = seed
        solver.parameters.num_search_workers = ((_workers or (SEARCH_WORKERS if holiday_plan is None and _deadline is None else 4))
                                                if allow_staffing_shortfall else 1)
        return solver
    if holiday_plan is not None:
        return holiday_plan.run(model, p, new_solver, extract, priority=priority,
                                exceptions=sum(rule_violations), shortage=sum(shortfalls),
                                overtime=sum(overtime_totals), balance=overtime_range,
                                surplus=sum(surpluses), minor=minor,
                                extra_spread=max_extra - min_extra, common_extra=min_extra,
                                preference=sum(preference_misses), night_spread=night_spread if balance_nights else 0)
    if _deadline is not None:
        seconds = search_budget(seconds) if p['nightGapSpacing'] else max(.000001, min(seconds, _deadline - time.monotonic() - .15))
    stop_rule = min_seconds is not None
    search_start, tracker = time.monotonic(), _FirstSolution()
    if stop_rule and initial_assignments is not None:
        # 検査済みの元の表も候補。新しい表が見つからなくても早く返せる。
        tracker.first = search_start
    stopped_early, first_seconds = False, None
    priority_proven, priority_value = False, None
    phase_seconds, phase_candidate, lower_bound = 0, None, None
    # 時間内に最少を証明できなければ、見つかった表の件数を維持して改善する。
    # 第2段階だけが最適でも全体の最適・希望件数の最少とは説明しない。
    solver = new_solver(seconds)
    quality_result = None
    period_seconds_used = 0
    if quality_first:
        def refine(rows, budget):
            return overtime_spacing.refine_placement(model, p, x, rows, new_solver, extract, budget)

        def rank_of(rows):
            return table_rank(p, rows, validate(raw, rows))

        if (improvement_pass and reference is not None and resume is None and initial_metric
                and initial_metric.get('periodBalancePenalty') and preference_misses and seconds >= 5):
            start = time.monotonic()
            focused = period_balance.refine_requests(model, p, x, initial_assignments,
                                                     sum(surpluses), missed_count, new_solver, extract,
                                                     min(22, seconds * .45))
            if focused is not initial_assignments and rank_of(focused) < rank_of(initial_assignments):
                initial_assignments = focused
                initial_metric = metrics(p, focused)
                initial_priority = priority_of(focused)
            period_seconds_used = time.monotonic() - start
            seconds = max(.000001, seconds - period_seconds_used)

        resume_fields = {
            'preservedCommonExtraDaysOff': preserved_extra,
            **({'overtimeSpacing': True} if p['overtimeSpacing'] else {}),
            **({'abDistribution': True} if p['abDistribution'] else {}),
            **({'staffingTargetFirst': True} if p['staffingTargetFirst'] else {}),
            **({'restBalancePolicy': 'actual-rest-1'} if p['restCountBalance'] else {}),
            **({'nightDistributionPolicy': night_policy} if night_policy else {}),
            **({'optimizationPolicy': current_policy} if needs_policy else {}),
            **({'overtimeDistributionPolicy': overtime_policy} if overtime_policy else {}),
            **({'nightConsecutivePolicy': 'exclude-night-1'} if p['excludeNightFromConsecutive'] else {}),
            **({'restStreakPolicy': streak_policy} if streak_policy else {}),
            **({'exactOvertime': exact_overtime} if exact_overtime else {}),
            **({'noThreeEarlyStaff': early_streak_staff} if early_streak_staff else {}),
            **({'isolatedWorkPolicy': isolated_policy} if isolated_policy else {}),
            **({'historyPolicy': history_policy} if history_policy else {}),
        }
        quality_result = quality_search(model, p, seconds=seconds, priority=priority if has_priority else None,
                                        objective=objective, placement_addend=placement_addend if placement_costs else None,
                                        refine_placement=refine if p['overtimeSpacing'] else None, overtime=sum(overtime_totals),
                                        surplus=sum(surpluses) if p['staffingTargetFirst'] else None,
                                        overtime_spread=overtime_range if overtime_scaled else None,
                                        new_solver=new_solver, extract=extract, priority_of=priority_of,
                                        initial_assignments=initial_assignments, resume=resume,
                                        pause_after_conditions=_pause_after_conditions,
                                        idle_seconds={'placement': 120} if improvement_pass else None,
                                        **({'rank_of': rank_of} if p['nightGapSpacing'] else {}))
        if quality_result['info'].get('resume') is not None:
            quality_result['info']['resume'].update(resume_fields)
        solver, status = quality_result['solver'], quality_result['status']
        phase_candidate = quality_result['candidate']
        if status == cp_model.INFEASIBLE and phase_candidate is not None:
            return {'status': 'VALIDATION_FAILED', 'errors': ['配置改善の検査を完了できませんでした。確認済みの表は変更していません。']}
        priority_proven, priority_value = quality_result['priorityProven'], quality_result['priorityValue']
        lower_bound, elapsed = quality_result['lowerBound'], quality_result['seconds']
        if initial_priority is not None and phase_candidate is not None and priority_of(phase_candidate) == initial_priority:
            preserved_night_spread = initial_metric['nightSpread']
    elif has_priority:
        if objective is not None:
            # 表が出ない間は全上限まで探す。最初の表が出れば残り時間を配置改善へ回す。
            phase_min, phase_after = min(seconds / 3, 15), min(3, seconds / 4)
            if stop_rule:
                phase_min, phase_after = min(phase_min, min_seconds), min(phase_after, after_first)
                if initial_assignments is not None:
                    # この段階で候補が出なくても元の表を返す。全体の終了条件を守る。
                    phase_min, phase_after = min_seconds, after_first
            status, phase_stopped, first_seconds = _solve_with_stop_rule(
                solver, model, phase_min, phase_after, tracker=tracker, start=search_start)
        elif stop_rule:
            status, stopped_early, first_seconds = _solve_with_stop_rule(
                solver, model, min_seconds, after_first, tracker=tracker, start=search_start)
        else:
            status = solver.solve(model)
        phase_seconds = solver.wall_time
        if status in (cp_model.FEASIBLE, cp_model.OPTIMAL):
            phase_candidate = extract(solver)
            priority_value = int(solver.value(priority))
            priority_proven = status == cp_model.OPTIMAL
            model.add(priority == priority_value)
            if objective is not None:
                model.minimize(objective)
                if initial_priority == priority_value:
                    model.add(objective <= quality_value(p, initial_assignments))
                    model.add(night_spread <= initial_metric['nightSpread'])
                    preserved_night_spread = initial_metric['nightSpread']
                    if metrics(p, phase_candidate)['nightSpread'] > preserved_night_spread:
                        phase_candidate = initial_assignments
                model.clear_hints()
                for (sid, d, shift), variable in x.items():
                    model.add_hint(variable, int(phase_candidate[sid][str(d + 1)] == shift))
                # 第2段階が時間切れなら、その段階の比較上限を守る表を返す。
                if (initial_priority == priority_value
                        and quality_value(p, phase_candidate) > quality_value(p, initial_assignments)):
                    phase_candidate = initial_assignments
                early_deadline = (max(search_start + min_seconds, tracker.first + after_first)
                                  if stop_rule and tracker.first is not None else None)
                if early_deadline is not None and time.monotonic() >= early_deadline:
                    # 第1段階の表を返す。配置の最適性までは証明していない。
                    status, stopped_early = cp_model.FEASIBLE, True
                    elapsed = phase_seconds
                else:
                    solver = new_solver(max(0.000001, seconds - (time.monotonic() - search_start)))
                    if stop_rule:
                        status, stopped_early, first_seconds = _solve_with_stop_rule(
                            solver, model, min_seconds, after_first, tracker=tracker, start=search_start)
                    else:
                        status = solver.solve(model)
                    lower_bound = solver.best_objective_bound
                    if status == cp_model.UNKNOWN:
                        status = cp_model.FEASIBLE
                    elif status in (cp_model.FEASIBLE, cp_model.OPTIMAL):
                        phase_candidate = extract(solver)
                    else:
                        return {'status': 'VALIDATION_FAILED', 'errors': ['配置改善の計算を確認できませんでした。元の表は変更していません。']}
                    elapsed = phase_seconds + solver.wall_time
                if not priority_proven:
                    status = cp_model.FEASIBLE
            else:
                elapsed = phase_seconds
        else:
            elapsed = phase_seconds
            if stop_rule and objective is not None:
                stopped_early = phase_stopped
    else:
        if stop_rule:
            status, stopped_early, first_seconds = _solve_with_stop_rule(
                solver, model, min_seconds, after_first, tracker=tracker, start=search_start)
        else:
            status = solver.solve(model)
        elapsed = solver.wall_time
        lower_bound = solver.best_objective_bound
    # 連休なし・夜勤端数・連休差・勤務の並びの最少判定時間も、通信をまたぐ累計予算へ返す。
    # 探索予算から引くだけでは、画面がその時間を数えず8分の上限を超えて続けてしまう。
    elapsed += period_seconds_used + (rest_proof_seconds or 0) + (night_proof_seconds or 0) + (balance_proof_seconds or 0) + (isolated_proof_seconds or 0)
    result = {'status': solver.status_name(status), 'seconds': round(elapsed, 3), 'boundaryComplete': p['boundaryComplete'], 'historyVerification': p['historyVerification'], 'optimized': optimize}
    reason = ('early_return' if stopped_early else 'optimal' if status == cp_model.OPTIMAL
              else 'infeasible' if status == cp_model.INFEASIBLE
              else 'time_limit' if elapsed >= requested_seconds - 0.1 else 'completed')
    result['timing'] = {'mode': 'quality' if quality_first else 'adaptive' if stop_rule else 'full', 'maxSeconds': requested_seconds, 'reason': reason}
    if quality_result is not None:
        result['search'] = quality_result['info']
    if stop_rule and not quality_first:
        result['stopRule'] = {'minSeconds': min_seconds, 'afterFirst': after_first, 'stoppedEarly': stopped_early, 'firstSolutionSeconds': first_seconds}
    keep_previous = status == cp_model.UNKNOWN and initial_assignments is not None
    if keep_previous:
        result['status'] = 'FEASIBLE'
        if comparison_assignments is not None and initial_assignments != comparison_assignments and not repaired_initial:
            result['explanation'] = '月内の偏りを改善した検査済みの表を採用しました。'
        elif repaired_initial:
            result['explanation'] = '勤務の並びの例外を減らした検査済みの表を保持しました。'
        else:
            result.update(previousKept=True, explanation='改善を時間内に確認できなかったため、検査済みの元の表を保持しました。')
    if status == cp_model.INFEASIBLE:
        result['conflictGroups'] = [assumptions[i] for i in solver.sufficient_assumptions_for_infeasibility() if i in assumptions]
        result['explanation'] = '列挙した条件群は同時に成立しません。最小の原因集合とは限りません。'
        return result
    if status not in (cp_model.FEASIBLE, cp_model.OPTIMAL) and not keep_previous:
        result['explanation'] = '時間内に成立する表を確認できませんでした。不可能と判定したわけではありません。'
        return result
    assignments = initial_assignments if keep_previous else phase_candidate if phase_candidate is not None else extract(solver)
    before_polish = assignments
    finish_by = time.monotonic() + finishing_seconds
    if _deadline is not None:
        finish_by = min(finish_by, _deadline)
    refinements = []
    if quality_first and p.get('periodBalance') and spacing_seconds:
        def balance_periods(p, rows, budget):
            def accept(previous, candidate):
                errors = validate(raw, candidate)
                if any(not permitted_shortfall(e) for e in errors) or (errors and not allow_staffing_shortfall):
                    return False
                return table_rank(p, candidate, errors) < rank_of(previous)
            return period_balance.polish(p, rows, budget, accept)
        period_seconds = spacing_seconds / 2
        refinements.append((balance_periods, period_seconds))
        spacing_seconds -= period_seconds
    refinements.extend([(overtime_spacing.polish, spacing_seconds), (ab_distribution.polish, ab_seconds)])
    for polish, limit in refinements:
        if not limit:
            continue
        started = time.monotonic()
        budget = limit if _deadline is None else min(limit, _deadline - started)
        if budget <= 0:
            break
        refined = polish(p, assignments, budget)
        elapsed += time.monotonic() - started
        if severe_reference is not None and refined is not assignments and preference_priority(
                len(preference_report(p, refined)['unmet']), refined):
            refined = assignments
        if p['overtimeGapTiers'] and refined is not assignments:
            violates_gap = any(e['code'].startswith('overtime_gap_') for e in validate(raw, refined))
            over_preference_limit = (severe_reference is None and reference is not None and
                                     len(preference_report(p, refined)['unmet']) >
                                     max(reference + 1, len(preference_report(p, assignments)['unmet'])))
            if violates_gap or over_preference_limit or (quality_first and rank_of(refined) >= rank_of(assignments)):
                refined = assignments
        if refined is not assignments and result.pop('previousKept', False):
            result.pop('explanation', None)
        assignments = refined
    if night_seconds:
        started = time.monotonic()
        deadline = started + night_seconds if _deadline is None else min(started + night_seconds, _deadline)
        if started < deadline:
            polished = _polish_nights(raw, p, assignments, deadline, allow_staffing_shortfall, permitted_shortfall)
            if severe_reference is None or polished is assignments or not preference_priority(
                    len(preference_report(p, polished)['unmet']), polished):
                assignments = polished
            elapsed += time.monotonic() - started
    # 通常作成の仕上げで余った時間だけ使う。仮配分・診断・指定調整では実行しない。
    if (quality_first and not relax_wishes and _repair_reference is None and _holiday_plan is None
            and p['nightGapSpacing'] and p['overtimeSpacing'] and p['overtimeGapTiers'] and p.get('periodBalance')):
        started = time.monotonic()
        deadline = min(finish_by, started + .2)
        if started < deadline:
            accept = _checked_swap(raw, p, deadline, allow_staffing_shortfall, permitted_shortfall)
            refined = interval_spacing.polish(p, assignments, deadline, accept)
            # 初回の成立表だけ。既存の交換が使わなかった時間枠で、日勤・公休を介した交換も試す。
            if (_new_creation and not improvement_pass and not any(p['adjustments'].values())
                    and time.monotonic() < deadline and not validate(raw, refined)):
                refined = interval_spacing.rotate(p, refined, deadline, accept)
            if refined is not assignments and (severe_reference is None or not preference_priority(
                    len(preference_report(p, refined)['unmet']), refined)):
                assignments = refined
            elapsed += time.monotonic() - started
    result['seconds'] = round(elapsed, 3)
    if p['nightGapSpacing'] and assignments != before_polish:
        if keep_previous:
            result.pop('previousKept', None)
            result.pop('explanation', None)
        if quality_result is not None:
            reconcile_proofs(quality_result, p, before_polish, assignments,
                             placement_improved=rank_of(assignments) < rank_of(before_polish))
            if quality_result['info'].get('resume') is not None:
                quality_result['info']['resume'].update(resume_fields)
            priority_proven, priority_value = quality_result['priorityProven'], quality_result['priorityValue']
            lower_bound, status = quality_result['lowerBound'], quality_result['status']
        elif quality_value(p, before_polish) != quality_value(p, assignments):
            lower_bound = None
            if status == cp_model.OPTIMAL:
                status = cp_model.FEASIBLE
        if not keep_previous:
            result['status'] = solver.status_name(status)
        if status != cp_model.OPTIMAL and result['timing']['reason'] == 'optimal':
            result['timing']['reason'] = 'completed'
    if result['timing']['reason'] == 'completed' and elapsed >= requested_seconds - 0.1:
        result['timing']['reason'] = 'time_limit'
    preferences = preference_report(p, assignments)
    actual_preference_cost = preference_priority(len(preferences['unmet']), assignments)
    if severe_reference is not None and not relax_wishes and actual_preference_cost:
        return {'status': 'VALIDATION_FAILED', 'errors': ['夜勤後の希望休と月内配分が追加改善の許容範囲を超えました。']}
    if has_priority and not keep_previous and actual_preference_cost != (priority_value // preference_weight) % (len(preference_misses) + 1):
        return {'status': 'VALIDATION_FAILED', 'errors': ['希望休の確認結果が計算と一致しません。']}
    preferences['minimumUnmetProven'] = bool(not preferences['unmet'] or (reference is None and priority_proven))
    result['nightRestPreferences'] = preferences
    result['preferencePriorityProven'] = priority_proven
    errors = validate(raw, assignments)
    hard_errors = [e for e in errors if not permitted_shortfall(e)]
    if errors and (not allow_staffing_shortfall or hard_errors):
        return {'status': 'VALIDATION_FAILED', 'errors': errors, 'seconds': result['seconds']}
    rest_count = rest_exception_count(errors)
    if rest_count and (rest_minimum is None or rest_count > rest_minimum):
        # 連休なしの例外は、証明した最少回数を超えては採用しない（元の表を保持した場合も含む）。
        return {'status': 'UNKNOWN', 'seconds': result['seconds'], 'boundaryComplete': p['boundaryComplete'],
                'search': {'stages': [], 'done': False, 'continueRecommended': True, 'resume': None, 'reason': 'rest_unconfirmed'},
                'explanation': '連休なしの例外が最少と確認できない表は採用しません。'}
    if rest_minimum is not None:
        result['noConsecutiveRest'] = {'minimum': rest_minimum, 'proven': True, 'seconds': round(rest_proof_seconds, 3)}
    remainder = night_remainder_report(p, assignments) if remainder_plan else None
    if remainder is not None:
        if night_minimum is not None and (remainder['excess'] != night_minimum
                                         or exceptions_of(errors) != rule_minimum):
            # 証明した最少を超える端数の表は採用しない（元の表を保持した場合も含む）。
            return {'status': 'UNKNOWN', 'seconds': result['seconds'], 'boundaryComplete': p['boundaryComplete'],
                    'search': {'stages': [], 'done': False, 'continueRecommended': True, 'resume': None, 'reason': 'night_remainder_unconfirmed'},
                    'explanation': '連勤・日勤の種類と夜勤端数の例外が最少と確認できない表は採用しません。'}
        result['nightRemainder'] = {'priorityStaff': remainder['priority'], 'base': remainder['base'],
                                    'extras': remainder['extras'], 'counts': remainder['counts'],
                                    'excess': remainder['excess'], 'allowance': remainder['allowance'],
                                    'exceptions': remainder['exceptions'], 'proven': night_minimum is not None,
                                    'seconds': round(night_proof_seconds, 3) if night_proof_seconds is not None else None}
        if remainder['exceptions']:
            result['nightRemainderExceptions'] = remainder['exceptions']
    balance = rest_balance_report(p, assignments)
    if balance is not None:
        if balance['excess'] and (balance_minimum is None or (balance['excess'] > balance_minimum and balance_strict)):
            # 証明した最少を超える連休の差の表は採用しない（元の表を保持した場合も含む）。
            # 連勤などの例外を許して確かめた最少は、例外を減らす表では届かないことがあるので、そのときは採用して未確認と表示する。
            return {'status': 'UNKNOWN', 'seconds': result['seconds'], 'boundaryComplete': p['boundaryComplete'],
                    'search': {'stages': [], 'done': False, 'continueRecommended': True, 'resume': None, 'reason': 'rest_balance_unconfirmed'},
                    'explanation': '連休の回数の差が最少と確認できない表は採用しません。'}
        result['restBalance'] = dict(balance, proven=balance_minimum is not None and balance['excess'] <= balance_minimum,
                                     seconds=round(balance_proof_seconds, 3) if balance_proof_seconds is not None else None)
        if balance['excess']:
            result['restBalanceExceptions'] = balance['excess']
    singles, streaks = isolated_count(p, assignments), streak_count(p, assignments)
    if isolated_scope_value is not None:
        scope = arrangement_of(assignments)
        if scope != isolated_scope_value:
            return {'status': 'UNKNOWN', 'seconds': result['seconds'], 'boundaryComplete': p['boundaryComplete'],
                    'search': {'stages': [], 'done': False, 'continueRecommended': True, 'resume': None,
                               'reason': 'rest_streak_unconfirmed' if rest_streaks else 'isolated_work_unconfirmed'},
                    'explanation': '勤務の並びの例外が最少と確認できない表は採用しません。'}
    if isolated_minimum is not None:
        result['isolatedWork'] = {'minimum': isolated_minimum, 'count': singles, 'proven': True, 'policy': ISOLATED_POLICY,
                                  'seconds': round(isolated_proof_seconds, 3)}
    if singles:
        result['isolatedWorkExceptions'] = singles
    if streak_minimum is not None or (p['maxConsecutiveOff'] and not rest_streaks):
        result['restStreak'] = {'limit': 3, 'minimum': streak_minimum or 0, 'count': streaks, 'proven': True,
                                'policy': STREAK_POLICY, 'seconds': round(isolated_proof_seconds or 0, 3)}
    if streaks:
        result['restStreakExceptions'] = streaks
    cycles = overtime_cycle_report(p, assignments)
    if cycles is not None:
        # 1サイクルに2回目となったA残は、人数不足を減らすためだけに入る。条件段階の証明があれば、その人数不足での最少。
        result['overtimeCycles'] = dict(cycles, minimumProven=bool(priority_proven or not cycles['excess']))
        result['overtimeCycleExcess'] = cycles['excess']
    exceptions = [e for e in errors if rule_exception(e)]
    if exceptions:
        # 中間ルールの例外は、守ると表が作れない分だけ。人数不足とは別に一覧で返す。
        # 連休なしの例外も一覧に入れるが、回数は restExceptionCount に分けて数える（最初に最少を証明済み）。
        result['ruleExceptions'] = exceptions
        result['exceptionCount'] = exception_count(p, exceptions)
        result['exceptionsProvenMinimum'] = bool(rule_minimum is not None or priority_proven or not result['exceptionCount'])
        if rest_count:
            result['restExceptionCount'] = rest_count
            result['restExceptionsProvenMinimum'] = True
    is_draft = any(not rule_exception(e) for e in errors)
    if is_draft:
        result['solverStatus'] = result['status']
        result['status'] = 'DRAFT'
        result['unmetConditions'] = errors
        result['staffingShortfallTotal'] = sum(e['required'] - e['actual'] for e in errors if e['code'] in ('coverage', 'night_coverage'))
        result['nightShortfallTotal'] = sum(e['required'] - e['actual'] for e in errors if e['code'] == 'night_coverage')
        result['daytimeShortfallTotal'] = result['staffingShortfallTotal'] - result['nightShortfallTotal']
        result['shortfallProvenMinimum'] = priority_proven if has_priority else status == cp_model.OPTIMAL
        result['explanation'] = '人数不足のある下書きです。希望休・希望勤務・勤務資格・実際の夜勤後公休は守っています。'
    if quality_result is not None and not keep_previous and (initial_assignments is None or resume is not None):
        # 「理論上あと何か所減る可能性があるか」の表示用。追加公休を固定した改善計算では出さない。
        exceptions_bound, shortfall_bound = decode_bound(quality_result.get('priorityBound'), assignments)
        if exceptions_bound is not None and allow_rule_exceptions:
            result['exceptionLowerBound'] = exceptions_bound
        if shortfall_bound is not None and is_draft:
            result['shortfallLowerBound'] = min(shortfall_bound, result['staffingShortfallTotal'])
    result['assignments'] = assignments
    if any(st['minConsecutiveRest'] for st in p['staff']):
        result['consecutiveRest'] = rest_report(p, assignments)
    result['validationErrors'] = errors
    result['verificationScope'] = ('DRAFT_' if is_draft else '') + ('WITH_HISTORY' if p['boundaryComplete'] else 'PERIOD_ONLY')
    extras = {st['id']: sum(k == 'off' for k in assignments[st['id']].values()) - st['monthlyDaysOff'] for st in p['staff']}
    fixed_off_staff = [st['id'] for st in p['staff'] if st['fixedDaysOff']]
    excluded_off_staff = list(dict.fromkeys(p['fairnessExcludedStaff'] + fixed_off_staff))
    compared = [sid for sid in extras if sid not in excluded_off_staff]
    compared_values = [extras[sid] for sid in compared]
    spread = max(compared_values) - min(compared_values) if compared_values else 0
    result['fairness'] = {'extraDaysOff': extras, 'comparedStaff': compared, 'excludedStaff': excluded_off_staff, 'spread': spread, 'limit': p['maxExtraOffSpread'], 'spreadProvenOptimal': spread == 0, 'provenOptimal': optimize and status == cp_model.OPTIMAL}
    result['optimizationPolicy'] = current_policy
    result['allocation'] = metrics(p, assignments)
    if p['abDistribution']:
        result['allocation']['abDistributionPenalty'] = ab_distribution.penalty(p, assignments)
    if p['nightDistribution']:
        result['nightDistribution'] = distribution_report(p, assignments)
    if p['overtimeDistribution']:
        result['overtimeDistribution'] = overtime_distribution_report(p, assignments)
    result['allocation']['minimumOvertimeProven'] = bool(quality_result['overtimeProven'] if quality_result is not None
                                                       else (optimize or allow_staffing_shortfall) and status == cp_model.OPTIMAL)
    allocation = result['allocation']
    ot_counts = allocation['overtimeByStaff']
    ot_total = allocation['overtimeTotal']
    ot_spread = allocation['overtimeSpread']
    proportional = allocation['overtimeProportional']
    # 歓迎設定がある場合は、上限・比率・0回を含めた正確な算術下限と照合する。
    arithmetic = arithmetic_proven(allocation)
    spread_proven = bool(arithmetic or
                         (quality_result['overtimeSpreadProven'] if quality_result is not None
                          else (optimize or allow_staffing_shortfall) and status == cp_model.OPTIMAL))
    profiles = {st['id']: overtime_profile(p, st) for st in p['staff'] if st['id'] in ot_counts}
    result['overtimeFairness'] = {
        'byStaff': ot_counts, 'total': ot_total, 'spread': ot_spread,
        'balance': allocation['overtimeBalance'],
        'idealSpread': None if proportional else allocation['overtimeIdealBalance'],
        'minimumSpreadProven': spread_proven,
        # 出勤できる日数が少なく、比率で比べた人（出勤できる日数・普通の日数・A残の上限）。
        'proportionalStaff': {sid: {'availableDays': v['available'], 'normalDays': v['normal'], 'cap': v['cap']}
                              for sid, v in profiles.items() if v['proportional']},
        'scope': ('FIXED_STAFFING_NIGHT_REST_NIGHT_BALANCE_SURPLUS_AND_OVERTIME_TOTAL'
                  if p['staffingTargetFirst'] else 'FIXED_STAFFING_NIGHT_REST_NIGHT_BALANCE_AND_OVERTIME_TOTAL'),
        'reason': 'balanced' if arithmetic else 'constraints' if spread_proven else 'not_proven',
    }
    if preference_active(p):
        result['overtimeFairness'].update(
            preferenceApplied=True,
            preferenceByStaff={st['id']: st['overtimePreference'] for st in p['staff'] if st['id'] in ot_counts},
            idealBalance=allocation['overtimeIdealBalance'])
    if redistribute:
        allocation['fixedOvertimeDistribution'] = False
    elif p['overtimeGapTiers']:
        # 配置探索は職員別の回数を固定している。探索段階の証明を別配分に広げない。
        allocation['fixedOvertimeDistribution'] = True
        lower = fixed_total_lower_bound(p, ot_scales, sum(ot_counts.values()))
        reached = allocation['overtimeBalance'] == lower
        result['overtimeFairness'].update(
            fixedDistributionMinimumProven=spread_proven,
            arithmeticLowerBound=lower, minimumSpreadProven=reached,
            scope='FIXED_OVERTIME_TOTAL' if reached else 'FIXED_OVERTIME_BY_STAFF',
            reason='balanced' if reached else 'fixed_distribution')
        if not proportional:
            result['overtimeFairness']['idealSpread'] = lower
        if preference_active(p):
            result['overtimeFairness']['idealBalance'] = lower
        if not reached and 'search' in result:
            result['search']['majorQualityReady'] = False
    if has_priority:
        result['allocation']['minimumOvertimeScope'] = ('WITH_FIXED_STAFFING_NIGHT_REST_NIGHT_BALANCE_AND_SURPLUS'
                                                       if p['staffingTargetFirst'] else 'WITH_FIXED_STAFFING_NIGHT_REST_AND_NIGHT_BALANCE')
    result['allocation']['preservedCommonExtraDaysOff'] = preserved_extra
    if not preference_misses and result.get('staffingShortfallTotal', 0) < initial_shortage:
        preserved_night_spread = None
    result['allocation']['preservedNightSpread'] = preserved_night_spread
    night_counts = {st['id']: sum(v == 'night' for v in assignments[st['id']].values())
                    for st in p['staff'] if st['type'] != 'part' and st['nightShiftType'] != 'none'}
    if night_counts:
        # 配置済み日数には希望の例外夜勤も含める。比較するのは通常の配分対象者だけ。
        filled = sum(shift == 'night' for row in assignments.values() for shift in row.values())
        ideal_spread = int(sum(night_counts.values()) % len(night_counts) != 0)
        spread = max(night_counts.values()) - min(night_counts.values())
        proven = balance_nights and (priority_proven or spread == ideal_spread)
        result['nightFairness'] = {'byStaff': night_counts, 'spread': spread,
                                  'idealSpread': ideal_spread, 'filledNights': filled,
                                  'minimumSpreadProven': bool(proven),
                                  'priorityProven': priority_proven,
                                  'scope': 'FIXED_STAFFING_AND_NIGHT_REST_PRIORITY',
                                  'reason': 'balanced' if spread == ideal_spread else
                                            'constraints' if proven else 'not_proven'}
    if before_metric is not None:
        result['allocation']['before'] = before_metric
        result['allocation']['overtimeReducedBy'] = before_metric['overtimeTotal'] - result['allocation']['overtimeTotal']
    result['carryForward'] = {}
    for sid, row in assignments.items():
        next_days = ['nightOff', 'off'] if row[str(n)] == 'night' else ['off'] if row[str(n)] == 'nightOff' else []
        result['carryForward'][sid] = {
            'history': [row[str(d)] for d in range(n - 6, n + 1)],
            'nextDay': next_days[0] if next_days else None,
            'nextDays': next_days,
        }
    if optimize or allow_staffing_shortfall:
        result['objective'] = quality_value(p, assignments) + result.get('staffingShortfallTotal', 0) * shortage_weight
        if not keep_previous and lower_bound is not None:
            result['bestBound'] = lower_bound
            if has_priority:
                result['bestBoundScope'] = 'FIXED_STAFFING_AND_NIGHT_BALANCE_PRIORITY'
        if comparison_assignments is not None and p['nightGapSpacing']:
            result['improved'] = table_rank(p, assignments, errors, allocation=allocation,
                                            cycle_excess=result.get('overtimeCycleExcess', 0),
                                            night_rest_preferences=preferences) < table_rank(
                                                p, comparison_assignments, validate(raw, comparison_assignments))
        elif initial_assignments is not None:
            old_quality = quality_value(p, initial_assignments) + initial_shortage * shortage_weight
            new_priority = (result.get('exceptionCount', 0) * violation_weight
                            + result.get('restBalanceExceptions', 0) * balance_weight
                            + result.get('staffingShortfallTotal', 0) * shortage_priority_weight
                            + result.get('nightShortfallTotal', 0) * gap_weight
                            + result.get('overtimeCycleExcess', 0) * cycle_weight
                            + preference_priority(len(preferences['unmet']), assignments) * preference_weight
                            + (result['allocation']['nightSpread'] if balance_nights else 0))
            old_score = (initial_priority, old_quality)
            new_score = (new_priority, result['objective'])
            if p['overtimeSpacing']:
                starting = dict(initial_metric)
                if p['abDistribution']:
                    starting['abDistributionPenalty'] = ab_distribution.penalty(p, initial_assignments)
                old_score = (initial_priority, allocation_rank(starting))
                new_score = (new_priority, allocation_rank(allocation))
            elif p['abDistribution'] and old_score == new_score:
                old_score += (ab_distribution.penalty(p, initial_assignments),)
                new_score += (result['allocation']['abDistributionPenalty'],)
            result['improved'] = repaired_initial or old_score > new_score
    if p['overtimeSpacing'] and (allocation.get('periodBalancePenalty') or allocation.get('fourOvertimePairs') or any(allocation['overtimeSpacingProfile']) or allocation.get('overtimeDistributionPenalty')
                                 or allocation['overtimeCrowding'] or allocation['overtimeEmptySections'] or allocation['overtimeOffsetExcess']):
        # 主探索が最適でも、勤務日を固定した仕上げは全勤務表を通した最少証明ではない。
        status_key = 'solverStatus' if is_draft else 'status'
        if result[status_key] == 'OPTIMAL':
            result[status_key] = 'FEASIBLE'
            result['timing']['reason'] = 'completed'
            if result.get('search', {}).get('reason') == 'confirmed':
                result['search']['reason'] = 'spacing_unconfirmed'
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('input', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--seconds', type=float, default=15)
    parser.add_argument('--feasibility-only', action='store_true')
    args = parser.parse_args()
    raw = json.loads(args.input.read_text(encoding='utf-8-sig'))
    result = solve(raw, args.seconds, optimize=not args.feasibility_only)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(result['status'], result.get('seconds'), result.get('verificationScope', ''))


if __name__ == '__main__':
    main()
