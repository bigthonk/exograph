def f(): pass  # trailing
def g():
    # lead
    pass
    # tail in block
# about h
@dec
# B
@dec2
def h(): a; b;

class A:
    x = 1
    # in A
def k():
    "doc" "more"
    def inner():
        return 1
      # mid
  # low

    y = 2
x, y = 1, 2
z = w = 3
obj.attr = 1
T: int
__all__ = ["a"]
A_B2 = 1
_ = 3
if True:
    CONST = 1
    def in_if(): pass
else:
    v2 = 2
class B: pass
class C(a.b.Base, Generic[T], make(), metaclass=M):
    """Doc""".strip()
    def m(self, a: "str", *args: a.b.C, k: Dict[str, List[int]] = f(1), **kw: int | None) -> Optional[x.Y]: pass
    async def am(self):
        "docstring", 1
    for i in x:
        j = 1
    with a as b:
        w = 1
    try:
        t = 1
    except E:
        e = 1
lam = lambda: (yield)
x += 1
(p) = 1
q = \
  5
def calls():
    a.b.c.d.e(1)
    a.b.c.d(2)
    a().b(3)
    a[0].b(4)
    (a).b(5)
    f"{inner(1)} {x.y(2)!r}"
    print(f'/pkg.Svc/Method', "/pkg.Svc/Method")
    self.x: int = g(1)
    requests.get("https://e.test/a" "b")
    client.post('/v1/x')
    return [
  1,
]
from __future__ import annotations
import a, b.c as d
from .x import (y, z as w)
from a import *
from .. import q
match x:
    case Point(x=1): pass
match: int = 3
type Alias = list[int]
def gen[T: int](x: T) -> T: pass
