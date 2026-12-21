package a.b;

import static a.b.C.*;
import a.b.D;

/** Doc one. */
@Deprecated
public final class Probe<T extends Comparable<T> & java.io.Serializable> extends Outer<T>.Inner<String> implements Runnable {
    /** Doc fields. */
    @Inject private static final Map<String, List<Integer>> A = new HashMap<>(), B = null;
    int[] xs = new int[3], ys[] = {1, 2};
    Foo[] foos = new Foo[] { new Foo() };
    java.util.List<a.b.Thing> qualified = new java.util.ArrayList<a.b.Thing>();
    static { init(); }
    { setup(); }

    Probe() { this(1); }
    Probe(int n) { super(n); }
    <U extends Number> U generic(U u, final @Nullable String... rest) throws IOException, a.b.Err { return u; }
    abstract void none();
    void run() {
        var v = make();
        final Foo f = (Foo) v;
        int n = (int) -x + (y) - z + (Bar) -w + (Baz) +q;
        Object o = (List<String>) raw, p = (a.b.C) raw, q2 = (Foo[]) raw, r = (Foo & Bar) raw;
        Class<?> c = Foo.class, d = int.class, e = a.b.Foo.class, g = Foo[].class;
        Runnable r1 = Foo::bar, r2 = Foo::new, r3 = this::run, r4 = int[]::new;
        a.b.c.d.e();
        a.b.c.d();
        a.b.c();
        this.x.y();
        super.run();
        Outer.this.go();
        a.<String>cast(x);
        Util.<A, B>pair(x);
        this.<A>me();
        foo().bar()[0].baz();
        "s".length();
        (v).go();
        new Thread(() -> work()).start();
        new a.b.Thing<Foo>(1);
        outer.new Inner(2);
        new Runnable() {
            int state;
            @Override public void run() { inner(); }
        }.run();
        class Local { void m() {} }
        record Pair(int a, Foo b) {}
        enum E { X }
        interface I {}
        for (Foo x : foos) use(x);
        for (int i = 0, j = 1; i < n; i++) {}
        for (Iterator<Foo> it = list.iterator(); it.hasNext();) {}
        try (Res res = open(); Other o2 = res.other()) { } catch (IOException | a.b.Err ex) { } finally { }
        if (o instanceof Foo ff && ff.ok()) {}
        if (o instanceof final Foo fg) {}
        boolean b2 = o instanceof Foo[];
        BiFunction<A, B, C> fn = (A a, B b) -> a.go(b);
        Function<A, B> f2 = (var a) -> { Zed z = null; return z; };
        Function<A, B> f3 = a -> b;
        switch (o) { case 1: Foo s1 = null; break; default: Bar s2; }
        int k = switch (x) { case A -> 1; case B -> { Foo y1 = null; yield 2; } default -> 3; };
        label: while (true) { break label; }
        x = a < b ? c : d;
        boolean lt = a < b && c > d;
        http.get("https://x.example.test/a");
        http.get("""
            text""");
        synchronized (this) { tick(); }
        assert ok(x) : msg();
        throw new IllegalStateException("x");
    }
    enum Kind implements Tag {
        @Deprecated A, B(1) { void m() { inside(); } }, C;
        final int v = 0;
        Kind() {}
    }
    interface Api<Q> extends Base<Q>, Other {
        int LIMIT = 1, MORE = 2;
        default void d() {}
        Q get(Q q);
        static void s() {}
    }
    @interface Ann { String value() default "x"; int[] xs() default {}; Class<?> type(); int K = 3; }
    record Rec<T>(T value, @Nullable List<T> more) implements Tag {
        Rec { check(value); }
        Rec(int n) { this(null, null); }
        static int count;
    }
    sealed interface S permits S1, S2 {}
    non-sealed class S1 implements S {}
    @RequestMapping(value = "/base/")
    class Routes {
        @GetMapping({"/a", "/b"}) void arr() {}
        @GetMapping void marker() {}
        @org.x.GetMapping("/scoped") void scoped() {}
        @DeleteMapping(path = "/d") @Other("/not") void del() {}
        @RequestMapping(value = "/m", method = RequestMethod.PUT) void put() {}
        @PatchMapping("has space") void bad() {}
    }
}
