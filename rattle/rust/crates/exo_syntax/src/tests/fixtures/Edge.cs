using System;
namespace N
{
    /// doc for C
    [Serializable]
    public class C<T> : IEnumerable<T> where T : Base, new()
    {
        // not a doc for field
        int f1;
        /// doc prop
        public int P { get { return f1; } set { f1 = Check(value); } }
        /// doc event
        public event EventHandler<Args> Changed;
        public event EventHandler Custom { add { Add(value); } remove { Rem(value); } }
        /// indexer
        public T this[int i] { get => items[i]; set => Store(i, value); }
        public static C<T> operator +(C<T> a, Other b) => Combine(a, b);
        public static implicit operator Foo(C<T> c) => new Foo(c);
        public static explicit operator C<T>(Bar b) { return Make(b); }
        ~C() { Cleanup(); }
        static C() { Init(); }
        /// m doc
        #region R
        void AfterRegion() { }
        #endregion
        /// m2 doc
        [Attr]
        void WithAttr() { }
        public abstract Foo Abs(Bar b);
        public extern static int Ext(IntPtr p);
        IEnumerator<T> IEnumerable<T>.GetEnumerator() { yield return default(T); }
        public (int a, Foo b) Tup((Bar x, Baz y) arg) => (1, null);
        public Task<List<Foo>> Gen<K, V>(Dictionary<K, V> d) where K : notnull where V : class, IFoo { return null; }
        public int? Nul(int? x, Foo? y, Foo[]? z, List<Foo?> w) => x;
        public unsafe void Ptr(int* p, Foo** q, void* r) { Foo* local = null; int* ip = stackalloc int[4]; }
        void Stmts(object o, IEnumerable<Foo> xs)
        {
            foreach (Foo x in xs) Use(x);
            foreach (var (k, v) in Pairs()) Use(k);
            foreach (ref readonly Foo r in Span()) { }
            for (Foo i = First(); i != null; i = i.Next()) { }
            for (int i = 0, j = 1; i < j; i++) { }
            using (Res r = Open()) { }
            using (var r2 = Open()) { }
            using Res r3 = Open();
            using var r4 = Open();
            await using var r5 = Open();
            lock (o) { Locked(); }
            try { T1(); } catch (IOException e) when (e.Code == Calc()) { H1(); } catch (Exception) { H2(); } catch { H3(); } finally { F1(); }
            switch (o)
            {
                case Foo f: U1(f); break;
                case Bar b when b.X > G(): break;
                case Ns.Baz: break;
                case int n: break;
                case Color.Red: break;
                case null: break;
                case Qux { A: 1 } q: break;
                case List<Foo> lf: break;
                case Foo[] arr: break;
                default: D1(); break;
            }
            var s = o switch
            {
                Foo f => A1(f),
                Bar { X: > 3 } => A2(),
                Ns.Baz b => A3(b),
                (Foo a, Bar c) => A4(),
                Qux(var p, Quux r) => A5(),
                int n when n > M() => A6(),
                string => A7(),
                List<Foo> => A8(),
                null => A9(),
                _ => A10(),
            };
            Foo local1 = null, local2 = Mk();
            Foo[] arr2 = { Mk(), Mk2() };
            List<Foo> list = new() { Mk3() };
            Dictionary<string, Foo> dict = new Dictionary<string, Foo> { ["a"] = Mk4(), ["b"] = new Foo() };
            Ns.Foo qual = null;
            Ns.Gen<Foo>.Inner nested = null;
            Foo? maybe = null;
            int x = a < b ? c : d;
            bool lt = a < b && c > d;
            var gen = F<Foo>(1);
            var gen2 = a.F<Foo, Bar>(1);
            var gen3 = A.B.F<Foo>(1);
            var cmp = F(a < b, c > d);
            var cmp2 = a < b > (c);
            Action act = () => { Inner(); };
            Func<Foo, Bar> fn = f => Conv(f);
            Func<Foo, Bar> fn2 = (Foo f) => Conv(f);
            Func<Foo, Bar> fn3 = delegate (Foo f) { return Conv(f); };
            var t = typeof(Foo); var t2 = typeof(List<>); var t3 = typeof(Ns.Foo); var sz = sizeof(Foo); var df = default(Foo); var nm = nameof(Foo.Bar);
            var q1 = from Foo it in xs where it.Ok() select it.Name();
            var chk = checked((Foo)o);
            var c1 = (Foo)o; var c2 = (Foo[])o; var c3 = (Ns.Foo)o; var c4 = (List<Foo>)o; var c5 = (int)o; var c6 = (Foo?)o;
            var p1 = (a) - b; var p2 = (a)(b); var p3 = (a).b; var p4 = (A.B)c; var p5 = (a)[0]; var p6 = (a) is Foo;
            var n1 = new Foo(); var n2 = new Foo { A = 1 }; var n3 = new Foo[2]; var n4 = new Foo[] { }; var n5 = new Ns.Foo(); var n6 = new List<Foo>(); var n7 = new Ns.Gen<Foo>.Inner(); var n8 = new int[3]; var n9 = new Foo<Bar>.Baz();
            int LocalFn(Foo f) => 1;
            static async Task<Foo> LocalAsync(Bar b) { await Wait(); return null; }
            T Generic<T2>(T2 t2) where T2 : Foo => default;
            o?.ToString();
            o!.ToString();
            a.b.c.d.e.f();
            a.b.c.d();
            a.b.c.d.e();
            this.Go(); base.Go(); this.a.Go(); base.a.b.Go();
            A.B<Foo>.C();
            Foo.Bar().Baz().Qux();
            arr[0].Call(); arr[0](); Get()(); (x)(); new Foo().Run();
            int.Parse("1"); string.Format("x"); global::System.Console.WriteLine();
            http.GetAsync("/api/users"); client.PostAsync($"/api/items/{id}/x", body); _http.GetStringAsync("https://example.com/v1/things");
            return;
        }
    }
    public interface IThing<in A, out B> : IBase { B Get(A a); int Prop { get; } event EventHandler E; void Def() { Impl(); } }
    public struct S : IEquatable<S> { public int X; public S(int x) { X = x; } }
    public record R(Foo A, Bar B) : RBase(A) { public Foo C { get; init; } = Mk(); }
    public record struct RS2(int X);
    public readonly record struct RS3(Foo X) { }
    public record class RC(Foo X);
    public delegate TResult Del<in T, out TResult>(T arg) where T : Foo;
    public enum E : byte { /** a doc */ A, [Desc("x")] B = 2, C = A | B, }
    public static class Ext { public static Foo M(this Bar b, params Baz[] rest) => null; public static int Count<T>(this IEnumerable<T> xs) => 0; }
    namespace Inner.Deep { class X { } }
}
