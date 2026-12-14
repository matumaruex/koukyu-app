"""テストと性能測定で共用する、毎回独立した架空の勤務条件。"""


def fixture(month=2):
    staff = [
        dict(id=f'staff_{i:02}', type='full', monthlyDaysOff=9,
             nightShiftType='all' if i <= 7 else 'none',
             maxConsecutive=2 if i == 1 else 4, canOvertime=i <= 9)
        for i in range(1, 13)
    ]
    staff.insert(7, dict(id='morning', type='part', monthlyDaysOff=9,
                         startTime='07:00', endTime='12:00', maxDaysPerWeek=5,
                         maxConsecutive=4, nightShiftType='none', canOvertime=False))
    return dict(year=2026, month=month, staff=staff, requiredStaff=[3, 4, 3],
                maxReducedSundays=2, maxExtraOffSpread=1, requests={}, history={}, locked={})
