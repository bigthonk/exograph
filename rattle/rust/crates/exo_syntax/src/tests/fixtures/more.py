import os
app = make()

# doc for index
@app.route("/", methods=["GET", "POST"])
@limiter(5)(x)
def index():
    return render("x")

@router.get("/items/{id}")
async def item(id: int): ...

@app.api_route("/z")
@staticmethod
def z(): pass

class K(Base):
    # about m
    @property
    # inner
    def m(self): return self._m
    @m.setter
    def m(self, v):
        """Doc."""
        self._m = v

    A: ClassVar[int] = 3
    def n(self):
        x = requests.get(f"https://h.test/{self.a(1)}/b")
        def deep():
            class L:
                q = 1
        return x

def after():
	if x:
		pass
	# tab comment
	return 1
if x: y = 1; Z = 2
else: w = lambda q: q(1)
try:
    import a.b
except (A, B) as e:
    raise E(1) from e
finally:
    pass
with open("f") as fh, lock():
    data = fh.read()
while (n := next(it)):
    pass
for a, b in pairs(): print(a)
async def co():
    async with s.get("http://h.test/x") as r:
        await r.json()
    async for i in aiter(): pass
match cmd:
    case [Go(x), *rest] if ok(x):
        run(x)
    case _:
        pass
print(match(1), case(2), type(3))
x = y = f(1)
d = {"a": g(2), **h()}
s = a[1:f(2)]
t: "T" = 1
u: list[Q.R] = []
(v): int = 2
obj.w: W = 1
def p(a, /, b=k(1), *, c: C = C(), **kw) -> "R": pass
def q(
    a,
    b,
): return 1
class M(metaclass=Meta): pass
class N(a.b(), *mixins, **kw): pass
lambda: f(1)
assert f(2), g(3)
del x
global gg
r = yield x
r2 = x if c() else y
big = (
    1 +
    2
)
"""module tail string"""
def last(): pass
# trailing comment at end
