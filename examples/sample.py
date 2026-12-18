"""PolyConvert example: a small Python program."""

import math
import json


def greet(name):
    return f"Hello, {name}!"


def total(values):
    acc = 0
    for v in values:
        if v > 0:
            acc += v
        else:
            continue
    return acc


class Accumulator:
    def __init__(self, start=0):
        self.value = start

    def add(self, n):
        self.value += n
        return self.value

    def reset(self):
        self.value = 0


def main():
    acc = Accumulator()
    for i in range(5):
        acc.add(i * i)
    print(greet("world"))
    print("total:", acc.value)
    print("sqrt:", math.sqrt(acc.value))


if __name__ == "__main__":
    main()
