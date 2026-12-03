"""7・14・15日間への夜勤の集中を、必須条件を変えずに減らす。"""
POLICY = 'rolling-night-distribution-2'
WEIGHT = 100
GAP_WEIGHT = 10


def gap_excess(nights, days):
    """先頭・末尾を含む間隔が、等間隔の目安（期間÷回数を切り上げ）を超えた日数の合計。

    窓の上限だけでは、後半に均等に入った表の前半の空白が見えないための補助指標。
    """
    if not nights:
        return 0
    target = -(-days // len(nights))
    points = [0, *nights, days + 1]
    return sum(max(0, b - a - target) for a, b in zip(points, points[1:]))


def gap_stale(nights, days):
    """配置モデルで使う空白日数：直近 target 日に夜勤が無い日の数（0日目は夜勤扱い）。

    間隔 L の空白は max(0, L - target - 1) 日を数え、gap_excess と単調に動く。
    """
    if not nights:
        return 0
    target = -(-days // len(nights))
    night_set = set(nights) | {0}
    return sum(1 for day in range(1, days + 1)
               if not any(day - k in night_set for k in range(target + 1)))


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
    gap = len(eligible(p)) * p['days'] * GAP_WEIGHT if eligible(p) else 0
    return score_bound(p) * WEIGHT + gap


def build(model, p, x, night_totals):
    n, terms, stale_terms = p['days'], [], []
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
        # 間隔の目安は回数で変わるため、回数の候補ごとに空白日数を数えて選ぶ。
        # 空白日数：直近 target 日（target = 期間÷回数を切り上げ）に夜勤が無い日。
        # 間隔 L の空白は max(0, L - target - 1) 日を数え、真の超過と単調に動く。
        max_count = (n + 2) // 3 + 1
        options = [0]
        for count in range(1, max_count + 1):
            target = -(-n // count)
            days_vars = []
            for day in range(1, n + 1):
                stale = model.new_bool_var(f'{sid}_night_stale_{count}_{day}')
                window = prefix[day] - (prefix[day - target - 1] if day - target - 1 >= 1 else 0)
                if day <= target:
                    window = window + 1
                model.add(window == 0).only_enforce_if(stale)
                model.add(window >= 1).only_enforce_if(stale.Not())
                days_vars.append(stale)
            subtotal = model.new_int_var(0, n, f'{sid}_night_stale_total_{count}')
            model.add(subtotal == sum(days_vars))
            options.append(subtotal)
        capped = model.new_int_var(0, max_count, f'{sid}_night_total_capped')
        model.add_min_equality(capped, [night_totals[sid], max_count])
        active = model.new_int_var(0, n, f'{sid}_night_stale_active')
        model.add_element(capped, options, active)
        stale_terms.append(active)
    if not terms:
        return 0
    total = model.new_int_var(0, score_bound(p), 'night_distribution_penalty')
    model.add(total == sum(terms))
    stale_total = model.new_int_var(0, len(eligible(p)) * n, 'night_gap_stale')
    model.add(stale_total == sum(stale_terms))
    return WEIGHT * total + GAP_WEIGHT * stale_total


def report(p, assignments):
    n, rows = p['days'], {}
    for st in eligible(p):
        sid, values = st['id'], assignments[st['id']]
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
        rows[sid] = {'nights': nights, 'count': count, 'penalty': penalty,
                     'gapExcess': gap_excess(nights, n), 'windows': by_window}
    return {'policy': POLICY, 'penalty': sum(row['penalty'] for row in rows.values()),
            'gapExcess': sum(row['gapExcess'] for row in rows.values()), 'byStaff': rows}
