"""通常作成を端末から切り離して進めるための検証用ロジック。"""

from .period_balance import extra_misses_allowed


def allocation_rank(m, preference_misses=0):
    ot = m.get('overtimeTotal') or 0
    balance = m.get('overtimeBalance') if m.get('overtimeBalance') is not None else (m.get('overtimeSpread') or 0)
    surplus = m.get('surplusTotal') or 0
    values = [surplus, ot, balance] if m.get('staffingTargetFirst') else [ot, balance, surplus]
    values.append(-(m.get('commonExtraDaysOff') or 0))
    if 'overtimeSpacingProfile' in m:
        values.append(m.get('extraOffSpread') or 0)
        if 'fourOvertimePairs' in m:
            values.append(m['fourOvertimePairs'])
        if 'periodBalanceProfile' in m:
            values.extend(m['periodBalanceProfile'])
            values.append(preference_misses)
        if 'overtimeCrowding' in m:
            values.extend([m['overtimeSpanDeficit'], m['overtimeCrowding']])
        values.extend(m['overtimeSpacingProfile'])
        if 'overtimeEmptySections' in m:
            values.append(m['overtimeEmptySections'])
    values.append(m.get('minor') or 0)
    if 'overtimeSpacingProfile' in m:
        if 'overtimeEmptyThirds' in m:
            values.append(m['overtimeEmptyThirds'])
        values.append(m.get('overtimeDistributionPenalty') or 0)
        if 'overtimeShortGaps' in m:
            values.append(m['overtimeShortGaps'])
    if 'abDistributionPenalty' in m:
        values.append(m['abDistributionPenalty'])
    return values


def rank(r, reference=None, severe_reference=None):
    m = r.get('allocation') or {}
    unmet = len((r.get('nightRestPreferences') or {}).get('unmet') or [])
    if reference is None:
        reference = m.get('periodPreferenceReference')
    if severe_reference is None:
        severe_reference = m.get('periodSevereReference')
    allowed = extra_misses_allowed(severe_reference, m.get('periodSevereStaff'))
    preference_cost = unmet if reference is None else max(0, unmet - reference - allowed)
    trade_limit = [int(reference is not None and preference_cost > 0)] if 'periodSevereStaff' in m else []
    hard_gaps = [r.get('overtimeGapViolations', 0)] if 'fourOvertimePairs' in m else []
    return [*trade_limit, *hard_gaps, r.get('restExceptionCount') or 0, r.get('exceptionCount') or 0,
            r.get('nightRemainderExceptions') or 0, r.get('restBalanceExceptions') or 0,
            r.get('isolatedWorkExceptions') or 0, r.get('restStreakExceptions') or 0,
            r.get('staffingShortfallTotal') or 0, r.get('nightShortfallTotal') or 0,
            r.get('overtimeCycleExcess') or 0,
            preference_cost,
            m.get('nightSpread') or 0, *allocation_rank(m, unmet)]

def overtime_minimum_proven(r):
    # 旧版の固定配分内の証明を、同点候補の優劣に使わない。
    fair = r.get('overtimeFairness') or {}
    if fair.get('minimumSpreadProven') is not True:
        return False
    scope = fair.get('scope')
    allocation = r.get('allocation') or {}
    if scope == 'FIXED_OVERTIME_BY_STAFF':
        return False
    # 保存表で固定フラグだけが失われても、証明範囲と下限の照合を省略しない。
    if (not allocation.get('fixedOvertimeDistribution') and scope != 'FIXED_OVERTIME_TOTAL'
            and 'fixedDistributionMinimumProven' not in fair and 'arithmeticLowerBound' not in fair):
        return True
    balance, lower = fair.get('balance'), fair.get('arithmeticLowerBound')
    return (scope == 'FIXED_OVERTIME_TOTAL' and type(balance) is int
            and type(lower) is int and balance == lower >= 0)


def proof(r):
    optimal = r.get('status') == 'OPTIMAL' or (r.get('status') == 'DRAFT' and r.get('solverStatus') == 'OPTIMAL')
    return [optimal, bool(r.get('preferencePriorityProven')),
            bool((r.get('allocation') or {}).get('minimumOvertimeProven')),
            overtime_minimum_proven(r),
            bool(r.get('shortfallProvenMinimum')),
            bool((r.get('nightFairness') or {}).get('minimumSpreadProven'))]

def rank_with_candidate_reference(previous, candidate):
    allocation = candidate.get('allocation') or {}
    return rank(previous, allocation.get('periodPreferenceReference'), allocation.get('periodSevereReference'))


def compare(a, b):
    a_rank, b_rank = rank(a), rank_with_candidate_reference(b, a)
    for x, y in zip(a_rank, b_rank):
        if x != y: return x - y
    if len(a_rank) != len(b_rank):
        return len(a_rank) - len(b_rank)
    for x, y in zip(proof(a), proof(b)):
        if x != y: return int(y) - int(x)
    return 0

def candidate(r):
    return bool(r and r.get('assignments') and r.get('status') in ('OPTIMAL', 'FEASIBLE', 'DRAFT'))


def distribution(r):
    counts = ((r or {}).get('allocation') or {}).get('overtimeByStaff')
    return tuple(sorted(counts.items())) if counts is not None else None


