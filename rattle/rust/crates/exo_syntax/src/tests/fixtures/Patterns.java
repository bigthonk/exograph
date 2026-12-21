class Y {
    int f(int x) {
        int k = switch (x) { case 1 -> { yield (x + 1); } case 2 -> { yield f(x); } default -> { yield(3); } };
        yield(4);
        this.yield(5);
        return k;
    }
    void yield(int n) {}
    void g(Object o) {
        switch (o) {
            case String s -> use(s);
            case Foo f when f.ok() -> use(f);
            case Bar(Baz b, var c) -> use(b);
            case null, default -> {}
        }
        String t = (String) o;
        var r = (Runnable & java.io.Serializable) () -> {};
        int[] a = (int[]) o;
        List<String>[] gs = (List<String>[]) o;
        x = (Foo) this;
        y = (a.b.Foo<Z>) new Object();
        z = (Foo) "s" + (Foo) 1 + (Foo) (o) + (Foo) !b;
        w = (short) +1 + (char) -1;
        Object lam = (Function<A, B>) q -> q;
    }
}
