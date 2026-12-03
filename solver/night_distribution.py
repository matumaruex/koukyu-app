"""7・14・15日間への夜勤の集中を、必須条件を変えずに減らす。"""
POLICY = 'rolling-night-distribution-1'
GAP_POLICY = 'rolling-night-gap-2'
WEIGHT = 100


def policy(p):
    return GAP_POLICY if p.get('nightGapSpacing') else POLICY


def blank_limit(n, count):
    """空白の許容日数。2回未満では間隔を推定しない。"""
    if count < 2:
        return None
    return -(-n // count) - 1


def gap_scores(nights, n):
    """先頭・途中・末尾の空白と、その許容超過（合計と最大）を返す。"""
    count = len(nights)
    if count == 0:
        return {'leadingBlank': None, 'trailingBlank': None, 'maxInteriorDistance': None,
                'blankLimit': None, 'gapExcessTotal': 0, 'gapExcessMax': 0}
    gaps = [nights[0] - 1]
    gaps += [b - a - 1 for a, b in zip(nights, nights[1:])]
    gaps.append(n - nights[-1])
    limit = blank_limit(n, count)
    if limit is None:
        excess = [0] * len(gaps)
    else:
        excess = [max(0, g - limit) for g in gaps]
    distances = [b - a for a, b in zip(nights, nights[1:])]
    return {'leadingBlank': gaps[0], 'trailingBlank': gaps[-1],
            'maxInteriorDistance': max(distances) if distances else None,
            'blankLimit': limit,
            'gapExcessTotal': sum(excess), 'gapExcessMax': max(excess) if excess else 0}


def eligible(p):
    return [st for st in p['staff'] if p.get('nightDistribution')
            and st['type'] != 'part' and st['nightShiftType'] != 'none']


def windows(n):
    return [length for length in (7, 14, 15) if length <= n]


def score_bound(p):
    n = p['days']
    # 毎日の夜勤は最大1人なので、各区間で全職員の超過合計は区間日数以下。
    return sum((n - length + 1) * length for length in windows(n)) if eligible(p) else 0


def bound(p):
    return score_bound(p) * WEIGHT


def _gap_terms(model, p, x, night_totals):
    """空白の超過（合計 G と最大 M）を、連続した非夜勤日数の数え上げで表す。"""
    n, stale, excesses = p['days'], [], []
    table = [n, n] + [blank_limit(n, count) for count in range(2, n + 1)]
    for st in eligible(p):
        sid = st['id']
        limit = model.new_int_var(0, n, f'{sid}_night_blank_limit')
        model.add_element(night_totals[sid], table, limit)
        run = 0
        for day in range(1, n + 1):
            current = model.new_int_var(0, day, f'{sid}_night_blank_run_{day}')
            night = x[sid, day - 1, 'night']
            model.add(current == 0).only_enforce_if(night)
            model.add(current == run + 1).only_enforce_if(night.Not())
            over = model.new_bool_var(f'{sid}_night_blank_over_{day}')
            model.add(current >= limit + 1).only_enforce_if(over)
            model.add(current <= limit).only_enforce_if(over.Not())
            stale.append(over)
            excess = model.new_int_var(0, n, f'{sid}_night_blank_excess_{day}')
            model.add_max_equality(excess, [current - limit, 0])
            excesses.append(excess)
            run = current
    gap_total = model.new_int_var(0, len(eligible(p)) * n, 'night_gap_excess_total')
    model.add(gap_total == sum(stale))
    gap_max = model.new_int_var(0, n, 'night_gap_excess_max')
    model.add_max_equality(gap_max, [*excesses, 0])
    return gap_total, gap_max


def build(model, p, x, night_totals):
    n, terms = p['days'], []
    for st in eligible(p):
        sid, prefix = st['id'], [0]
        for day in range(1, n + 1):
            cumulative = model.new_int_var(0, day, f'{sid}_night_prefix_{day}')
            model.add(cumulative == prefix[-1] + x[sid, day - 1, 'night'])
            prefix.append(cumulative)
        for length in windows(n):
            ceiling = model.new_int_var(0, length, f'{sid}_night_window_cap_{length}')
            model.add_division_equality(ceiling, length * night_totals[sid] + n - 1, n)
            for start in range(n - length + 1):
                excess = model.new_int_var(0, length, f'{sid}_night_cluster_{length}_{start}')
                model.add_max_equality(excess, [prefix[start + length] - prefix[start] - ceiling, 0])
                terms.append(excess)
    if not terms:
        return 0
    total = model.new_int_var(0, score_bound(p), 'night_distribution_penalty')
    model.add(total == sum(terms))
    if not p.get('nightGapSpacing'):
        return WEIGHT * total
    gap_total, gap_max = _gap_terms(model, p, x, night_totals)
    combined = model.new_int_var(0, score_bound(p), 'night_combined_penalty')
    model.add(combined == total + gap_total + gap_max)
    return WEIGHT * combined


def staff_row(values, n, gap=False):
    """1人分の夜勤列を採点する。report と仕上げで同じ物差しを使う。"""
    nights = [d for d in range(1, n + 1) if values[str(d)] == 'night']
    count, penalty, by_window = len(nights), 0, {}
    prefix = [0]
    for day in range(1, n + 1):
        prefix.append(prefix[-1] + (values[str(day)] == 'night'))
    for length in windows(n):
        cap = (length * count + n - 1) // n
        counts = [prefix[start + length] - prefix[start] for start in range(n - length + 1)]
        excess = sum(max(0, value - cap) for value in counts)
        penalty += excess
        by_window[str(length)] = {'targetMaximum': cap, 'maximum': max(counts), 'penalty': excess}
    row = {'nights': nights, 'count': count, 'penalty': penalty, 'windows': by_window}
    if gap:
        row.update(gap_scores(nights, n))
    return row


def report(p, assignments):
    n, rows = p['days'], {}
    for st in eligible(p):
        rows[st['id']] = staff_row(assignments[st['id']], n, bool(p.get('nightGapSpacing')))
    result = {'policy': policy(p), 'penalty': sum(row['penalty'] for row in rows.values()),
              'byStaff': rows}
    if p.get('nightGapSpacing'):
        gap_total = sum(row['gapExcessTotal'] for row in rows.values())
        gap_max = max([row['gapExcessMax'] for row in rows.values()], default=0)
        result.update({'gapExcessTotal': gap_total, 'gapExcessMax': gap_max,
                       'combinedPenalty': result['penalty'] + gap_total + gap_max})
    return result


def _error_key(errors):
    import json
    return tuple(sorted(json.dumps(e, sort_keys=True, ensure_ascii=False) for e in errors))


def _specified(p, sid, day):
    """希望・勤務希望・固定で指定されたマスか。"""
    if day in p['requests'].get(sid, ()) or str(day) in p['requests'].get(sid, ()):
        return True
    for field in ('shiftRequests', 'locked'):
        values = p[field].get(sid, {})
        if day in values or str(day) in values:
            return True
    return False


def _counts(row):
    counts = {}
    for value in row.values():
        counts[value] = counts.get(value, 0) + 1
    return counts


def polish(p, raw, rows, seconds):
    """成立した表に、2人の夜勤ブロック（夜勤・明け・公休）の交換だけを試す仕上げ。

    採用条件は設計どおり：空白の超過（合計＋最大）が厳密に減り、窓の集中と最大超過は
    増えず、検証エラーの集合・希望夜勤の未達・残業サイクルの超過が元表と一致し、
    他の配分指標が悪化せず、全順位が厳密に向上すること。
    """
    import time
    from .validator import validate
    from .night_preferences import report as preference_report
    from .overtime_cycles import report as cycle_report
    from .allocation import metrics
    from .ab_distribution import penalty as ab_penalty
    from .table_rank import full_rank
    if not p.get('nightGapSpacing') or seconds <= 0 or rows is None:
        return rows
    n = p['days']
    people = eligible(p)
    if len(people) < 2:
        return rows
    deadline = time.monotonic() + seconds

    def totals(candidate):
        scored = report(p, candidate)
        return scored['penalty'], scored['gapExcessTotal'], scored['gapExcessMax']

    def side_conditions(candidate):
        m = metrics(p, candidate)
        profile = m.get('overtimeSpacingProfile')
        return {
            'errors': _error_key(validate(raw, candidate)),
            'unmet': {(e['staff'], e['day']) for e in preference_report(p, candidate)['unmet']},
            'cycle': (cycle_report(p, candidate) or {}).get('excess', 0),
            'ab_ratio': (m.get('abRatioBalance') or {}).get('deviationTotal', 0),
            'ab_penalty': ab_penalty(p, candidate) if p.get('abDistribution') else None,
            'ot_distribution': m.get('overtimeDistributionPenalty'),
            'span': m.get('overtimeSpanDeficit'), 'crowding': m.get('overtimeCrowding'),
            'empty': m.get('overtimeEmptySections'), 'offset': m.get('overtimeOffsetExcess'),
            'profile': list(profile) if profile is not None else None,
        }

    def not_worse(base, new):
        for key in ('ab_ratio', 'ab_penalty', 'ot_distribution', 'span', 'crowding', 'empty', 'offset'):
            if base[key] is not None and new[key] is not None and new[key] > base[key]:
                return False
        if base['profile'] is not None and new['profile'] is not None:
            if any(b < a for a, b in zip(new['profile'], base['profile'])):
                return False
        return (base['errors'] == new['errors'] and base['unmet'] == new['unmet']
                and base['cycle'] == new['cycle'])

    current = rows
    base_r, base_g, base_m = totals(current)
    if base_g == 0:
        return rows
    base_side = side_conditions(current)
    base_rank = full_rank(raw, p, current)
    improved = False
    while time.monotonic() < deadline:
        owners = {}
        for st in p['staff']:
            sid = st['id']
            for day in range(1, n + 1):
                if current[sid][str(day)] == 'night':
                    owners[day] = sid
        if len(owners) < 2:
            break
        per_staff = {st['id']: staff_row(current[st['id']], n, True) for st in people}
        candidates = []
        days = sorted(owners)
        for i, d in enumerate(days):
            for u in days[i + 1:]:
                if u - d < 3:
                    continue
                a, b = owners[d], owners[u]
                if a == b:
                    continue
                block_d = list(range(d, min(d + 2, n) + 1))
                block_u = list(range(u, min(u + 2, n) + 1))
                swapped = {}
                for sid, other in ((a, b), (b, a)):
                    swapped[sid] = dict(current[sid])
                    for day in block_d + block_u:
                        swapped[sid][str(day)] = current[other][str(day)]
                changed = [(sid, day) for sid in (a, b) for day in block_d + block_u
                           if swapped[sid][str(day)] != current[sid][str(day)]]
                if any(_specified(p, sid, day) for sid, day in changed):
                    continue
                if any(_counts(swapped[sid]).get(kind, 0) != _counts(current[sid]).get(kind, 0)
                       for sid in (a, b) for kind in ('night', 'off', 'overtime')):
                    continue
                rows_a = staff_row(swapped[a], n, True)
                rows_b = staff_row(swapped[b], n, True)
                new_r = base_r - per_staff[a]['penalty'] - per_staff[b]['penalty'] + rows_a['penalty'] + rows_b['penalty']
                new_g = base_g - per_staff[a]['gapExcessTotal'] - per_staff[b]['gapExcessTotal'] + rows_a['gapExcessTotal'] + rows_b['gapExcessTotal']
                new_m = max([per_staff[s]['gapExcessMax'] for s in per_staff if s not in (a, b)]
                            + [rows_a['gapExcessMax'], rows_b['gapExcessMax']], default=0)
                if new_g + new_m < base_g + base_m and new_m <= base_m and new_r <= base_r:
                    candidates.append(((new_m, new_g, new_r, len(changed), d, u), a, b, swapped))
        if not candidates:
            break
        candidates.sort(key=lambda item: item[0])
        adopted = False
        for _, a, b, swapped in candidates:
            if time.monotonic() >= deadline:
                break
            candidate = dict(current)
            candidate[a], candidate[b] = swapped[a], swapped[b]
            side = side_conditions(candidate)
            if not not_worse(base_side, side):
                continue
            if not full_rank(raw, p, candidate) < base_rank:
                continue
            current = candidate
            base_r, base_g, base_m = totals(current)
            base_side, base_rank = side, full_rank(raw, p, current)
            improved = True
            adopted = True
            break
        if not adopted:
            break
    return current if improved else rows
