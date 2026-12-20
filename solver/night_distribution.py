"""7・14・15日間への夜勤の集中と、期間内の長い空白を減らす。"""
from collections import Counter
from time import monotonic
from .search_order import ranked

POLICY = 'rolling-night-distribution-1'
GAP_POLICY = 'rolling-night-gap-2'
WEIGHT = 100


def policy(p):
    if p.get('nightGapSpacing'):
        return GAP_POLICY
    return POLICY if p.get('nightDistribution') else None


def eligible(p):
    return [st for st in p['staff'] if p.get('nightDistribution')
            and st['type'] != 'part' and st['nightShiftType'] != 'none']


def windows(n):
    return [length for length in (7, 14, 15) if length <= n]


def score_bound(p):
    n = p['days']
    # 各区間の超過は全員で区間日数以下。28〜31日は空白を含む合成点にも同じ上限を使える。
    return sum((n - length + 1) * length for length in windows(n)) if eligible(p) else 0


def bound(p):
    return score_bound(p) * WEIGHT


def _blank_limit(n, count):
    return (n - 1) // count if count >= 2 else n


def build(model, p, x, night_totals):
    n, terms = p['days'], []
    gap_enabled = p.get('nightGapSpacing')
    gap_max_terms = []
    for st in eligible(p):
        sid, prefix = st['id'], [0]
        blank = 0
        if gap_enabled:
            limit = model.new_int_var(0, n, f'{sid}_night_blank_limit')
            model.add_element(night_totals[sid], [_blank_limit(n, count) for count in range(n + 1)], limit)
        for day in range(1, n + 1):
            night = x[sid, day - 1, 'night']
            cumulative = model.new_int_var(0, day, f'{sid}_night_prefix_{day}')
            model.add(cumulative == prefix[-1] + night)
            prefix.append(cumulative)
            if gap_enabled:
                previous_blank = blank
                blank = model.new_int_var(0, day, f'{sid}_night_blank_{day}')
                model.add(blank == 0).only_enforce_if(night)
                model.add(blank == previous_blank + 1).only_enforce_if(~night)
                excess_day = model.new_bool_var(f'{sid}_night_blank_excess_{day}')
                model.add(blank > limit).only_enforce_if(excess_day)
                model.add(blank <= limit).only_enforce_if(~excess_day)
                terms.append(excess_day)
                gap_max_terms.append(blank - limit)
        for length in windows(n):
            ceiling = model.new_int_var(0, length, f'{sid}_night_window_cap_{length}')
            model.add_division_equality(ceiling, length * night_totals[sid] + n - 1, n)
            for start in range(n - length + 1):
                excess = model.new_int_var(0, length, f'{sid}_night_cluster_{length}_{start}')
                model.add_max_equality(excess, [prefix[start + length] - prefix[start] - ceiling, 0])
                terms.append(excess)
    if not terms:
        return 0
    if gap_max_terms:
        gap_max = model.new_int_var(0, n, 'night_blank_max_excess')
        model.add_max_equality(gap_max, [0, *gap_max_terms])
        terms.append(gap_max)
    total = model.new_int_var(0, score_bound(p), 'night_distribution_penalty')
    model.add(total == sum(terms))
    return WEIGHT * total


def _night_dates(row, n):
    return [day for day in range(1, n + 1) if row.get(str(day), row.get(day)) == 'night']


def _window_stats(n, nights):
    prefix = [0] * (n + 1)
    for day in nights:
        prefix[day] = 1
    for day in range(1, n + 1):
        prefix[day] += prefix[day - 1]
    by_window = {}
    for length in windows(n):
        cap = (length * len(nights) + n - 1) // n
        counts = [prefix[start + length] - prefix[start] for start in range(n - length + 1)]
        excess = sum(max(0, value - cap) for value in counts)
        by_window[str(length)] = {'targetMaximum': cap, 'maximum': max(counts), 'penalty': excess}
    return by_window


def _gap_stats(n, nights):
    leading = nights[0] - 1 if nights else None
    trailing = n - nights[-1] if nights else None
    distances = [later - earlier for earlier, later in zip(nights, nights[1:])]
    limit, excesses = None, []
    if distances:
        limit = _blank_limit(n, len(nights))
        blanks = [leading, *(distance - 1 for distance in distances), trailing]
        excesses = [max(0, blank - limit) for blank in blanks]
    return {'leadingBlank': leading, 'trailingBlank': trailing,
            'maxInteriorDistance': max(distances, default=None), 'blankLimit': limit,
            'gapExcessTotal': sum(excesses), 'gapExcessMax': max(excesses, default=0)}


