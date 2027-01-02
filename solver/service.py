"""ローカル・公開環境で同じ入力検査を通す。個人名や表をログに記録しない。"""
import time
from . import overtime_retry
from .period_balance import severe_staff
from .engine import SEARCH_WORKERS, solve
from .input_data import OVERTIME_MONTHLY_LIMIT, normalize, overtime_profile
from .overtime_preference import active as preference_active
from .validator import fixed_gap_conflicts, fixed_overtime_gaps, validate
from .night_preferences import report
from .night_distribution import report as distribution_report
from .quality_search import STAGES
from .rest_blocks import report as rest_report
from .isolated_work import count as isolated_count, POLICY as ISOLATED_POLICY
from .rest_streak import count as streak_count, POLICY as STREAK_POLICY
from .table_rank import table_rank

ADAPTIVE_MIN_SECONDS = 15
ADAPTIVE_AFTER_FIRST = 10
DIAGNOSIS_SECONDS = 20


def needs_four_overtimes(p, st):
    # 中1日が確定した人は少なくとも4回必要。上限不足・3連続は回数を増やしても解消しない。
    if st.get('overtimeExact') is not None or overtime_profile(p, st)['cap'] < 4:
        return False
    gaps = fixed_overtime_gaps(p, st['id'])
    return bool(gaps) and all(len(days) == 2 for days in gaps)


