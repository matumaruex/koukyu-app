"""職員IDや日付の順で同点の候補が固定されないよう、探索用のコピーだけを並べ替える。"""
from random import shuffle


def shuffled(values):
    order = list(values)
    shuffle(order)
    return order


def ranked(values, *, key, reverse=False):
    # 安定ソートなので、評価が同じ候補の順だけが変わる。
    order = shuffled(values)
    order.sort(key=key, reverse=reverse)
    return order
