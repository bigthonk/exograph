extern alias Ext;
using System;
#nullable enable
namespace A.B;

#region Types
public class Two(int seed, Dep dep) : Base(seed), IFoo
{
#if DEBUG
    private Foo debugOnly = Make();
#else
    private Bar releaseOnly;
#endif
    dynamic dyn;
    nint native;
    unsafe Foo* ptr;
    global::System.Text.StringBuilder sb;
    Ext::Lib.Type ext;
    public required Foo Req { get; init; }
    public Foo WithInit { get; set; } = new Foo(1);
    public int Arrow => Compute(1);
    public List<Foo> Items { get; } = new();
    public Two() : this(0, null) => Init();
    partial void OnChanged();
    public ref readonly Foo RefRet(scoped in Foo f) => ref f;
    Task IAsyncDisposable<Foo>.DisposeAsync() => default;
    [Obsolete] [Conditional("X"), Generic<Foo>(typeof(Bar))] void Attributed([FromBody] Foo body, [In, Out] Bar[] arr) { }
    void M(object o, int x, int y, int z)
    {
        var a1 = (Foo) + x;
        var a2 = (Foo) * x;
        var a3 = (Foo) & x;
        var a4 = (Foo) ~x;
        var a5 = (Foo) !flag;
        var a6 = (Foo)(o);
        var a7 = (Foo)this;
        var a8 = (x) + y;
        var a9 = (Foo<Bar>) o;
        var b1 = (Foo?) o;
        var b2 = (A.B.C) o;
        var c1 = o is Foo;
        var c2 = o is Foo ? 1 : 2;
        var c3 = o is Foo? ;
        var c4 = o is Ns.Foo;
        var c5 = o is List<Foo>;
        var c6 = o is not Foo;
        var c7 = o is Foo or Bar;
        var c8 = o is Foo f1 or Bar;
        var c9 = o is (Foo f2, Bar f3);
        var d1 = o is Foo { } f4;
        var d2 = o is { Prop: Foo f5 };
        var d3 = o is Foo(var p1, Baz p2);
        var e1 = o as Foo;
        var e2 = o as Foo[];
        var e3 = o as List<Foo>;
        var e4 = o as Foo?;
        var e5 = o as Ns.Foo;
        if (int.TryParse(s, out int n1) && Try(out var n2) && Try(out Foo n3) && Try(ref x, in y)) { }
        (Foo t1, Bar t2) = Pair();
        var (t3, t4) = Pair();
        (Foo, Bar) t5 = Pair();
        Foo? n4 = cond ? a : b;
        const Foo K = null;
        fixed (Foo* fp = &arr[0]) { }
        Span<Foo> sp = stackalloc Foo[3];
        Foo<Bar>.Create();
        List<Foo>.Empty.Count();
        var mg = Select<Foo>;
        Call(Method<Foo>, x < y, z > (1));
        var lam = (Foo q, Bar r) => q;
        var lam2 = async (x1, y1) => await Go(x1);
        var lam3 = static Foo (Bar b) => null;
        Func<Foo> fq = () => new Foo();
        var obj = new Foo(1) { X = 2 };
        var obj2 = new Foo?[3];
        var obj3 = new A.B.C[2];
        var obj4 = new List<Foo>[2];
        var w = obj with { X = Make() };
        var i1 = xs?[0]?.Go();
        var i2 = a?.b?.C();
        var i3 = a.b?.C(1).D();
        var i4 = this?.E();
        var s1 = $@"{Fa(1)} ""x"" {{no}} {Fb(2),5:N2}";
        var s2 = $"""raw {Fc(3)} text""";
        var s3 = """raw "Fd(4)" """;
        var s4 = $"nested {Fe($"{Ff(5)}")}";
        char ch = '\''; char c2 = '"';
        goto done;
        done: ;
    }
}
#endregion
public enum Flags : ulong { A = 1, B = A | 2 }
file class Hidden { }
