"""Edge cases exercised by the conversion tests."""

PI = 3.14159


def shapes(r):
    area = PI * r ** 2
    circ = 2 * PI * r
    return area, circ


def strings(name):
    return f"hi {name} " + str(10) + "!"


class Container:
    def __init__(self):
        self.items = []

    def push(self, x):
        self.items.append(x)
        return len(self.items)


def main():
    c = Container()
    c.push(1)
    c.push(2)
    print(strings("bob"), shapes(2))
    data = {"a": 1, "b": 2}
    print(sum(data.values()))


if __name__ == "__main__":
    main()
