"""独立検査済みの表を、通常作成で公開版と画面が使う順位で採点する。"""
from .ab_distribution import penalty as ab_penalty
from .allocation import metrics
from .background_normal import rank
from .isolated_work import count as isolated_count
from .night_preferences import report as preference_report
from .overtime_cycles import report as cycle_report
from .rest_streak import count as streak_count
from .validator import exception_count, rest_exception_count


def table_rank(p, rows, errors, *, allocation=None, cycle_excess=None, night_rest_preferences=None):
    by_code = {e['code']: e for e in errors}
    if allocation is None:
        allocation = metrics(p, rows)
    if p['abDistribution'] and 'abDistributionPenalty' not in allocation:
        allocation = {**allocation, 'abDistributionPenalty': ab_penalty(p, rows)}
    if cycle_excess is None:
        cycle_excess = (cycle_report(p, rows) or {}).get('excess', 0)
    if night_rest_preferences is None:
        night_rest_preferences = preference_report(p, rows)
    return rank({
        'overtimeGapViolations': sum(e['code'].startswith('overtime_gap_') for e in errors),
        'restExceptionCount': rest_exception_count(errors),
        'exceptionCount': exception_count(p, errors),
        'nightRemainderExceptions': by_code.get('night_remainder', {}).get('exceptions', 0),
        'restBalanceExceptions': by_code.get('rest_balance', {}).get('count', 0),
        'isolatedWorkExceptions': isolated_count(p, rows),
        'restStreakExceptions': streak_count(p, rows),
        'staffingShortfallTotal': sum(e['required'] - e['actual'] for e in errors if e['code'] in ('coverage', 'night_coverage')),
        'nightShortfallTotal': sum(e['required'] - e['actual'] for e in errors if e['code'] == 'night_coverage'),
        'overtimeCycleExcess': cycle_excess,
        'nightRestPreferences': night_rest_preferences,
        'allocation': allocation,
    })
