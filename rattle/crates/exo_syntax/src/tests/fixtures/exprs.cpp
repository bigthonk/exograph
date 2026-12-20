// x7/p000.cpp
void f() { g(a<b<c>, d>::e); }

// x7/p002.cpp
void f() { g(a<b<c>>::e); }

// x7/p011.cpp
void f() { h.g(a<b<c>, d<e>>::e); }

// x7/p012.cpp
void f() { return a<b<c>, d<e>>::e; }

// x7/p013.cpp
void f() { if (a<b<c>, d<e>>::e) {} }

// x7/p014.cpp
T<U<V>, W<X>> f();

// x7/p015.cpp
T<U<V>, W<X>> A::f() {}

// x7/p016.cpp
T<U<V>, W<X>> f() {}

// x7/p027.cpp
Q<T<n::U<m::V>, W>> A::f() {}

// x7/p028.cpp
Q<n::U<m::V>> A::f() {}

// x7/p029.cpp
Q<U<V>> A::f() {}

// x7/p030.cpp
T<n::U<V>, W> A::f() {}

// x8/p000.cpp
A::A(std::map<K, V> m) {}

// x8/p001.cpp
A::A(B<n::C> d) {}

// x8/p002.cpp
A::A(B<const C> d) {}

// x8/p003.cpp
A::A(B<C*> d) {}

// x8/p004.cpp
A::A(B<C<D>, E> d) {}

// x8/p005.cpp
A::A(B<C<D<F>>> d) {}

// x8/p006.cpp
A::A(B<C> d, G<H> i) : j(k) {}

// x8/p007.cpp
A::A(B<C>& d) {}

// x8/p008.cpp
A::A(B<C> d) noexcept {}

// x8/p009.cpp
template <class T> A<T>::A(B<C> d) {}

// x8/p010.cpp
A::B::B(D<C> d) {}

// x8/p011.cpp
A::A(B<C, D, E> d) {}

// x8/p014.cpp
A::A(B<3> d, G<H> i) {}

// x8/p015.cpp
A::A(B d, G<H> i) {}

// x8/p016.cpp
A::A(int d, G<H> i) {}

// x8/p017.cpp
A::A(B<C>) {}

// x8/p018.cpp
A::A(B<C> d) = default;

// x8/p019.cpp
A::~A() {}

// x8/p020.cpp
void A::f(B<C> d) {}

// x8/p021.cpp
A::operator B<C>() {}

// x8/p022.cpp
A& A::operator=(B<C> d) {}

// x9/p000.cpp
M (*P)(Q* msg);

// x9/p001.cpp
M (*P)(Q* msg) = s;

// x9/p002.cpp
M* (*P)(Q* msg);

// x9/p003.cpp
void (*P)(Q* msg) = s;

// x9/p004.cpp
static void (*P)(Q* msg) = s;

// x9/p005.cpp
static M (*P)(Q* msg) = s;

// x9/p006.cpp
const char* (*P)(Q* msg) = s;

// x9/p007.cpp
int (*P)(Q* msg) = s;

// x9/p008.cpp
void f() { M (*P)(Q* msg) = s; M* (*R)(Q* msg) = s; static void (*T)(Q* msg) = s; }

// x9/p009.cpp
struct S { void (*P)(Q* msg); M (*R)(Q* msg); };

// x9/p010.cpp
void (*P[3])(Q* msg);

// x9/p011.cpp
int (*P)[3];

// x9/p012.cpp
M (*P)[3];

// x9/p013.cpp
int (*P) = 0;

// x9/p014.cpp
typedef void (*P)(Q* msg);

// x9/p015.cpp
X& X::operator=(X&&) = default;

// x9/p016.cpp
X& X::operator=(X&&) noexcept = default;

// x9/p017.cpp
bool X::operator==(const X&) const = default;

// xa/p000.cpp
P<D> reg = { [](D* input) { for (O& op : *ops) { auto b = op.key(); } if (Q* p = g()) { } for (int i = 0; i < 3; i++) {} int z; } };

// xa/p001.cpp
auto x = [](D* input) { for (O& op : *ops) { auto b = op.key(); } if (Q* p = g()) { } for (int i = 0; i < 3; i++) {} int z; try { int w; } catch (E& e) { int v; } };

// xc/p000.cpp
void f() { a::B t(c::d::e); a::B u(c::e, 1); a::B v(c); B w(c::e); }

// xc/p001.cpp
void f() { E({ D d(1.0, 2); }, ""); E({ g(1); }); E({1, 2}); E({}); E({ x; }); E({ D d; }, { D e; }); }

// xc/p002.cpp
int S<float>::p = 5;

// xc/p003.cpp
int a::S<float>::p = 5;

// xc/p004.cpp
int S<float>::T<int>::p = 5;

// xc/p005.cpp
int S<float>::p;

// xc/p006.cpp
S<float>::T S<float>::p = 5;

// xc/p007.cpp
namespace n { int S<float>::p = 5; std::string S<float>::c(float v) { } }

// xc/p008.cpp
void f() { x = noexcept(a.b(c)); E(noexcept(g())); }

// xc/p009.cpp
void g() noexcept(noexcept(h())) {}

// xc/p010.cpp
struct S { operator ::t::B() const { return 42; } operator B*() { } explicit operator bool() const; };

// xc/p011.cpp
enum class C : std::uint8_t;

// xc/p012.cpp
enum class C;

// xc/p013.cpp
enum C : int;

// xc/p014.cpp
void f() { x = (std::numeric_limits<T>::max)(); x = (a::max)(); x = (a::max)(1); x = (max)(1); x = (a.b)(1); x = (a::b)(c)(d); }

// xc/p016.cpp
struct S { template<typename... M> friend A<M...> operator && (A<M...>&& lhs) { } };

// xd/p002.cpp
template<typename L> std::enable_if_t<D::g<L>::value, D::M<L>> f(L const& lhs) { }

// xd/p003.cpp
template<typename L> e<g<L>::value, M<L>> f(L const& lhs) { }

// xd/p004.cpp
template<typename L> e<g<L>::value, M> f(L const& lhs) { }

// xd/p005.cpp
template<typename L> e<M<L>, g<L>::value> f(L const& lhs) { }

// xd/p006.cpp
e<g<L>::value, M<L>> f(L const& lhs) { }

// xd/p007.cpp
e<g<L>::value, M<L>> x;

// xd/p009.cpp
struct C { template <typename... Args, typename std::enable_if<sizeof...(Args) != 1, int>::type = 0> C(Args&&... args) {} };

// xd/p010.cpp
template<typename L> auto g(L const& e) -> typename decltype(e())::type { using U = typename decltype(e())::type; }
