def f(mock, x, y):
    type(mock)._m = checksig
    type(mock).__signature__ = sig
    type(x).a.b = f(y)
    type(x)[1] = 3
    type(x)
    type(x).a
    type (x) = y
    type(x).a = b.c
    type(x).a = b.c(d).e
    type(x).a = [b, c]
    type(x).a = b[c]
    type(x).a = b | None
    type(x).a = "s"
    type(x).a = lambda q: q
    type(x).a = y; g(1)
    type(g(x)).a = y
    type(x.z).a = y
    type(x).a = (y)
    type(x).a += y
    type(x).a = b = c
    type(x).a = b, c
    z = type(x)
    type(self).count = type(self).count + 1
type X = int
type Y[T] = list[T]
type(a).b = c
