"""AとA残を合わせて、前期末から続く3日間の並びも調べる。"""

EARLY_SHIFTS = ('early', 'overtime')


def three_day_limits(history, flags):
    """各日のA・A残の有無（0/1またはモデル変数）から必須制約を作る。"""
    two_days_ago, yesterday = (int(shift in EARLY_SHIFTS) for shift in history[-2:])
    for flag in flags:
        yield two_days_ago + yesterday + flag <= 2
        two_days_ago, yesterday = yesterday, flag
