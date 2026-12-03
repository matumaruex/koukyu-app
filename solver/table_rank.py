"""表全体の順位を、現在の条件で集計する。service と仕上げで同じ物差しを使う。"""
from .allocation import metrics
from .ab_distribution import penalty
from .background_normal import rank
from .validator import validate, exception_count, rest_exception_count
from .overtime_cycles import report as cycle_report
from .night_preferences import report
from .isolated_work import count as isolated_count
from .rest_streak import count as streak_count


def full_rank(raw, p, rows):
    # 手編集した表・旧保存表にも、現在の条件で採点した比較元を用意する。
    errors = validate(raw, rows)
    by_code = {e['code']: e for e in errors}
    allocation = metrics(p, rows)
    if p['abDistribution']:
        allocation['abDistributionPenalty'] = penalty(p, rows)
    return rank({
        'restExceptionCount': rest_exception_count(errors),
        'exceptionCount': exception_count(p, errors),
        'nightRemainderExceptions': by_code.get('night_remainder', {}).get('exceptions', 0),
        'restBalanceExceptions': by_code.get('rest_balance', {}).get('count', 0),
        'isolatedWorkExceptions': isolated_count(p, rows),
        'restStreakExceptions': streak_count(p, rows),
        'staffingShortfallTotal': sum(e['required'] - e['actual'] for e in errors if e['code'] in ('coverage', 'night_coverage')),
        'nightShortfallTotal': sum(e['required'] - e['actual'] for e in errors if e['code'] == 'night_coverage'),
        'overtimeCycleExcess': (cycle_report(p, rows) or {}).get('excess', 0),
        'nightRestPreferences': report(p, rows),
        'allocation': allocation,
    })
