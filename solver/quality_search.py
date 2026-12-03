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

    def __init__(self, expression, incumbent, idle_since):
        super().__init__()
        self.expression, self.best = expression, incumbent
        self.last_improvement = idle_since
        self.improvements = 0
        self.found = False

    def on_solution_callback(self):
        self.found = True
        value = int(self.value(self.expression))
        if self.best is None or value < self.best:
            self.best = value
            self.last_improvement = time.monotonic()
            self.improvements += 1


def reconcile_resume(p, resume, rows, *, priority_of, has_priority, overtime_scaled):
    """仕上げで表が変わった後、最終表のスコープと一致する段階の証明だけを残す。

    一致しない段階があれば、その段階と以降の証明を失効させ、その段階から
    idle=0 で再開できる形にする。
    """
    if not resume:
        return resume
    proven = dict(resume.get('proven') or {})
    values = dict(resume.get('proofValues') or {})

    def value_of(name, a):
        if name == 'conditions':
            return priority_of(a) if has_priority else None
        if name == 'overtime':
            m = metrics(p, a)
            unit = OVERTIME_MONTHLY_LIMIT * len(p['staff']) + 1 if p['staffingTargetFirst'] else 0
            return m.get('surplusTotal', 0) * unit + m['overtimeTotal']
        if name == 'overtime_fairness':
            return metrics(p, a)['overtimeBalance'] if overtime_scaled else None
        return quality_value(p, a)

    def scope(name, a):
        return [value_of(k, a) for k in STAGES[:STAGES.index(name) + 1]]

    for name in STAGES:
        if proven.get(name) and values.get(name) != scope(name, rows):
            for later in STAGES[STAGES.index(name):]:
                proven.pop(later, None)
                values.pop(later, None)
            return dict(resume, stage=name, idle=0, proven=proven, proofValues=values)
    return resume


def search(model, p, *, seconds, priority, objective, overtime, new_solver,
           extract, priority_of, overtime_spread=None, initial_assignments=None, resume=None, idle_seconds=None, surplus=None, placement_addend=None, refine_placement=None):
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
        for name in list(proven):
            if candidate is None or proof_values.get(name) != proof_scope(name, candidate):
                proven.pop(name, None)
                proof_values.pop(name, None)

    check_proofs()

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
        progress = Progress(expression, value_of(name, candidate) if candidate is not None else None,
                            time.monotonic() - idle)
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
            found = extract(solver)
            if candidate is None or rank(found) <= rank(candidate):
                candidate = found
                actual_candidate = True
            check_proofs()
        stages.append({'stage': name, 'seconds': round(solver.wall_time, 3), 'status': solver.status_name(status),
                       'improvements': progress.improvements, 'stalled': bool(stalled),
                       'hintSeconds': round(hint_seconds, 3)})
        return progress, bool(stalled)

    if stage not in STAGES:
        stage = 'conditions'
    for name in STAGES[STAGES.index(stage):]:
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
                check_proofs()
        if name == 'placement' and placement_addend is not None:
            objective = objective + placement_addend()
            exprs[name] = expression = objective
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
    major_ready = False
    if candidate is not None:
        m = metrics(p, candidate)
        balanced = (arithmetic_proven(m) if not m['overtimeProportional'] or m.get('overtimePreferred')
                    else overtime_spread_proven)
        major_ready = (priority_proven and overtime_proven and balanced and m['extraOffSpread'] == 0)
    keep_going = not done and status != cp_model.INFEASIBLE
    reason = ('confirmed' if done and all_proven else 'stalled' if done
              else 'infeasible' if status == cp_model.INFEASIBLE
              else f'{pending}_unconfirmed')
    return {'solver': solver, 'status': status, 'candidate': candidate,
            'priorityProven': priority_proven,
            'priorityValue': priority_of(candidate) if candidate is not None and priority is not None else None,
            'overtimeProven': overtime_proven, 'overtimeSpreadProven': overtime_spread_proven,
            'lowerBound': lower_bound, 'priorityBound': priority_bound,
            'seconds': time.monotonic() - start,
            'info': {'stages': stages, 'done': done, 'unconfirmedStages': unconfirmed, 'majorQualityReady': bool(major_ready),
                     'continueRecommended': bool(keep_going),
                     'resume': {'stage': pending, 'idle': round(idle, 2), 'proven': proven,
                                'proofValues': {k: proof_values[k] for k in proven}} if keep_going else None,
                     'idleSeconds': limits, 'reason': reason,
                     'lastQualityImprovementSeconds': last_quality_improvement}}
