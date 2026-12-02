import os
from collections import defaultdict as dd


class Stack:
    def __init__(self):
        self.items = []

    def push(self, item):
        self.items.append(item)


def total(values):
    result = 0
    for value in values:
        if value > 0:
            result += value
    return result


print(total([1, 2, 3]))
