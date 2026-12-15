"""月内の回数だけでは拾えない、夜勤・残業の開始間隔を同日交換で改善する。"""
from collections import Counter
from itertools import combinations, pairwise
from time import monotonic

from .overtime_cycles import report as cycles
from .period_balance import eligible_shifts, row_cost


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


def _moves(p, rows, shift, protected, deadline):
    n = p['days']
    width = 3 if shift == 'night' else 1
    weekend = {d for d in range(1, n + 1) if (p['start'].weekday() + d - 1) % 7 >= 5}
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
                # 土日の勤務開始日数を一方から他方へ移さない。明けは開始日に含めない。
                if sum((left[str(d)] not in ('off', 'nightOff')) - (right[str(d)] not in ('off', 'nightOff'))
                       for d in changed if d in weekend):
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
        for _, shift, a, b, changed in sorted(moves):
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
