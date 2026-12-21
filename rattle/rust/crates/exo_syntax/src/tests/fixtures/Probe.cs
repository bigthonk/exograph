global using System.Text;
using static System.Math;
using Alias = System.Collections.Generic.List<int>;
using G = A.B<C>;

[assembly: InternalsVisibleTo("Tests")]

namespace Outer.Inner
{
    /// <summary>Doc.</summary>
    [Serializable, Obsolete("x")]
    public abstract partial class Probe<T, U> : Base<T>, IOne, Ns.ITwo<U> where T : class, IComparable<T>, new() where U : struct
    {
        // Fields
        private static readonly Dictionary<string, List<int>> A = new Dictionary<string, List<int>>(), B = null;
        public const int Limit = 5, More = 6;
        int[] xs = new int[3];
        Foo[,] grid = new Foo[2, 2];
        Ns.Thing<Foo>? maybe;
        (int a, Foo b) tuple;
        public event EventHandler<Args> Changed, Other;
        public event Action Custom { add { Hook(value); } remove { } }
        public int Count { get; private set; } = Compute();
        public Foo Lazy => Make<Foo>();
        public abstract Bar Abs { get; }
        Ns.Baz IFace.Explicit { get => null; }
        public int this[int i] { get { return xs[i]; } set { xs[i] = value; } }
        public static Probe<T, U> operator +(Probe<T, U> a, Probe<T, U> b) => a;
        public static implicit operator int(Probe<T, U> p) => 0;
        ~Probe() { Cleanup(); }
        static Probe() { Init(); }
        public Probe(int n) : base(n) { }
        public Probe() : this(1) { }
        public abstract void None();
        void IFace.Method() { }
        public async Task<List<Foo>> Run<V>(V v, ref int r, out Foo o, params Bar[] rest) where V : IDisposable
        {
            var v1 = Make();
            Foo f = (Foo)v1;
            int n = (int)x + (y) - z;
            object o1 = (List<string>)raw, o2 = (Ns.C)raw, o3 = (Foo[])raw;
            Type t = typeof(Foo), t2 = typeof(Ns.Gen<>);
            var d = default(Bar);
            string s = nameof(Baz);
            int sz = sizeof(Qux);
            a.b.c.d.E();
            a.b.c.D();
            this.x.Y();
            base.Run();
            a?.B();
            a?.b.C();
            a!.D();
            Util.Pair<A1, B1>(x);
            Generic<A2>(y);
            Foo().Bar()[0].Baz();
            "s".Trim();
            string.Join(",", xs);
            int.Parse("1");
            (v1).Go();
            new Thread(() => Work()).Start();
            new Ns.Thing<Foo>(1);
            new List<int> { 1, 2 };
            new Foo { X = 1, Y = Make() };
            Zed z0 = new() { Z = 2 };
            var na = new[] { 1, 2 };
            var an = new { A = 1, B = Make() };
            var arr = new Foo[] { new Foo() };
            Foo? nf = null;
            Foo[] fa;
            Ns.Deep.Type qualified;
            List<Foo> lf = new();
            foreach (Foo x1 in items) Use(x1);
            foreach (var (k, vv) in dict) { }
            for (int i = 0, j = 1; i < n; i++) { }
            using (Res res = Open()) { }
            using var res2 = Open();
            try { } catch (IOException ex) when (ex.Code == 1) { } catch (Other) { } catch { } finally { }
            if (o1 is Foo ff && ff.Ok()) { }
            if (o1 is not null and Bar) { }
            if (o1 is Foo { X: 1 } fp) { }
            bool b2 = o1 is Foo[];
            var c1 = o1 as Bar;
            Func<A3, B3> fn = (A3 a3) => a3.Go();
            Func<int, int> f2 = x => x + 1;
            Action act = delegate (Foo q) { Hit(q); };
            switch (o1) { case Foo s1: break; case Bar s2 when s2.Ok(): break; case 1: break; default: break; }
            var r1 = o1 switch { Foo f3 => 1, Bar => 2, _ => 3 };
            label: goto label;
            x = a < b ? c : d;
            bool lt = a < b && c > d;
            http.Get("https://x.example.test/a");
            client.GetAsync($"/v1/items/{id}");
            Log($"{Fmt(x)} and {y:N2}");
            Log(@"verbatim ""q"" Call(x)");
            lock (this) { Tick(); }
            checked { Add(); }
            await Task.Delay(1);
            yield return Make();
            int Local(int p) => p * 2;
            static Foo Local2(Bar p) { return null; }
            var q1 = from it in items where it.Ok() select it.Name;
            throw new InvalidOperationException("x");
        }
    }
    public interface IApi<in Q> : IBase<Q> { int Prop { get; } Q Get(Q q); event Action E; }
    public struct P : IEquatable<P> { public int X, Y; }
    public readonly record struct RS(int A, Foo B);
    public record R(int A, Foo B) : RBase(A) { public int Extra { get; init; } }
    public enum E : byte { A, [Obsolete] B = 2, C = B << 1 }
    public delegate TResult Fn<in TArg, out TResult>(TArg arg) where TArg : class;
    internal static class Ext { public static int Twice(this Foo f) => f.N * 2; }
}
namespace Second { class Z { } }
