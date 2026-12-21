// xe/p000.cpp
void f() { g(std::tuple<U<C>&, int>(p)); }

// xe/p001.cpp
void f() { g(std::tuple<C&, int>(p)); }

// xe/p002.cpp
void f() { g(1, tuple<C&, int>(p)); }

// xe/p003.cpp
void f() { x = tuple<C&, int>(p); }

// xe/p004.cpp
void f() { g(tuple<C*, int>(p)); }

// xe/p005.cpp
void f() { g(tuple<C*>(p)); }

// xf/p000.cpp
void f() { x = a<b> || c; x = a<b> && c; x = a<b> == c; x = a<b> != c; x = a<b> ? c : d; x = a<b> << c; x = a<b> | c; }

// xf/p002.cpp
void f() { x = n::a<b> || c; x = !a<b> && c; g(a<b> || c); x = a<b, c> == d; x = a<b<c>> == d; if (a<b> && c) {} return a<b> || c; }

// xf/p003.cpp
static_assert(n::v<t_> == 35 + 4);

// xf/p004.cpp
static_assert(v<T> == L);

// xf/p005.cpp
template <class T> concept C = std::u<T> && sizeof(T) == 8;

// xf/p006.cpp
template <class T> concept C = a<T> || b<T>;

// xf/p007.cpp
void f() { auto t = a.b<0>(val); auto u = b<0>(val); auto v = a.b<T>(val); auto w = a.b<0, T>(val); auto y = a->b<1>(val); }

// xf/p008.cpp
void f() { return operator()(o{}, s); }

// xf/p010.cpp
thread_local n::W* cur(nullptr);

// xf/p011.cpp
W* cur(nullptr);

// xf/p012.cpp
W cur(false);

// xf/p013.cpp
W cur(1);

// xf/p014.cpp
W cur(a, nullptr);

// xf/p015.cpp
W cur(nullptr, a);

// xf/p016.cpp
struct S : B { using std::variant<One, Two>::variant; using M<O>::M; using B::f; using n::B<T>::g; };

// xf/p017.cpp
void f() { g("%i", signed{y}, unsigned{m}, int{d}, long{e}, short{f}); }

// xf/p018.cpp
template <class Map, class... Keys> concept G = requires(Map&& map, const Keys&... keys) { map.f(keys...); };

// xf/p019.cpp
template <class F> concept CanRcuCall = requires(rcu_domain& domain, F cb) { domain.call(cb); };

// xf/p020.cpp
size_t (*nallocx)(size_t, int) = nullptr;

// xf/p021.cpp
int (*mallctl)(const char*, void*, size_t*, void*, size_t) = nullptr;

// xf/p022.cpp
bool (*g)(void* arg) = nullptr;

// xf/p023.cpp
bool (*g)(size_t) = nullptr;

// xf/p024.cpp
bool (*g)(int) = nullptr;

// xf/p025.cpp
bool (*g)(int, T) = nullptr;

// xf/p026.cpp
bool (*g)(T, int) = nullptr;

// xf/p027.cpp
bool (*g)(int a) = nullptr;

// xf/p028.cpp
void f() { ::memcpy(a, b); ::n::V::s()->t(u); x = ::g(1); ::close(fd); if (::h(2)) {} }

// xf/p029.cpp
template <typename T> requires std::same_as<T, C> void f(T& o) {}

// xf/p030.cpp
struct S { template <typename T> requires std::same_as<T, C> explicit S(T& o) : v(o.v) {} };

// xf/p031.cpp
template <typename... Ts> by_ref(Ts&&...) -> by_ref<ext::d<Ts>...>;

// xf/p033.cpp
void t(std::string_view i, bool p) try { auto v = g(i); } catch (std::exception&) { h(p); }

// xg/p000.cpp
W cur(nullptr);

// xg/p001.cpp
W* cur(false);

// xg/p002.cpp
W* cur(true);

// xg/p003.cpp
W& cur(nullptr);

// xg/p004.cpp
void f() { A* b(nullptr); A* c(false); A d(nullptr, e); }

