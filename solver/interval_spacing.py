"""月内の回数だけでは拾えない、夜勤・残業の開始間隔を同日交換で改善する。"""
from collections import Counter
from itertools import combinations, pairwise
from time import monotonic

from .night_distribution import _window_stats
from .overtime_cycles import report as cycles
from .overtime_spacing import burden
from .period_balance import eligible_shifts, row_cost
from .search_order import ranked, shuffled


def _profile(days, starts, previous):
    # 前期内だけの組は数えない。前期に記録がない勤務は今期内の開始日だけで比べる。
    dates = starts if previous is None else [previous, *starts]
    gaps = sorted(b - a for a, b in pairwise(dates))
    longest_blank = max(starts[0] - 1, days - starts[-1], gaps[-1] - 1 if gaps else 0)
    return gaps, longest_blank


def _gain(before, after):
    # 昇順で最初に違う日数を比べる。最短が同じでも、その組数が増える交換を退ける。
    improvements = []
    for (old, limit), (new, blank) in zip(before, after):
        if new < old or blank > limit:
            return None
        if new > old:
            # 短い間隔の解消を優先し、同じなら伸び幅が大きい順。
            improvements.append(next((x, x - y) for x, y in zip(old, new) if x != y))
    return min(improvements, default=None)


def _starts(p, rows, shift):
    n = p['days']
    starts, last, old = {}, {}, {}
    for st in p['staff']:
        sid = st['id']
        if shift not in eligible_shifts(st):
            continue
        dates = [d for d in range(1, n + 1) if rows[sid][str(d)] == shift]
        if dates:
            starts[sid] = dates
            last[sid] = next((-i for i, value in enumerate(reversed(p['history'][sid])) if value == shift), None)
            old[sid] = _profile(n, dates, last[sid])
    return starts, last, old


def _moves(p, rows, shift, protected, deadline):
    n = p['days']
    width = 3 if shift == 'night' else 1
    starts, last, old = _starts(p, rows, shift)
    for a, b in combinations(sorted(starts), 2):
        left, right = rows[a], rows[b]
        for i in starts[a]:
            if i in protected[a] or i in protected[b] or i in starts[b]:
                continue
            for j in starts[b]:
                if monotonic() >= deadline:
                    return
                if j in protected[a] or j in protected[b] or j in starts[a]:
                    continue
                # 夜勤日が1〜2日違う場合、重なる明け・公休を一度だけ交換する。
                span = {d for start in (i, j) for d in range(start, min(n + 1, start + width))}
                changed = [d for d in span if left[str(d)] != right[str(d)]]
                if any(d in protected[a] or d in protected[b]
                       or right[str(d)] in p['excludedShifts'].get(a, {}).get(d, ())
                       or left[str(d)] in p['excludedShifts'].get(b, {}).get(d, ()) for d in changed):
                    continue
                counts = Counter(left[str(d)] for d in changed)
                if counts != Counter(right[str(d)] for d in changed) or counts[shift] != 1:
                    continue
                # 別の勤務の間隔を動かさず、各人の勤務別回数と日別の人数をすべて保つ。
                if (shift == 'night' and counts['overtime']) or (shift == 'overtime' and (counts['night'] or counts['nightOff'])):
                    continue
                after = []
                for sid, out, incoming in ((a, i, j), (b, j, i)):
                    dates = sorted(incoming if day == out else day for day in starts[sid])
                    after.append(_profile(n, dates, last[sid]))
                gain = _gain((old[a], old[b]), after)
                if gain is not None:
                    yield gain, a, b, changed


def polish(p, rows, deadline, accept):
    """各人の短い側の間隔列と最長空白を守る。期限内に確認できた表だけを返す。"""
    protected = {sid: {d for field in ('requests', 'shiftRequests', 'locked', 'adjustments')
                       for d in p[field].get(sid, ())} for sid in rows}
    while monotonic() < deadline:
        moves = [(key, shift, a, b, changed) for shift in ('overtime', 'night')
                 for key, a, b, changed in _moves(p, rows, shift, protected, deadline)]
        if not moves or monotonic() >= deadline:
            break
        previous_cycles = cycles(p, rows)
        for _, shift, a, b, changed in ranked(moves, key=lambda v: v[:2]):
            if monotonic() >= deadline:
                return rows
            candidate = {**rows, a: dict(rows[a]), b: dict(rows[b])}
            for d in map(str, changed):
                candidate[a][d], candidate[b][d] = rows[b][d], rows[a][d]
            if any(row_cost(p['days'], candidate[sid], shift) > row_cost(p['days'], rows[sid], shift)
                   for sid in (a, b)) or cycles(p, candidate) != previous_cycles:
                continue
            if accept(rows, candidate) and monotonic() < deadline:
                rows = candidate
                break
        else:
            break
    return rows


def _burden(p, st, row, weekend):
    # 前期のない日を「公」にしない。最長連勤と、上限内でも長い連勤の回数を個人別に比べる。
    sid = st['id']
    known = p['historyVerification']['providedDays'][sid]
    history = p['history'][sid][-known:] if known else []
    days = [row[str(i)] for i in range(1, p['days'] + 1)]
    run = longest = long_runs = quick = single = 0
    last = earlier = None
    for i, shift in enumerate(history + days, -known):
        if shift in ('off', 'nightOff') or shift == 'night' and st['excludeNightFromConsecutive']:
            run = 0
        else:
            run += 1
        if i >= 0:
            longest = max(longest, run)
            long_runs += run >= 4
            quick += last == 'late' and shift in ('early', 'overtime')
            single += earlier == shift == 'off' and last not in ('off', 'nightOff')
        earlier, last = last, shift
    starts = sum(days[i] not in ('off', 'nightOff') for i in weekend)
    blocks = sum(days[i:i + 2] == ['off', 'off'] and (not i or days[i - 1] != 'off')
                 for i in range(len(days) - 1))
    crowd = []
    for kind in ('early', 'late'):
        limit = (10 * days.count(kind) + len(days) - 1) // len(days)
        crowd.append(sum(max(0, days[i:i + 10].count(kind) - limit) for i in range(len(days) - 9)))
    return longest, long_runs, quick, single, starts, -blocks, *crowd


