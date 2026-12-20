"""指定調整での個人差。新規作成をやり直さず、検査済みの最少案から局所交換だけを試す。"""
from time import monotonic

from . import interval_spacing
from .ab_distribution import penalty as ab_penalty
from .allocation import ab_ratio_report, early_percent
from .early_streak import EARLY_SHIFTS
from .isolated_work import WORK_SHIFTS
from .period_balance import row_cost
from .search_order import shuffled


def _measures(p, st, row, target):
    """表示値と負担の順序（小さいほど良い）。未入力の前期を勤務には数えない。"""
    sid = st['id']
    history = p['history'][sid]
    days = p['days']
    shifts = [row[str(d)] for d in range(1, days + 1)]
    weekend = shifts[(5 - p['start'].weekday()) % 7::7] + shifts[(6 - p['start'].weekday()) % 7::7]
    for kind, name in [('overtime', '残業'), ('night', '夜勤')]:
        starts = [d for d, value in enumerate(shifts, 1) if value == kind]
        previous = next((-i for i, v in enumerate(reversed(history)) if v == kind), None)
        gaps, blank = interval_spacing._profile(days, starts, previous) if starts else ([], None)
        if gaps:
            yield name + 'の最短間隔', f'{gaps[0]}日（{gaps.count(gaps[0])}組）', (-gaps[0], gaps.count(gaps[0]))
        if blank is not None:
            yield name + 'の最長空白', f'{blank}日', blank
        cost = row_cost(days, row, kind)
        yield name + 'の月内の偏り', f'{cost}点', cost
        count = weekend.count(kind)
        yield '土日の' + name, f'{count}回', count

    a, b = shifts.count('early'), shifts.count('late')
    difference = None
    if st['type'] != 'part' and st['dayShiftType'] == 'both' and a + b and target is not None:
        difference = abs(early_percent(a, a + b) - target)
    yield 'A:B（全体の比率と比較）', f'{a}:{b}', difference
    penalty = ab_penalty(dict(p, staff=[st]), {sid: row})
    yield 'A・Bの10日間の集中', f'{penalty}点', penalty
    transitions = sum(a == 'late' and b in EARLY_SHIFTS for a, b in zip([history[-1], *shifts], shifts))
    yield 'B翌日のA・残業', f'{transitions}回', transitions
    count = sum(v in WORK_SHIFTS for v in weekend)
    yield '土日出勤', f'{count}日', count
    longest = run = 0
    for i, value in enumerate(history + shifts):
        work = value in WORK_SHIFTS and not (value == 'night' and st['excludeNightFromConsecutive'])
        run = run + 1 if work else 0
        if i >= len(history):
            longest = max(longest, run)
    yield '最長連勤', f'{longest}日', longest
    yield '残業回数', f'{shifts.count("overtime")}回', shifts.count('overtime')
    yield '公休', f'{shifts.count("off")}日', -shifts.count('off')


def personal_changes(p, before, after):
    # 比率の基準をそろえる。本人の勤務が同じなのに周囲の変化で悪化扱いしない。
    target = ab_ratio_report(p, after)['targetAPercent']
    changes = []
    for st in p['staff']:
        sid = st['id']
        if before[sid] == after[sid]:
            continue
        old, new = [{k: (v, cost) for k, v, cost in _measures(p, st, rows[sid], target)}
                    for rows in (before, after)]
        for label in dict.fromkeys([*old, *new]):
            a, x = old.get(label, ('該当なし', None))
            b, y = new.get(label, ('該当なし', None))
            if a != b:
                comparable = x is not None and y is not None
                changes.append(dict(staff=sid, label=label, before=a, after=b,
                                    worse=comparable and y > x, better=comparable and y < x))
    return sorted(changes, key=lambda c: (not c['worse'], not c['better']))


def _scope(before, rows):
    changed = [(sid, d) for sid, row in rows.items() for d in row if before[sid][d] != row[d]]
    return len(changed), {sid for sid, _ in changed}, {d for _, d in changed}


def _ab_choices(p, before, rows):
    # 自動で変わったA/Bを元に戻し、同じ日の別の人に引き受けてもらう。
    both = shuffled(s['id'] for s in p['staff'] if s['type'] != 'part' and s['dayShiftType'] == 'both')
    for a in both:
        days = shuffled(d for d, now in rows[a].items()
                        if {before[a][d], now} == {'early', 'late'} and int(d) not in p['adjustments'].get(a, {}))
        if not days:
            continue
        # 1日ずつ移すと変更人数が増えて採れない場合に、同じ相手へまとめて移す案も調べる。
        groups = [days] if len(days) > 1 else []
        groups.extend([d] for d in days)
        for group in groups:
            old = {d: before[a][d] for d in group}
            new = {d: rows[a][d] for d in group}
            for b in both:
                if all(rows[b][d] == before[b][d] == old[d] and int(d) not in p['adjustments'].get(b, {})
                       for d in group):
                    yield {**rows, a: {**rows[a], **old}, b: {**rows[b], **new}}


def refine(raw, p, before, first, deadline, allow_wider):
    """元の枠の残りから最大0.2秒。例外なしで最少を確認できたときだけ呼ぶ。"""
    from .engine import _checked_swap
    deadline = min(deadline, monotonic() + .2)
    checked = _checked_swap(raw, p, deadline, False, lambda _: False)
    size, people, dates = _scope(before, first)
    tail = [str(d) for d in range(p['days'] - 6, p['days'] + 1)]

    def accept(rows, other, *, extra=False):
        count, who, when = _scope(before, other)
        if extra:
            if not size < count <= size + 2 or len(who - people) > 1 or len(when - dates) > 1:
                return False
        elif count != size or len(who) > len(people) or when != dates:
            return False
        # 最少案と異なる繰越を生まない。個人差を他の人・別の指標に移さない。
        if any(row[d] != rows[sid][d] for sid, row in other.items() for d in tail):
            return False
        changes = personal_changes(p, rows, other)
        if any(c['worse'] for c in changes):
            return False
        if not any(c['better'] and (c['staff'], c['label']) in losses for c in changes):
            return False
        return checked(rows, other)

    best = first
    losses = {(c['staff'], c['label']) for c in personal_changes(p, before, first) if c['worse']}
    if not losses:
        return first, None
    for candidate in _ab_choices(p, before, first):
        if monotonic() >= deadline:
            break
        if accept(first, candidate):
            best = candidate
            break
    if monotonic() < deadline:
        best = interval_spacing.polish(p, best, deadline, accept)
    if allow_wider and monotonic() < deadline:
        size, people, dates = _scope(before, best)
        losses = {(c['staff'], c['label']) for c in personal_changes(p, before, best) if c['worse']}
        if losses:
            wider = interval_spacing.polish(p, best, deadline,
                                             lambda rows, other: rows is best and accept(rows, other, extra=True))
            if wider is not best:
                return best, wider
    return best, None