// xg/p005.cpp
[[gnu::section(".preinit_array"), gnu::used]] void (*p)(void) = init;

// xg/p006.cpp
[[gnu::constructor]] void g() {}

// xg/p007.cpp
struct S { [[nodiscard]] T g() const; [[nodiscard]] bool h() const; [[deprecated("x")]] int z; };

// xg/p008.cpp
namespace n { class C { public: [[nodiscard]] T g() const; private: int x{}; float a{}; }; }

// xg/p009.cpp
struct G { float advance{}; int lsb{}; R tr; };

// xh/p000.cpp
void f() { foreach(device, devices) { g(device); } h(); }

// xh/p001.cpp
void f() { foreach(a) { g(); } }

// xh/p003.cpp
void f() { FOREACH (const N& item, node) { g(item); } }

// xh/p007.cpp
MACRO auto bench(size_t iters, auto ep) { g(); }

// xh/p011.cpp
BENCH_F(A, B)(n::State& state) { g(); }

// xh/p012.cpp
BENCH_F(A, B)(State state) { g(); }

// xh/p013.cpp
template <typename T, typename U> concept c = requires(T t, U u) { { t == u } -> std::convertible_to<bool>; } || requires(T t) { { t != u } -> std::same_as<V>; { f(t) }; typename T::type; requires C<T>; t.g(); };

// xh/p014.cpp
void f() { if (int64_t{jump} >= static_cast<int64_t>(e - p)) break; if (T{a} == b) {} for (T{a}; ;) {} }

// xh/p015.cpp
void f() { auto c = []<typename A, typename B>(const A* a, const B* b) -> std::optional<bool> { if constexpr (X<A>) { return 1; } return g(a); }; }

// xh/p016.cpp
void f() { using W = nontype_t<[] { return 0; }>; F<long(int)> conv = nontype<[](long x) { return x; }>; }

// xh/p017.cpp
struct S { using X [[maybe_unused]] = Y<Z>; };

// xh/p018.cpp
struct A : std::array<V, C> { V& operator[](E i) { return std::array<V, C>::operator[](index); } };

// xi/p000.cpp
void f() { if (x < std::numeric_limits<int>::min()) {} }

// xi/p001.cpp
void f() { if (x < std::numeric_limits<T>::max()) {} }

// xi/p002.cpp
void f() { y = e < std::nl<T>::m + 80; }

// xi/p003.cpp
void f() { y = e < nl<T>::m; }

// xi/p004.cpp
void f() { y = e < 2 * nl<T>::m; }

// xi/p005.cpp
void f() { y = e < nl<T>::m(); }

// xi/p006.cpp
void f() { y = e <= nl<T>::m; z = e > nl<T>::m; w = e == nl<T>::m; }

// xi/p007.cpp
void f() { y = a.e < nl<T>::m; }

// xi/p008.cpp
void f() { y = a->e < nl<T>::m; }

// xi/p009.cpp
void f() { y = e() < nl<T>::m; }

// xi/p010.cpp
void f() { y = e[0] < nl<T>::m; }

// xi/p011.cpp
void f() { y = (e) < nl<T>::m; }

// xi/p012.cpp
void f() { y = 3 < nl<T>::m; }

// xi/p013.cpp
void f() { y = e < nl<T>::m && z; }

// xi/p014.cpp
void f() { y = z && e < nl<T>::m; }

// xi/p015.cpp
void f() { y = e < nl<T, U>::m; }

// xi/p016.cpp
void f() { y = e < n::nl<T>::m::k; }

// xi/p017.cpp
void f() { y = e < g(nl<T>::m); }

// xi/p018.cpp
void f() { y = e < nl<T>(); }

// xi/p019.cpp
void f() { y = e < nl<T>{}; }

// xi/p020.cpp
void f() { y = e < static_cast<int>(z); }

// xi/p021.cpp
void f() { y = e < sizeof(nl<T>); }

// xi/p022.cpp
void f() { g(e < nl<T>::m); }

// xi/p023.cpp
void f() { return e < nl<T>::m; }

// xi/p025.cpp
void f() { for (int i = 0; i < nl<TP>::digits; ++i) {} }

