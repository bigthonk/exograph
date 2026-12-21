import os

def spaces():
    if True:
        return 1
    return 2

def tabs():
	if True:
		return 1
	return 2

def mixed():
	x = 1
        y = 2
	return x

def continued(a, \
        b):
    total = a + \
        b
    return total

def brackets(
    a,
  b,
        c=[
1,
2],
):
    return (a,
b,
            c)

def triple():
    """Doc with
def fake1(): pass
    and 'quotes' " inside."""
    x = '''
def fake2(): pass
'''
    return x

def prefixed():
    a = r"raw \\" + R"\"" + b'bytes # not comment' + rb"x" + Rb'y' + u"u" + f"{a!r:>{w}}"
    b = f"""
{call_in_f(1)}
def fake3(): pass
"""
    c = "# not a comment"  # a comment with "quote
    return a, b, c

@decorator
@module.decorator(arg, key=call_in_dec())
async def decorated(x: int) -> str:
    async with ctx() as c:
        await c.run()
    return "x"

class Outer:

    class Inner:
        def method(self): return 1

        @property
        def prop(self):
            return 2

    def after_inner(self):
        pass
# comment at column 0 inside class body region
    def still_in_class(self):
        pass

def semis(): a = 1; b = 2; return a + b
x = 1; Y = 2
if x: Z = 3

def empty_lines():

    # comment

    return 1


def nested_def():
    def one():
        def two():
            def three(): pass
            return three
        return two
    return one

def strings_with_escapes():
    return "a\"b" + 'c\'d' + "\\"

def after_strings(): pass
lambda_var = lambda a, b=2: a + b
def walrus():
    if (n := compute()) > 1: return n
def dict_and_slices(d):
    return {k: v for k, v in d.items()}, d[1:2], {1, 2}
def last():
    return 0