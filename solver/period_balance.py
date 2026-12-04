"""勤務期間を2分割・3分割し、同じ職員・勤務の区間別回数の偏りを測る。"""
WEIGHT = 100


def sections(days, parts):
    return [range(i * days // parts, (i + 1) * days // parts) for i in range(parts)]


def build(model, days, x, staff_by_shift):
    terms = []
    for shift, staff_ids in staff_by_shift.items():
        for sid in staff_ids:
            for parts in (2, 3):
                counts = [sum(x[sid, d, shift] for d in block) for block in sections(days, parts)]
                high = model.new_int_var(0, days, '')
                low = model.new_int_var(0, days, '')
                model.add_max_equality(high, counts)
                model.add_min_equality(low, counts)
                excess = model.new_int_var(0, days, '')
                model.add_max_equality(excess, [0, high - low - 1])
                terms.append(excess)
    return WEIGHT * sum(terms)


def penalty(p, assignments):
    total = 0
    for st in p['staff']:
        if st['type'] == 'part':
            continue
        row = assignments[st['id']]
        for shift, eligible in [('night', st['nightShiftType'] != 'none'), ('overtime', st['canOvertime'])]:
            if eligible:
                for parts in (2, 3):
                    counts = [sum(row[str(d + 1)] == shift for d in block) for block in sections(p['days'], parts)]
                    total += max(0, max(counts) - min(counts) - 1)
    return total
