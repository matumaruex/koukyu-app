"""条件 → 必要人数の超過と残業合計 → 残業回数差 → 配置の順に改善する。
各段階は、最少と証明できたとき、または一定時間良くならなかったときに次の段階へ進む。
証明を待ち続けて次の段階に届かない、時間で区切って良くなっている途中で打ち切る、の両方を避けるため。
60秒ずつの呼び出しに分けても続きから再開できるよう、段階と「最後に良くなってからの秒数」を返す。"""
import threading
import time
from ortools.sat.python import cp_model
from .input_data import OVERTIME_MONTHLY_LIMIT
from .background_normal import allocation_rank
from .allocation import metrics, quality_value
from .overtime_preference import arithmetic_proven

STAGES = ('conditions', 'overtime', 'overtime_fairness', 'placement')
# 何秒良くならなかったら次の段階へ進むか。2026年10月の実測（偽名11人の設定・5条件）で、
# 改善と改善の間隔は最大で 条件26秒・残業21秒・配置9秒だったが、人数不足が出る月は条件段階で
# 30秒以上空いてから不足が減った例があった。人数不足は最優先なので条件段階は長めにとる。
# 夜勤を必須にすると、不足のない月の条件段階は数秒で証明できるため、長くしても待ち時間は増えない。
# 残業回数差の30秒は配置段階に合わせた初期設定。公平化段階の実測に基づく値ではない。
# 3.41：条件と残業を90秒に延ばした。並行8でも、CPU1つでは残業が29→28回に下がるまで最大44秒、
# 人数不足の月の条件段階は改善の間が30秒以上空くことがあり、40秒・60秒では最少に届く前に次へ進む回があったため。
IDLE_SECONDS = {'conditions': 90, 'overtime': 90, 'overtime_fairness': 30, 'placement': 60}


class Progress(cp_model.CpSolverSolutionCallback):
    """この段階の評価値が良くなった時刻を記録する。元の表と同じ値は改善に数えない。"""

    def __init__(self, evaluate, incumbent, idle_since):
        super().__init__()
        self.evaluate, self.best = evaluate, incumbent
        self.best_rows = None
        self.last_improvement = idle_since
        self.improvements = 0
        self.found = False

    def on_solution_callback(self):
        self.found = True
        value, rows = self.evaluate(self)
        if self.best is None or value < self.best:
            self.best, self.best_rows = value, rows
            self.last_improvement = time.monotonic()
            self.improvements += 1


def _major_ready(p, rows, priority_proven, overtime_proven, overtime_spread_proven):
    if rows is None:
        return False
    m = metrics(p, rows)
    balanced = (arithmetic_proven(m) if not m['overtimeProportional'] or m.get('overtimePreferred')
                else overtime_spread_proven)
    return bool(priority_proven and overtime_proven and balanced and m['extraOffSpread'] == 0)


def reconcile_proofs(result, p, before, rows, *, placement_improved):
    """仕上げ後の表に適用できる探索の証明だけを残す。"""
    active = result['activeStages']
    proof_scope = result['proofScope']
    proofs = result['proofValues']
    scopes = {name: proof_scope(name, rows) for name in active}
    invalid = next((name for name in active if name in proofs and proofs[name] != scopes[name]), None)
    info = result['info']
    pending = (info.get('resume') or {}).get('stage')
    conditions_changed = 'conditions' in scopes and scopes['conditions'] != proof_scope('conditions', before)
    if 'conditions' in scopes:
        result['priorityValue'] = scopes['conditions'][0]
    if conditions_changed or invalid == 'conditions':
        result['priorityBound'] = None
    if invalid or scopes['placement'] != proof_scope('placement', before):
        result['lowerBound'] = None
    if invalid is None:
        if placement_improved and info.get('reason') == 'stalled' and 'placement' in info['unconfirmedStages']:
            info.update(done=False, continueRecommended=True, reason='placement_unconfirmed',
                        resume={'stage': 'placement', 'idle': 0, 'proven': dict.fromkeys(proofs, True),
                                'proofValues': dict(proofs)})
        elif ((pending == 'placement' and placement_improved) or
              (pending in scopes and pending != 'placement' and scopes[pending] != proof_scope(pending, before))):
            info['resume']['idle'] = 0
        return

    retained = {name: proofs[name] for name in active[:active.index(invalid)] if name in proofs}
    restart = min(invalid, pending, key=STAGES.index) if pending else invalid
    priority_proven = 'conditions' not in active or 'conditions' in retained
    overtime_proven = priority_proven and 'overtime' in retained
    spread_proven = 'overtime_fairness' in retained
    result.update(proofValues=retained, priorityProven=priority_proven,
                  overtimeProven=overtime_proven, overtimeSpreadProven=spread_proven)
    if result['status'] == cp_model.OPTIMAL:
        result['status'] = cp_model.FEASIBLE
    info.update(done=False, continueRecommended=True, reason=f'{restart}_unconfirmed',
                unconfirmedStages=[name for name in active if name not in retained],
                majorQualityReady=_major_ready(p, rows, priority_proven, overtime_proven, spread_proven),
                resume={'stage': restart, 'idle': 0, 'proven': dict.fromkeys(retained, True), 'proofValues': retained})