def report(p, assignments):
    n, rows = p['days'], {}
    for st in eligible(p):
        sid = st['id']
        nights = _night_dates(assignments[sid], n)
        by_window = _window_stats(n, nights)
        rows[sid] = {'nights': nights, 'count': len(nights),
                     'penalty': sum(window['penalty'] for window in by_window.values()), 'windows': by_window}
        if p.get('nightGapSpacing'):
            rows[sid].update(_gap_stats(n, nights))
    penalty = sum(row['penalty'] for row in rows.values())
    result = {'policy': policy(p) or POLICY, 'penalty': penalty, 'byStaff': rows}
    if p.get('nightGapSpacing'):
        gap_total = sum(row['gapExcessTotal'] for row in rows.values())
        gap_max = max((row['gapExcessMax'] for row in rows.values()), default=0)
        result.update(gapExcessTotal=gap_total, gapExcessMax=gap_max, combinedPenalty=penalty + gap_total + gap_max)
    return result


def _swap_candidates(p, rows, current, protected, deadline):
    n, by_staff = p['days'], current['byStaff']
    owners = [[] for _ in range(n + 1)]
    for sid, row in rows.items():
        dates = by_staff[sid]['nights'] if sid in by_staff else _night_dates(row, n)
        for day in dates:
            owners[day].append(sid)
    single = {day: sids[0] for day, sids in enumerate(owners) if len(sids) == 1 and sids[0] in by_staff}
    worst = sorted(((row['gapExcessMax'], sid) for sid, row in by_staff.items()), reverse=True)
    candidates = []
    for day, first in single.items():
        for later in range(day + 3, n + 1):
            if monotonic() >= deadline:
                return []
            second = single.get(later)
            if second is None or second == first:
                continue
            span = [*range(day, min(day + 2, n) + 1), *range(later, min(later + 2, n) + 1)]
            first_row, second_row = rows[first], rows[second]
            changed = [d for d in span if first_row[str(d)] != second_row[str(d)]]
            if any(d in protected[first] or d in protected[second]
                   or second_row[str(d)] in p.get('excludedShifts', {}).get(first, {}).get(d, ())
                   or first_row[str(d)] in p.get('excludedShifts', {}).get(second, {}).get(d, ())
                   for d in changed):
                continue
            first_shifts = [first_row[str(d)] for d in changed]
            second_shifts = [second_row[str(d)] for d in changed]
            # 同日のフルタイム2人だけが交換するため、その日の勤務別人数はすべて保存される。
            if (Counter(s for s in first_shifts if s in ('night', 'off', 'overtime'))
                    != Counter(s for s in second_shifts if s in ('night', 'off', 'overtime'))):
                continue
            removed = set(changed)
            dates = []
            for sid, incoming in ((first, second_shifts), (second, first_shifts)):
                dates.append(sorted([d for d in by_staff[sid]['nights'] if d not in removed]
                                    + [d for d, shift in zip(changed, incoming) if shift == 'night']))
            gaps = [_gap_stats(n, staff_dates) for staff_dates in dates]
            unchanged_max = next((value for value, sid in worst if sid not in (first, second)), 0)
            gap_max = max(unchanged_max, *(stats['gapExcessMax'] for stats in gaps))
            gap_total = (current['gapExcessTotal'] - by_staff[first]['gapExcessTotal']
                         - by_staff[second]['gapExcessTotal'] + sum(stats['gapExcessTotal'] for stats in gaps))
            if gap_max > current['gapExcessMax'] or gap_total + gap_max >= current['gapExcessTotal'] + current['gapExcessMax']:
                continue
            penalty = (current['penalty'] - by_staff[first]['penalty'] - by_staff[second]['penalty']
                       + sum(window['penalty'] for staff_dates in dates for window in _window_stats(n, staff_dates).values()))
            if penalty <= current['penalty']:
                candidates.append(((gap_max, gap_total, penalty, 2 * len(changed)), first, second, changed))
    return candidates


def polish(p, rows, deadline, accept):
    """夜勤・明け・公休を含む同日の交換を探し、全表の検査を通った改善だけを残す。"""
    if not rows or not p.get('nightGapSpacing') or monotonic() >= deadline:
        return rows
    staff = eligible(p)
    if len(staff) < 2:
        return rows
    protected = {sid: set(p['requests'].get(sid, ())) | set(p['shiftRequests'].get(sid, {})) | set(p['locked'].get(sid, {})) | set(p.get('adjustments', {}).get(sid, {}))
                 for sid in (st['id'] for st in staff)}
    while monotonic() < deadline:
        current = report(p, rows)
        if not current['gapExcessTotal']:
            break
        moves = _swap_candidates(p, rows, current, protected, deadline)
        for _, first, second, changed in ranked(moves, key=lambda v: v[0]):
            if monotonic() >= deadline:
                return rows
            candidate = dict(rows)
            candidate[first], candidate[second] = dict(rows[first]), dict(rows[second])
            for day in map(str, changed):
                candidate[first][day], candidate[second][day] = rows[second][day], rows[first][day]
            if monotonic() >= deadline:
                return rows
            valid = accept(rows, candidate)
            if monotonic() >= deadline:
                return rows
            if valid:
                rows = candidate
                break
        else:
            break
    return rows
