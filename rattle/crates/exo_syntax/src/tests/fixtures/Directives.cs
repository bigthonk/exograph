// A comment after the byte order mark starts no run.
// This line does.
#if FEATURE_A
namespace First.Space;
#elif FEATURE_B
namespace Second.Space;
#else
namespace Third.Space;
#endif

using global::System;
using global::System.Text;
using Alias = global::Some.Thing;

/// Documented, with `#if` around its attribute.
#if NET8_0
[Serializable]
#endif
public class Guarded : Base
{
    /// The directive takes this comment.
    #region Members
    public int AfterRegion() => 1;
    #endregion

    #if DEBUG
    // Inside the branch: a doc.
    private Foo debugOnly = Make();
    #else
    private Bar releaseOnly;
    #endif

    public enum Kind { A, B };

    public unsafe void Pointers(delegate* unmanaged[Cdecl]<IntPtr, Status, void> callback, delegate*<Foo, Bar> other)
    {
        fixed (byte* source = &MemoryMarshal.GetReference(span)) { }
        var both = a & Is.LessThan(10);
        var bytes = "lorem"u8.ToArray();
        var verbatim = @"""quoted""" + Tail(1) + @"""";
        var raw = $$"""{ "id": {{Id(2)}}, "name": "{{Name.Of(3)}}" }""";
        var plain = $"{First(4),5:N2} and {Second(5)}";
        var pairs = new (string, SortOrder)[] { ("a", SortOrder.Up) };
        var sized = new (string, SortOrder)[count * 2];
        var sizes = new bool[rows * columns];
        var slice = text[..text.LastIndexOf('.')];
        var chained = builder?
            .Where(x => x.Ok())
            .Select(x => x.Name);
    }

    void Readings(object o, IEnumerable<Foo> xs)
    {
        Use(first * second, third);
        Use(a < b, c > d);
        Use(name: left * right);
        var item = table[row * column];
        var tuple = (left * right, 3);
        var product = (left * right);
        var a1 = (int)connection.QuerySingle<AnEnum>("select", new { v = 1 });
        var a2 = (Wide)CreateMapCore<TSource, TDestination>(memberList, projection: true);
        var a3 = (IServiceProvider)new ServiceCollection().AddThing<TContext>(b => b.Use(1), lifetime);
        var a4 = (TCollection)(ICollection<TElement>)new HashSet<TElement>(Comparer.Instance);
        var a5 = (PropertyInfo)GetMemberInfo<Func<Task>>(() => Task.CompletedTask);
        var b1 = connection.QuerySingle<(string? x, string? y)>("select", o);
        var b2 = connection.QueryAsync<One, Two, (One, Two)>("select", (x, y) => (x, y));
        var b3 = connection.QuerySingleOrDefault<(int id, string name)?>("select");
        var b4 = Enumerable.Empty<(BaseItem, MediaSourceType)>();
        SetTypeMap(new Dictionary<Type, TypeMapEntry>(snapshot) { [type] = value });
        var c1 = new Options<Context>(new Dictionary<Type, IExtension> { { typeof(Fake), new Fake() } });
        var c2 = Map<Destination>(new Source<int> { Inner = new() { Id = 42 } }).InnerId.ShouldBe(42);
        Same(provider, Assert.IsType<Composite>(context.ValueProvider)[0]);
        var d1 = o is Foo(var p1, Baz p2);
        var d2 = o is { Name: nameof(Apply), Count: 2 };
        var d3 = o is Method { Member.Name: nameof(object.Equals) } call;
        var d4 = name is nameof(Enumerable.Cast) or nameof(Enumerable.OfType);
        var d5 = (l, r) is (Kind.A, Kind.B) or (Kind.B, Kind.A);
        var d6 = o is { Cases: [{ Values: [ConstantExpression only], Body: BlockExpression body }] };
        var d7 = o as TimeSpan? ?? TimeSpan.Zero;
        var e1 = o switch
        {
            nameof(EntityOne) => (IQueryable<TEntity>)ones.AsQueryable(),
            nameof(Extensions.Deviation) => "STDEV",
            Qux(var p, Quux r) => A5(),
            int n when n > M() => A6(),
            _ => Casing.Format(GetMoniker(map, value), format),
        };
        switch (o)
        {
            case State.Start:
            {
                JsonToken token = flag ? JsonToken.StartObject : JsonToken.StartArray;
                break;
            }
            case Qux(var p, Quux r):
                break;
        }
        foreach (TableMapping<TColumn> mapping in table.Mappings) { }
        foreach (Pair<TKey, TValue> pair in table.Pairs) { }
        var q1 = from p in rss["channel"] where p.Value is JValue select (string)p["title"];
        var f1 = Lookup([Flag("x")] (s) => Type.GetType(s));
        var g1 = __makeref(o);
        try { Risky(); }
        catch
        {
            throw;
        }
        void Local(string fileName) { Inner(fileName); }
        static extern int Declared(IntPtr handle);
    }
}

public class Constrained<T> where T : default { }

namespace Braces
{
    public void Loose() { }
}