def carry_retry(previous, current):
    retry = (previous or {}).get('overtimeRetry')
    if (retry and 'overtimeRetry' not in current and distribution(previous) == distribution(current)
            and (retry['accepted'] or current.get('staffingShortfallTotal'))):
        return dict(current, overtimeRetry=retry)
    return current


async def normal(input_data, initial, solve, max_seconds=480, base_seconds=60, progress=None, improvement=False, compare_initial=False):
    best = last = resume = None
    initial_rank = None
    seconds = spent = 0
    done = False
    bounds = {}
    rounds = []
    while max_seconds - spent > .1:
        if progress:
            await progress((resume or {}).get('stage', 'conditions'))
        budget = min(base_seconds, max_seconds - spent)
        baseline = best.get('assignments') if best else initial
        req = {'input': input_data, 'seconds': budget, 'adaptive': False, 'qualityFirst': True,
               'seed': len(rounds) % 1000 + 1, 'allowStaffingShortfall': True,
               'allowNightShortfall': False, 'allowRuleExceptions': True}
        if baseline: req['initialAssignments'] = baseline
        if resume: req['resume'] = resume
        if improvement:
            req['improvementPass'] = True
        if compare_initial and not rounds:
            req['compareInitial'] = True
        r = await solve(req)
        if not rounds:
            initial_rank = r.get('initialRank')
        last = r
        elapsed = r.get('seconds')
        if not isinstance(elapsed, (float, int)) or isinstance(elapsed, bool) or elapsed < 0:
            # ワークフロー本体で実時計を読まず、計算ステップで記録した値を再生する。
            elapsed = r.get('workerSeconds', 0)
        reported = r.get('seconds')
        spent += reported if type(reported) in (int, float) and reported > 0 else budget
        seconds += elapsed
        search = r.get('search') or {}
        rounds.append({'seconds': elapsed, 'status': r.get('status'), 'reason': search.get('reason'),
                       'stage': (search.get('resume') or {}).get('stage'),
                       **({'unconfirmedStages': search['unconfirmedStages']} if 'unconfirmedStages' in search else {})})
        lower = r.get('shortfallLowerBound')
        if type(lower) is int:
            # 仮回数が違えば人数不足の下限も違う。採用表と同じ配分での下限だけ残す。
            key = distribution(r)
            bounds[key] = max(bounds.get(key, 0), lower)
        improved = candidate(r) and (not best or compare(r, best) <= 0)
        if improved and best and input_data.get('nightGapSpacing') and r['assignments'] != best['assignments']:
            # 同点の別配置には切り替えず、同じ表の証明だけを引き継ぐ。
            improved = rank(r) < rank_with_candidate_reference(best, r)
        if improved:
            best = carry_retry(best, r)
            reference = (r.get('allocation') or {}).get('periodPreferenceReference')
            if reference is not None:
                input_data = dict(input_data, periodPreferenceReference=reference)
                if 'periodSevereReference' in r['allocation']:
                    input_data['periodSevereReference'] = r['allocation']['periodSevereReference']
        status = r.get('status')
        if status == 'WORKER_ERROR': break
        if status in ('OPTIMAL', 'INFEASIBLE', 'INVALID_INPUT', 'VALIDATION_FAILED'):
            done = status == 'OPTIMAL'
            break
        if search.get('done') is True:
            done = True
            break
        if not (search.get('continueRecommended') is True or status == 'UNKNOWN'): break
        resume = search.get('resume') if improved or not best else None
        if max_seconds - spent <= .1:
            rounds[-1]['timeLimitReached'] = True
    bound = bounds.get(distribution(best))
    if best and bound is not None and isinstance(best.get('staffingShortfallTotal'), int):
        best = {**best, 'shortfallLowerBound': min(bound, best['staffingShortfallTotal'])}
    return {**({'initialRank': initial_rank} if initial_rank is not None else {}), 'best': best, 'last': last, 'seconds': seconds, 'rounds': rounds, 'error': '計算を完了できませんでした。' if last and (last.get('status') == 'WORKER_ERROR' or (best and last.get('status') in ('INVALID_INPUT', 'VALIDATION_FAILED'))) else None, 'done': done, 'stale': False}


async def create_normal(input_data, initial, solve, progress=None):
    if initial:
        return await normal(input_data, initial, solve, progress=progress, improvement=True, compare_initial=True)
    first = await normal(input_data, None, solve, progress=progress)
    best = first['best']
    if not best or first['error']:
        return first
    if (best['status'] == 'OPTIMAL' or best.get('solverStatus') == 'OPTIMAL') and not (
            (best.get('allocation') or {}).get('periodBalancePenalty') and
            (best.get('nightRestPreferences') or {}).get('metCount', 0)):
        return first

    async def improving(_stage):
        if progress:
            await progress('improvement')

    extra = await normal(input_data, best['assignments'], solve, progress=improving, improvement=True)
    other = extra['best']
    # 同点で勤務を動かさない。同じ勤務について新たに得た証明だけは採用できる。
    if other and (rank(other) < rank_with_candidate_reference(best, other) or
                  (other['assignments'] == best['assignments'] and compare(other, best) < 0)):
        best = carry_retry(best, other)
    return {**extra, 'best': best, 'seconds': first['seconds'] + extra['seconds'],
            'rounds': first['rounds'] + extra['rounds'], 'automaticImprovement': True,
            'error': extra['error'] or (None if other else '追加計算を完了できませんでした。')}