def dispatch(payload, *, _deadline=None):
    if not isinstance(payload, dict) or not isinstance(payload.get('input'), dict):
        return {'status': 'INVALID_INPUT', 'errors': ['職員と対象期間を確認してください。']}
    # 期限は従来の monotonic 基準。集計は Windows でも短時間を測れる時計で入力検査から計る。
    measured_from = time.perf_counter()
    raw = payload['input']
    try:
        p = normalize(raw)
        if len(p['staff']) > 40:
            raise ValueError('40人以内で指定してください。')
        if payload.get('mode') not in (None, 'normal'):
            raise ValueError('公休おまかせは終了しました。通常の公休表をご利用ください。')
        if 'manualOverrides' in payload and payload.get('action') != 'validate':
            raise ValueError('手直しの例外は完成表の確認でのみ指定できます。')
        if payload.get('action') == 'inspect':
            from .exception_analysis import inspect_issue
            return inspect_issue(payload, p, _deadline)
        if payload.get('action') == 'adjust':
            from .adjustment import adjust
            return adjust(payload, _deadline=_deadline)
        if payload.get('action') == 'validate':
            errors = validate(raw, payload.get('assignments'), manual_overrides=payload.get('manualOverrides'))
            result = {'status': 'INVALID' if errors else 'VALID', 'validationErrors': errors, 'boundaryComplete': p['boundaryComplete'], 'historyVerification': p['historyVerification']}
            if not any(e['code'] == 'structure' for e in errors):
                result['nightRestPreferences'] = report(p, payload['assignments'])
                if p['nightGapSpacing']:
                    result['nightDistribution'] = distribution_report(p, payload['assignments'])
                if p['maxConsecutiveOff']:
                    count = streak_count(p, payload['assignments'])
                    result['restStreak'] = {'limit': 3, 'count': count, 'proven': count == 0, 'policy': STREAK_POLICY}
                if any(st['avoidIsolatedWork'] for st in p['staff']):
                    count = isolated_count(p, payload['assignments'])
                    result['isolatedWork'] = {'count': count, 'proven': count == 0, 'policy': ISOLATED_POLICY}
                if any(st['minConsecutiveRest'] for st in p['staff']):
                    result['consecutiveRest'] = rest_report(p, payload['assignments'])
            return result
        seconds = payload.get('seconds', 15)
        if type(seconds) not in (int, float) or not 0 < seconds <= 60:
            raise ValueError('計算時間は1〜60秒にしてください。')
        # adaptive：上限まで探すが、15秒たち、かつ最初の表から10秒たった時点で返す。
        adaptive = payload.get('adaptive', False)
        if type(adaptive) is not bool:
            raise ValueError('adaptive は true か false で指定してください。')
        quality_first = payload.get('qualityFirst', False)
        if type(quality_first) is not bool:
            raise ValueError('qualityFirst は true か false で指定してください。')
        # seed：時間内に見つからなかったとき、探す順番を変えて再計算するための値。
        seed = payload.get('seed', 1)
        if type(seed) is not int or not 1 <= seed <= 1000:
            raise ValueError('seed は1〜1000の整数で指定してください。')
        allow_shortfall = payload.get('allowStaffingShortfall', False)
        if type(allow_shortfall) is not bool:
            raise ValueError('allowStaffingShortfall は true か false で指定してください。')
        allow_night_shortfall = payload.get('allowNightShortfall', False)
        if type(allow_night_shortfall) is not bool or (allow_night_shortfall and not allow_shortfall):
            raise ValueError('夜勤未配置は人数不足の下書きでのみ指定できます。')
        # 中間ルール：連勤上限・連勤＋1・日勤の種類（許可した人のみ）を、守ると作れないときだけ最小限破る。
        allow_exceptions = payload.get('allowRuleExceptions', False)
        if type(allow_exceptions) is not bool or (allow_exceptions and not allow_shortfall):
            raise ValueError('allowRuleExceptions は人数不足を許す作成でのみ true にできます。')
        resume = check_resume(payload.get('resume'), quality_first)
    except (ValueError, TypeError) as exc:
        return {'status': 'INVALID_INPUT', 'errors': [str(exc)]}
    # 通常作成は不足許可でも早期終了。追加計算は adaptive=false で上限まで改善する。
    rule = {'min_seconds': min(ADAPTIVE_MIN_SECONDS, seconds), 'after_first': ADAPTIVE_AFTER_FIRST} if adaptive and not quality_first else {}
    if quality_first:
        rule['quality_first'] = True
    if quality_first and payload.get('improvementPass') is True:
        rule['improvement_pass'] = True
    if resume is not None:
        rule['resume'] = resume
    if _deadline is not None:
        rule['_deadline'] = _deadline
    initial = payload.get('initialAssignments')
    new_creation = (raw.get('firstUnsharedRoster') is True and quality_first
                    and allow_shortfall and not allow_night_shortfall
                    and initial is None and resume is None and not payload.get('improvementPass')
                    and not any(p['adjustments'].values()) and 'plannedOvertime' not in raw)
    planned = None
    requested_seconds = seconds
    started = time.monotonic()

    def finish(result):
        # 仮配分だけで終了した場合も、入力検査から応答までの経過時間を一度だけ数える。
        if p['overtimeGapTiers']:
            elapsed = time.perf_counter() - measured_from
            # 呼び出し側は0秒を計測不能とみなし、要求枠を全て消費する。
            result['seconds'] = max(.001, round(elapsed, 3))
            if 'timing' in result:
                result['timing']['maxSeconds'] = requested_seconds
        return result

    if p['overtimeGapTiers']:
        deadline = min(_deadline or float('inf'), started + seconds)
        rule['_workers'] = SEARCH_WORKERS if _deadline is None else 4
        eligible = [st for st in p['staff'] if st['type'] != 'part' and st['canOvertime']]
        minimum_four = [st['id'] for st in eligible if needs_four_overtimes(p, st)]
        # 多めの希望があるときは、勤務日と配分を同じモデルで決める。
        # 保存表は比較元にだけ使い、旧版の仮固定内の証明は引き継がない。
        redistribute = quality_first and preference_active(p) and 'plannedOvertime' not in raw
        planned = (resume or {}).get('plannedOvertime')
        if redistribute and planned is not None:
            planned = None
            rule.pop('resume', None)
        elif not redistribute and planned is None:
            rule.pop('resume', None)
        if planned is not None and set(planned) != {st['id'] for st in eligible}:
            return {'status': 'INVALID_INPUT', 'errors': ['途中再開する残業配分が職員と一致しません。']}
        if not redistribute and planned is None:
            baseline = initial
            if baseline is None and any(st.get('overtimeExact') is None for st in eligible):
                # 必ず中1日になる人の下限だけ先に反映し、他の人と一緒に配分を決める。
                # 仮配分の勤務・証明は公開せず、配置時に全員の間隔を検査する。
                allocation = solve(dict(raw, overtimeGapTiers=False, periodBalance=False), seconds=seconds / 2, seed=seed,
                                   quality_first=True, allow_staffing_shortfall=allow_shortfall,
                                   allow_night_shortfall=allow_night_shortfall, allow_rule_exceptions=allow_exceptions,
                                   _deadline=min(deadline, started + seconds / 2), _workers=rule['_workers'],
                                   _minimum_four=minimum_four)
                baseline = allocation.get('assignments')
                if baseline is None:
                    if minimum_four and allocation['status'] == 'INFEASIBLE':
                        allocation['overtimeGapMinimumStaff'] = minimum_four
                    return finish(allocation)
            if baseline is not None and any(e['code'] == 'structure' for e in validate(raw, baseline)):
                return {'status': 'INVALID_INPUT', 'errors': ['比較する元の表の形式を確認してください。']}
            planned = {st['id']: st['overtimeExact'] if st.get('overtimeExact') is not None else
                       list(baseline[st['id']].values()).count('overtime') for st in eligible}
            initial = baseline
        if planned is not None:
            raw = dict(raw, plannedOvertime=planned)
        if initial is not None and any(e['code'].startswith('overtime_gap_') or e['code'] == 'overtime_count'
                                       for e in validate(raw, initial)):
            initial = None
        seconds = max(.000001, deadline - time.monotonic())
        _deadline = deadline
        rule['_deadline'] = deadline
        if not quality_first and adaptive:
            rule.update(min_seconds=min(ADAPTIVE_MIN_SECONDS, seconds), after_first=min(ADAPTIVE_AFTER_FIRST, seconds))
    # 追加改善の起点は検査済みの表。再計算で許容件数を積み増さない。
    previous_severe = p.pop('periodSevereReference', None)
    if 'periodSevereReference' in raw:
        raw = dict(raw)
        raw.pop('periodSevereReference')
    if (rule.get('improvement_pass') and p.get('periodBalance') and p['nightGapSpacing']
            and p['overtimeSpacing'] and initial) and not any(
            e['code'] == 'structure' for e in validate(raw, initial)):
        unmet = len(report(p, initial)['unmet'])
        previous = p.get('periodPreferenceReference')
        reference = unmet if previous is None else min(unmet, previous)
        raw = dict(raw, periodPreferenceReference=reference)
        p['periodPreferenceReference'] = reference
        if p.get('periodPreferenceTrade'):
            # 未達の基準が下がった時だけ、新しい比較元の偏り人数を記録する。
            if previous is None or previous_severe is None or unmet < previous:
                previous_severe = severe_staff(p, initial)
            p['periodSevereReference'] = raw['periodSevereReference'] = previous_severe
    elif 'periodPreferenceReference' in raw:
        raw = {key: value for key, value in raw.items() if key != 'periodPreferenceReference'}
        p.pop('periodPreferenceReference', None)
    if new_creation and p['overtimeGapTiers']:
        rule['_new_creation'] = True
        if planned is not None and len(set(planned.values())) > 1:
            rule['_pause_after_conditions'] = lambda rows: overtime_retry.alternatives(p, planned, validate(raw, rows))
    result = solve(raw, seconds=seconds, seed=seed, initial_assignments=initial, allow_staffing_shortfall=allow_shortfall, allow_night_shortfall=allow_night_shortfall, allow_rule_exceptions=allow_exceptions, **rule)
    if '_pause_after_conditions' in rule and result.get('status') == 'DRAFT' and result.get('daytimeShortfallTotal'):
        # 別配分では前の表・探索段階・下限・証明を一切渡さず、条件から計算し直す。
        def solve_plan(trial, budget):
            return solve(trial, seconds=budget, seed=seed, quality_first=True,
                         allow_staffing_shortfall=True, allow_rule_exceptions=allow_exceptions,
                         _workers=rule['_workers'], _new_creation=rule['_new_creation'],
                         _deadline=min(deadline, time.monotonic() + budget))
        result, planned = overtime_retry.retry(p, raw, result, deadline, solve_plan)
    if rule.get('improvement_pass') and payload.get('compareInitial') is True and payload.get('initialAssignments') and result.get('status') != 'INVALID_INPUT':
        rows = payload['initialAssignments']
        result['initialRank'] = initial_rank(raw, p, rows)
    if result.get('status') == 'INFEASIBLE' and planned is not None:
        result['fixedGapConflicts'] = fixed_gap_conflicts(p, planned)
    if result.get('status') == 'INFEASIBLE' and allow_shortfall and not result.get('fixedGapConflicts'):
        # 作れないときだけ、夜勤の未配置日数や外す希望・固定を優先順に減らした候補を調べる。
        diagnostic_seconds = min(DIAGNOSIS_SECONDS, seconds, max(0, _deadline - time.monotonic()) if _deadline is not None else DIAGNOSIS_SECONDS)
        if diagnostic_seconds > .01:
            result['diagnosis'] = solve(raw, seconds=diagnostic_seconds, seed=seed, allow_staffing_shortfall=True,
                                        allow_rule_exceptions=allow_exceptions, relax_wishes=True, _deadline=_deadline)
    if p['overtimeGapTiers'] and minimum_four:
        if result.get('assignments') and 'allocation' in result:
            result['allocation']['overtimeGapMinimumStaff'] = minimum_four
        elif result['status'] == 'INFEASIBLE':
            result['overtimeGapMinimumStaff'] = minimum_four
    if planned is not None:
        continuation = (result.get('search') or {}).get('resume')
        if continuation is not None:
            continuation['plannedOvertime'] = planned
        elif result['status'] == 'UNKNOWN':
            result['search'] = dict(result.get('search') or {}, continueRecommended=True,
                                    resume={'stage': 'conditions', 'plannedOvertime': planned})
    return finish(result)