def _pairs(p, rows, shift, weekend, deadline):
    # 同じ種類を一つずつ交換。夜勤は明けと公休を含めて動かし、期末7日には一切触れない。
    n = p['days']
    width = 3 if shift == 'night' else 1
    starts, last, old = _starts(p, rows, shift)
    owners = [(d, sid) for sid, dates in starts.items() for d in dates if d + width - 1 <= n - 7]
    for (i, a), (j, b) in combinations(owners, 2):
        if monotonic() >= deadline:
            return
        if a == b or i in starts[b] or j in starts[a] or ((i - 1 in weekend) != (j - 1 in weekend)):
            continue
        profiles = []
        updated = []
        for sid, out, incoming in ((a, i, j), (b, j, i)):
            dates = sorted(incoming if day == out else day for day in starts[sid])
            profiles.append(_profile(n, dates, last[sid]))
            updated.append(dates)
        gain = _gain((old[a], old[b]), profiles)
        if gain is None:
            continue
        left, right = set(range(i, i + width)), set(range(j, j + width))
        ends = zip(sorted(left - right), sorted(right - left))
        if any(rows[sid][str(d)] not in ('early', 'late', 'off')
               for u, v in ends for sid, d in ((a, v), (b, u))):
            continue
        # 全体で良くなっても、片方に短い間隔の集中を移さない。
        def concentration(days):
            if shift == 'overtime':
                return burden(days)
            return sum(item['penalty'] for item in _window_stats(n, days).values())

        if all(concentration(new) <= concentration(starts[sid]) for sid, new in zip((a, b), updated)):
            yield gain, shift, a, b, i, j


def rotate(p, rows, deadline, accept):
    """日勤または公休でつなぐ交換。従来の2人交換・順位は変えない。"""
    if monotonic() >= deadline:
        return rows
    staff = {st['id']: st for st in p['staff'] if st['type'] != 'part'}
    weekend = {i for i in range(p['days']) if (p['start'].weekday() + i) % 7 >= 5}
    candidates = (move for shift in ('night', 'overtime') for move in _pairs(p, rows, shift, weekend, deadline))
    moves = ranked(candidates, key=lambda v: v[:2])
    if not moves or monotonic() >= deadline:
        return rows
    helper_order = shuffled(staff)
    day_order = shuffled(range(1, p['days'] - 6))
    previous_cycles = cycles(p, rows)
    before = {}

    def safe(sid, row):
        if sid not in before:
            before[sid] = _burden(p, staff[sid], rows[sid], weekend)
        return all(x <= y for x, y in zip(_burden(p, staff[sid], row, weekend), before[sid]))

    for _, shift, a, b, i, j in moves:
        if monotonic() >= deadline:
            break
        # まず同じ日の担当を交換。夜勤時は移る明け・公休の重なりを二度交換しない。
        candidate = {**rows, a: dict(rows[a]), b: dict(rows[b])}
        width = 3 if shift == 'night' else 1
        for d in {str(day + k) for day in (i, j) for k in range(width)}:
            candidate[a][d], candidate[b][d] = rows[b][d], rows[a][d]
        if any(row_cost(p['days'], candidate[s], shift) > row_cost(p['days'], rows[s], shift)
               for s in (a, b)):
            continue
        extra = Counter(candidate[a].values()) - Counter(rows[a].values())
        deficit = Counter(rows[a].values()) - Counter(candidate[a].values())
        if extra.total() != 1 or deficit.total() != 1:
            continue
        # aの余分な勤務をbへ返す。日が異なる場合は、逆向きの2日を持つ人を介する。
        x, y = next(iter(extra)), next(iter(deficit))

        def dates(sid, source, target):
            for day in day_order:
                if monotonic() >= deadline:
                    return
                d = str(day)
                if candidate[sid][d] == source:
                    row = {**candidate[sid], d: target}
                    if safe(sid, row):
                        yield d, row

        # 交換済みのマスで回数を戻せるなら、新たな変更を増やさない日を先に試す。
        left = sorted(dates(a, x, y), key=lambda item: rows[a][item[0]] == candidate[a][item[0]])
        right = sorted(dates(b, y, x), key=lambda item: rows[b][item[0]] == candidate[b][item[0]])
        for u, first in left:
            for v, second in right:
                for sid in (helper_order if u != v else [None]):
                    if monotonic() >= deadline:
                        return rows
                    if sid is not None:
                        if sid in (a, b) or rows[sid][u] != y or rows[sid][v] != x:
                            continue
                        helper = {**rows[sid], u: x, v: y}
                        if not safe(sid, helper):
                            continue
                    table = {**rows, a: first, b: second}
                    if sid is not None:
                        table[sid] = helper
                    if cycles(p, table) == previous_cycles and accept(rows, table) and monotonic() < deadline:
                        return table
    return rows