// xi/p026.cpp
void f() { while (i < v.size() && j < nl<T>::m) {} }

// xi/p027.cpp
void f() { y = e < nl<T>::m ? 1 : 2; }

// xi/p028.cpp
void f() { y = e < -nl<T>::m; }

// xi/p029.cpp
void f() { y = e < a + b<T>::c + d<U>::e; }

// xi/p030.cpp
void f() { y = e + 1 < nl<T>::m; }

// xi/p031.cpp
void f() { y = ns::e < nl<T>::m; }

// xj/p000.cpp
void f() { x = a<b> + c; }

// xj/p001.cpp
void f() { x = a<b> - c; }

// xj/p002.cpp
void f() { x = a<b> * c; }

// xj/p003.cpp
void f() { x = a<b> / c; }

// xj/p004.cpp
void f() { x = a<b> % c; }

// xj/p005.cpp
void f() { x = a<b> & c; }

// xj/p006.cpp
void f() { x = a<b> ^ c; }

// xj/p007.cpp
void f() { x = a<b> < c; }

// xj/p008.cpp
void f() { x = a<b> > c; }

// xj/p009.cpp
void f() { x = a<b> >> c; }

// xj/p011.cpp
void f() { x = a<b> >= c; }

// xj/p012.cpp
void f() { x = a<b> c; }

// xj/p013.cpp
void f() { x = a<b> 1; }

// xj/p014.cpp
void f() { x = a<b> -1; }

// xj/p015.cpp
void f() { x = a<b>[0]; }

// xj/p016.cpp
void f() { x = a<b>->c; }

// xj/p017.cpp
void f() { x = a<b>++; }

// xj/p018.cpp
void f() { x = i < n + 1 > 0 + c; }

// xj/p019.cpp
void f() { x = a < b > +c; }

// xk/p000.cpp
void f() { V(error < S(40)*std::nl<S>::epsilon()); }

// xk/p001.cpp
void f() { V(e < nl<S>::m()); V(e < nl<S>::m); V(e < 1 + nl<S>::m); V(1 < nl<S>::m); V(e.f < nl<S>::m); }

// xk/p002.cpp
void f() { V(a, e < nl<S>::m); V(e < nl<S>::m, a); V((e < nl<S>::m)); V(e <= nl<S>::m); V(a && e < nl<S>::m); V(e < nl<S>::m && a); }

// xk/p003.cpp
void f() { V(e > nl<S>::m); V(e < nl<S>(1)); V(e < g(nl<S>::m)); V(e < nl<S, T>::m); V(e < n::nl<S>::m); V(e < a * b<S>::c + d<T>::e); }

// xk/p007.cpp
void f() { if (x) g(); else static_assert(d<T>, "u"); static_assert(d<T>, "u"); }

// xk/p008.cpp
void f() { y = m.c().lp<1>().mx(); z = v.tail<3>(); w = A.mid<3>(1); cout << A.mid<3>(1) << endl; g(A.mid<3>(1)); return A.mid<3>(1); }

// xl/p000.cpp
void f() { MINRES<SM<T>, Lower|Upper, DP<T> > m; }

// xl/p001.cpp
void f() { typedef Matrix<S, D, D, M::Is?R:C> DM; typedef Matrix<S, R==D?D:2*R> BM; X<a || b> y; X<!a> z; X<a && b> w; }

// xl/p002.cpp
typedef Matrix<S, R==D?D:2*R, a||b> BM;

// xl/p003.cpp
struct S { typedef Matrix<S, D, M::Is?R:C> DM; T begin() const requires (N == 1) { return g(); } explicit S(T b) requires (N == 1) : d{b} {} };

// xl/p004.cpp
template<class A, class B, class... Bs> struct vst<A&&, B&&, Bs &&...> : std::ic<bool, std::is_same<typename A::o, typename B::i>::value && vst<B, Bs...>::value> {};

// xl/p008.cpp
#endif

// xl/p010.cpp
void f() { if( uintptr_t(pred) & FLAG ) { } if (T(p) & F) {} if (int(p) == 1) {} }