def initial_rank(raw, p, rows):
    # 手編集した表・旧保存表にも、現在の条件で採点した比較元を用意する。
    errors = validate(raw, rows)
    rows = {sid: {str(day): shift for day, shift in row.items()} for sid, row in rows.items()}
    return table_rank(p, rows, errors)


def check_resume(value, quality_first):
    if value is None:
        return None
    if not quality_first or not isinstance(value, dict) or set(value) - {'stage', 'idle', 'proven', 'proofValues', 'preservedCommonExtraDaysOff', 'optimizationPolicy', 'restBalancePolicy', 'nightDistributionPolicy', 'overtimeDistributionPolicy', 'nightConsecutivePolicy', 'historyPolicy', 'isolatedWorkPolicy', 'restStreakPolicy', 'staffingTargetFirst', 'abDistribution', 'overtimeSpacing', 'noThreeEarlyStaff', 'exactOvertime', 'plannedOvertime'}:
        raise ValueError('resume の形式を確認してください。')
    if value.get('stage') not in STAGES:
        raise ValueError('resume.stage を確認してください。')
    idle = value.get('idle', 0)
    if type(idle) not in (int, float) or not 0 <= idle <= 600:
        raise ValueError('resume.idle を確認してください。')
    proven = value.get('proven', {})
    if not isinstance(proven, dict) or set(proven) - set(STAGES) or any(type(v) is not bool for v in proven.values()):
        raise ValueError('resume.proven を確認してください。')
    proof_values = value.get('proofValues', {})
    if (not isinstance(proof_values, dict) or set(proof_values) - set(STAGES)
            or any(not isinstance(values, list) or len(values) != STAGES.index(name) + 1
                   or any(v is not None and (type(v) is not int or v < 0) for v in values)
                   for name, values in proof_values.items())):
        raise ValueError('resume.proofValues を確認してください。')
    planned = value.get('plannedOvertime', {})
    if not isinstance(planned, dict) or any(not isinstance(sid, str) or type(n) is not int or not 0 <= n <= 6
                                            for sid, n in planned.items()):
        raise ValueError('途中再開する残業配分を確認してください。')
    exact = value.get('exactOvertime', {})
    if not isinstance(exact, dict) or any(not isinstance(sid, str) or not sid or type(n) is not int
                                          or not 0 <= n <= OVERTIME_MONTHLY_LIMIT for sid, n in exact.items()):
        raise ValueError('resume.exactOvertime を確認してください。')
    early_staff = value.get('noThreeEarlyStaff', [])
    if not isinstance(early_staff, list) or any(not isinstance(sid, str) or not sid for sid in early_staff):
        raise ValueError('resume.noThreeEarlyStaff を確認してください。')
    if 'overtimeSpacing' in value and type(value['overtimeSpacing']) is not bool:
        raise ValueError('resume.overtimeSpacing を確認してください。')
    if 'abDistribution' in value and type(value['abDistribution']) is not bool:
        raise ValueError('resume.abDistribution を確認してください。')
    if 'staffingTargetFirst' in value and type(value['staffingTargetFirst']) is not bool:
        raise ValueError('resume.staffingTargetFirst を確認してください。')
    extra = value.get('preservedCommonExtraDaysOff')
    if extra is not None and (type(extra) is not int or not 0 <= extra <= 31):
        raise ValueError('resume.preservedCommonExtraDaysOff を確認してください。')
    policy = value.get('restBalancePolicy')
    if policy is not None and (not isinstance(policy, str) or len(policy) > 40):
        raise ValueError('resume.restBalancePolicy を確認してください。')
    optimization_policy = value.get('optimizationPolicy')
    if optimization_policy is not None and (not isinstance(optimization_policy, str) or len(optimization_policy) > 40):
        raise ValueError('resume.optimizationPolicy を確認してください。')
    distribution_policy = value.get('nightDistributionPolicy')
    if distribution_policy is not None and (not isinstance(distribution_policy, str) or len(distribution_policy) > 40):
        raise ValueError('resume.nightDistributionPolicy を確認してください。')
    overtime_distribution_policy = value.get('overtimeDistributionPolicy')
    if overtime_distribution_policy is not None and (not isinstance(overtime_distribution_policy, str) or len(overtime_distribution_policy) > 96):
        raise ValueError('resume.overtimeDistributionPolicy を確認してください。')
    night_consecutive_policy = value.get('nightConsecutivePolicy')
    if night_consecutive_policy is not None and (not isinstance(night_consecutive_policy, str) or len(night_consecutive_policy) > 40):
        raise ValueError('resume.nightConsecutivePolicy を確認してください。')
    history_policy = value.get('historyPolicy')
    if history_policy is not None and (not isinstance(history_policy, str) or len(history_policy) > 40):
        raise ValueError('resume.historyPolicy を確認してください。')
    isolated_policy = value.get('isolatedWorkPolicy')
    if isolated_policy is not None and (not isinstance(isolated_policy, str) or len(isolated_policy) > 40):
        raise ValueError('resume.isolatedWorkPolicy を確認してください。')
    streak_policy = value.get('restStreakPolicy')
    if streak_policy is not None and (not isinstance(streak_policy, str) or len(streak_policy) > 40):
        raise ValueError('resume.restStreakPolicy を確認してください。')
    return {'stage': value['stage'], 'idle': float(idle), 'proven': dict(proven),
            'proofValues': {name: list(values) for name, values in proof_values.items()},
            **({'overtimeSpacing': True} if value.get('overtimeSpacing') else {}),
            **({'plannedOvertime': dict(planned)} if 'plannedOvertime' in value else {}),
            **({'exactOvertime': dict(exact)} if exact else {}),
            **({'noThreeEarlyStaff': early_staff} if early_staff else {}),
            **({'abDistribution': True} if value.get('abDistribution') else {}),
            **({'staffingTargetFirst': True} if value.get('staffingTargetFirst') else {}),
            **({'optimizationPolicy': optimization_policy} if optimization_policy is not None else {}),
            **({'restBalancePolicy': policy} if policy is not None else {}),
            **({'nightDistributionPolicy': distribution_policy} if distribution_policy is not None else {}),
            **({'overtimeDistributionPolicy': overtime_distribution_policy} if overtime_distribution_policy is not None else {}),
            **({'nightConsecutivePolicy': night_consecutive_policy} if night_consecutive_policy is not None else {}),
            **({'historyPolicy': history_policy} if history_policy is not None else {}),
            **({'isolatedWorkPolicy': isolated_policy} if isolated_policy is not None else {}),
            **({'restStreakPolicy': streak_policy} if streak_policy is not None else {}),
            **({'preservedCommonExtraDaysOff': extra} if 'preservedCommonExtraDaysOff' in value else {})}