def search(model, p, *, seconds, priority, objective, overtime, new_solver,
           extract, priority_of, overtime_spread=None, initial_assignments=None, resume=None, idle_seconds=None,
           surplus=None, placement_addend=None, refine_placement=None, rank_of=None, pause_after_conditions=None):
    limits = dict(IDLE_SECONDS, **(idle_seconds or {}))
    start = time.monotonic()
    resume = resume or {}
    candidate = initial_assignments
    actual_candidate = False
    stages = []
    solver, status = None, cp_model.UNKNOWN
    proven = {k: bool(v) for k, v in (resume.get('proven') or {}).items() if k in STAGES}
    proof_values = dict(resume.get('proofValues') or {})
    stage = resume.get('stage', 'conditions')
    idle = float(resume.get('idle', 0))
    pending = None
    priority_bound = lower_bound = last_quality_improvement = None
    # 超過1人分の改善を、全員の月間残業を足しても逆転できないようにする。
    # 同じ値なら超過と残業合計の両方が一致するため、続きの証明にも使える。
    surplus_unit = OVERTIME_MONTHLY_LIMIT * len(p['staff']) + 1 if surplus is not None else 0
    staffing_and_overtime = overtime if surplus is None else surplus * surplus_unit + overtime
    exprs = {'conditions': priority, 'overtime': staffing_and_overtime,
             'overtime_fairness': overtime_spread, 'placement': objective}

    def remaining():
        return max(0.0, seconds - (time.monotonic() - start))

    def rank(a):
        if rank_of is not None:
            return rank_of(a)
        upper = priority_of(a) if priority is not None else 0
        if p.get('overtimeSpacing'):
            return upper, allocation_rank(metrics(p, a))
        return upper, quality_value(p, a)

    def value_of(name, a):
        if name == 'conditions':
            return priority_of(a)
        if name == 'overtime':
            current = metrics(p, a)
            return current.get('surplusTotal', 0) * surplus_unit + current['overtimeTotal']
        if name == 'overtime_fairness':
            # 出勤できる日数で換算した回数の差（計算の式 overtime_spread と同じ値）。
            return metrics(p, a)['overtimeBalance']
        return quality_value(p, a)

    def proof_scope(name, a):
        # 証明は「この上位条件・合計で、この値が最少」という記録。
        return [value_of(k, a) if exprs[k] is not None else None
                for k in STAGES[:STAGES.index(name) + 1]]

    def check_proofs():
        # 別の候補や旧版の数値なしの証明を、今の表へ付け替えない。
        invalid = None
        for name in STAGES:
            if name in proven and ((invalid is not None and rank_of is not None)
                                   or candidate is None or proof_values.get(name) != proof_scope(name, candidate)):
                proven.pop(name, None)
                proof_values.pop(name, None)
                invalid = invalid or name
        return invalid

    invalid = check_proofs()
    if stage not in STAGES:
        stage = 'conditions'
    if rank_of is not None and invalid is not None and STAGES.index(invalid) <= STAGES.index(stage):
        stage, idle = invalid, 0

    def hints():
        model.clear_hints()
        if candidate is None:
            return 0
        variables = {v.name: model.get_int_var_from_proto_index(i)
                     for i, v in enumerate(model.proto.variables)}
        for sid, row in candidate.items():
            for d in range(p['days']):
                shift = row[str(d + 1)]
                for k in ('off', 'early', 'late', 'overtime', 'night', 'nightOff', 'part'):
                    model.add_hint(variables[f'{sid}_{d}_{k}'], int(k == shift))
        if remaining() < .25:
            return 0
        # 勤務だけのヒントでは、回数・人数・A/B比率などの補助変数を
        # 再構築できず、検査済みの表にさえ戻れないことがある。
        # 勤務を固定した小さな計算で全変数のヒントを補う。証明には使わない。
        hint_start = time.monotonic()
        completion_model = model.clone()
        completion = new_solver(min(1.0, remaining() / 4))
        completion.parameters.num_search_workers = 1
        completion.parameters.fix_variables_to_their_hinted_value = True
        completed = completion.solve(completion_model)
        if completed in (cp_model.FEASIBLE, cp_model.OPTIMAL):
            model.clear_hints()
            for i in range(len(model.proto.variables)):
                model.add_hint(model.get_int_var_from_proto_index(i),
                               completion.value(completion_model.get_int_var_from_proto_index(i)))
        return time.monotonic() - hint_start

    def run(name, expression, idle):
        nonlocal solver, status, candidate, actual_candidate
        model.minimize(expression)
        hint_seconds = hints()
        solver = new_solver(max(0.000001, remaining()))
        if name == 'placement' and rank_of is not None:
            # 配置では採用順位で全候補を比較し、探索の最終解より良い途中の表も保持する。
            def evaluate(solution):
                rows = extract(solution)
                return rank_of(rows), rows
            incumbent = rank_of(candidate) if candidate is not None else None
        else:
            def evaluate(solution):
                return int(solution.value(expression)), None
            incumbent = value_of(name, candidate) if candidate is not None else None
        progress = Progress(evaluate, incumbent, time.monotonic() - idle)
        stalled, finished = [], threading.Event()

        def watch():
            while not finished.wait(0.1):
                # 表がある状態で一定時間良くならなければ、この段階を終える（表がない間は探し続ける）。
                if ((candidate is not None or progress.found)
                        and time.monotonic() - progress.last_improvement >= limits[name]):
                    stalled.append(True)
                    solver.stop_search()
                    return

        thread = threading.Thread(target=watch, daemon=True)
        thread.start()
        try:
            status = solver.solve(model, progress)
        finally:
            finished.set()
            thread.join()
        if status in (cp_model.FEASIBLE, cp_model.OPTIMAL):
            found = progress.best_rows if progress.best_rows is not None else extract(solver)
            if candidate is None or found == candidate:
                adopt = True
            else:
                found_rank, incumbent_rank = rank(found), rank(candidate)
                # 新方式では勤務が異なる同点候補へ切り替えない。同じ値の証明はこの表に付けられる。
                adopt = found_rank < incumbent_rank or (rank_of is None and found_rank == incumbent_rank)
            if adopt:
                candidate = found
                actual_candidate = True
            check_proofs()
        # 短い呼び出しでは監視スレッドの次の確認より早く探索が終わることもある。
        idle_limit_reached = bool(stalled)
        if name == 'placement' and rank_of is not None:
            idle_limit_reached = candidate is not None and time.monotonic() - progress.last_improvement >= limits[name]
        stages.append({'stage': name, 'seconds': round(solver.wall_time, 3), 'status': solver.status_name(status),
                       'improvements': progress.improvements, 'stalled': idle_limit_reached,
                       'hintSeconds': round(hint_seconds, 3)})
        return progress, idle_limit_reached

    for name in STAGES[STAGES.index(stage):]:
        # 不足の最少が確定してからだけ、仮配分の入れ替えに残り時間を渡す。
        # 元の下書きは同じ配分で次の段階から再開できる。
        if (name == 'overtime' and pause_after_conditions and proven.get('conditions')
                and remaining() >= 1 and pause_after_conditions(candidate)):
            pending = name
            break
        expression = exprs[name]
        if expression is None:
            idle = 0
            continue
        if remaining() <= 0.001:
            pending = name
            break
        if candidate is not None:
            # 途中で上位条件が良くなった場合も、最新候補の値で次を探す。
            # 古い上限で探して上位条件が悪い最適解を捨てる食い違いを防ぐ。
            for higher in STAGES[:STAGES.index(name)]:
                if exprs[higher] is not None:
                    model.add(exprs[higher] <= value_of(higher, candidate))
            if name == 'conditions' and priority is not None:
                model.add(priority <= priority_of(candidate))
        if candidate is not None and name != 'conditions':
            # 合計や回数差だけを探す段階に、配置の大きな重みを持ち込まない。
            # 候補の採用時には rank で上位条件と総合評価を検査する。
            # 公平化や配置でも、人数超過と残業合計の評価を維持する。通信をまたいでも維持する。
            current = metrics(p, candidate)
            target_value = current.get('surplusTotal', 0) * surplus_unit + current['overtimeTotal']
            model.add(staffing_and_overtime <= target_value)
            if proven.get('overtime') or name in ('overtime_fairness', 'placement'):
                # 公平化では、ここまでに得た合計を固定して配分だけを探す。
                # 合計の最少証明とは別。未証明の合計削減は残業段階で扱う。
                model.add(staffing_and_overtime == target_value)
                if name == 'overtime_fairness' and overtime_spread is not None:
                    model.add(overtime_spread >= current['overtimeIdealBalance'])
        if name == 'placement' and refine_placement and candidate is not None and remaining() >= 5:
            refined = refine_placement(candidate, min(12, remaining() / 3))
            if refined is not candidate and rank(refined) < rank(candidate):
                candidate = refined
                actual_candidate = True
                if rank_of is not None:
                    idle = 0
                    last_quality_improvement = round(time.monotonic() - start, 3)
                check_proofs()
        if name == 'placement' and placement_addend is not None:
            objective = objective + placement_addend()
            exprs[name] = expression = objective
            if remaining() <= 0.001:
                pending = name
                break
        if name == 'placement' and candidate is not None:
            model.add(objective <= quality_value(p, candidate))
        progress, stalled = run(name, expression, idle)
        if name == 'conditions' and status in (cp_model.FEASIBLE, cp_model.OPTIMAL):
            priority_bound = solver.best_objective_bound
        if name == 'placement':
            lower_bound = solver.best_objective_bound
            if progress.improvements:
                last_quality_improvement = round(progress.last_improvement - start, 3)
        if status == cp_model.INFEASIBLE or candidate is None:
            # 不成立の証明、または時間内に表がまだない。
            pending = None if status == cp_model.INFEASIBLE else name
            idle = 0
            break
        certified = (status == cp_model.OPTIMAL
                     and value_of(name, candidate) == int(solver.value(expression)))
        if certified:
            proven[name] = True
            proof_values[name] = proof_scope(name, candidate)
        if certified or stalled:
            # この段階の値を固定して次へ。証明済みなら最少、未証明なら「今より悪くしない」。
            model.add(expression <= value_of(name, candidate))
            idle = 0
            continue
        # この呼び出しの時間切れ。同じ段階の続きから再開する。
        pending = name
        idle = time.monotonic() - progress.last_improvement
        break

    # 公平化を未確認で打ち切っても、残った全体時間で別の探索を試せるようにする。
    # 算術理想に達した通常配分や、この合計で差を証明できた配分は再試行しない。
    if pending is None and candidate is not None and status != cp_model.INFEASIBLE:
        current = metrics(p, candidate)
        arithmetic = arithmetic_proven(current)
        if overtime_spread is not None and not arithmetic and not proven.get('overtime_fairness'):
            pending, idle = 'overtime_fairness', 0
    done = pending is None and status != cp_model.INFEASIBLE
    unconfirmed = [k for k in STAGES if exprs[k] is not None and not proven.get(k)]
    all_proven = False
    if candidate is not None and status != cp_model.INFEASIBLE:
        all_proven = not unconfirmed
        status = cp_model.OPTIMAL if all_proven else cp_model.FEASIBLE if actual_candidate else cp_model.UNKNOWN
    if solver is None:
        solver = cp_model.CpSolver()
    priority_proven = priority is None or bool(proven.get('conditions'))
    overtime_proven = priority_proven and bool(proven.get('overtime'))
    # 固定した合計での回数差の証明。合計自体が最少との証明は要求しない。
    overtime_spread_proven = bool(proven.get('overtime_fairness'))
    major_ready = _major_ready(p, candidate, priority_proven, overtime_proven, overtime_spread_proven)
    keep_going = not done and status != cp_model.INFEASIBLE
    reason = ('confirmed' if done and all_proven else 'stalled' if done
              else 'infeasible' if status == cp_model.INFEASIBLE
              else f'{pending}_unconfirmed')
    return {'solver': solver, 'status': status, 'candidate': candidate,
            'priorityProven': priority_proven,
            'priorityValue': priority_of(candidate) if candidate is not None and priority is not None else None,
            'overtimeProven': overtime_proven, 'overtimeSpreadProven': overtime_spread_proven,
            'lowerBound': lower_bound, 'priorityBound': priority_bound,
            'activeStages': tuple(k for k in STAGES if exprs[k] is not None),
            'proofScope': proof_scope,
            'proofValues': {name: proof_values[name] for name in proven if proven[name]},
            'seconds': time.monotonic() - start,
            'info': {'stages': stages, 'done': done, 'unconfirmedStages': unconfirmed, 'majorQualityReady': bool(major_ready),
                     'continueRecommended': bool(keep_going),
                     'resume': {'stage': pending, 'idle': round(idle, 2), 'proven': proven,
                                'proofValues': {k: proof_values[k] for k in proven}} if keep_going else None,
                     'idleSeconds': limits, 'reason': reason,
                     'lastQualityImprovementSeconds': last_quality_improvement}}
