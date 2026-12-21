// x1/p000.cpp
void f() { static_cast<Foo>(x); }

// x1/p001.cpp
void f() { a<b>(c); }

// x1/p002.cpp
void f() { a < b > (c); }

// x1/p003.cpp
void f() { x = a < b > c; }

// x1/p004.cpp
void f() { a<b> c; }

// x1/p005.cpp
void f() { a * b; }

// x1/p006.cpp
void f() { a & b; }

// x1/p007.cpp
void f() { a && b; }

// x1/p008.cpp
void f() { a(b); }

// x1/p009.cpp
void f() { a::b(c); }

// x1/p010.cpp
void f() { a::b c; }

// x1/p011.cpp
void f() { a::b<c>::d(e); }

// x1/p012.cpp
void f() { Foo{1}; }

// x1/p013.cpp
void f() { x = Foo{1}; }

// x1/p014.cpp
void f() { x = ns::Foo{1}; }

// x1/p015.cpp
void f() { x = Foo<Bar>{1}; }

// x1/p016.cpp
void f() { x = Foo(1); }

// x1/p017.cpp
void f() { x = int(1); }

// x1/p018.cpp
void f() { x = new Foo; y = new Foo<Bar>(1); z = new (p) ns::Q[3]; }

// x1/p019.cpp
void f() { auto g = [&](int a, const Foo& b) -> Ret { return h(a); }; }

// x1/p020.cpp
auto g = [](Foo x) { int local = k(x); };

// x1/p021.cpp
void f() { try { g(); } catch (const E& e) { h(); } catch (...) {} }

// x1/p022.cpp
void f() { for (auto& x : xs) g(x); for (Foo y : ys) {} }

// x1/p023.cpp
void f() { if (Foo* p = get()) {} }

// x1/p025.cpp
void f() { a.b(); a->b(); a.b.c(); (*a).b(); this->c(); a::b.c(); a.b<T>(); a.template b<T>(); }

// x1/p026.cpp
void f() { x = y<z>::value; x = y<z>; x = &y<z>; }

// x1/p028.cpp
void f() { std::vector<std::pair<int, Foo>> v; }

// x1/p029.cpp
void f() { throw Err("x"); delete p; }

// x1/p030.cpp
void f() { Foo x(1); Foo y{2}; Foo z = 3; Foo w; }

// x1/p031.cpp
void f() { a b(c); a b(c d); a b(int); }

// x1/p032.cpp
int Client::created = 0;

// x1/p033.cpp
int Client::f();

// x1/p034.cpp
auto [a, b] = g();

// x2/p000.cpp
void f() { x = sizeof(Foo); }

// x2/p001.cpp
void f() { y = alignof(Bar); }

// x2/p002.cpp
void f() { z = typeid(Baz); }

// x2/p004.cpp
void f() { x = sizeof(Foo*); x = sizeof(ns::Foo); x = sizeof(Foo<int>); x = sizeof(const Foo); x = sizeof Foo; }

// x2/p006.cpp
void f() { g(a < b, c > (d)); }

// x2/p007.cpp
void f() { x = a < b || c > d; }

// x2/p008.cpp
void f() { x = a<b>::c + 1; if (a < b && c > d) {} }

// x2/p009.cpp
void f() { x = (Foo)y; x = (ns::Foo)y; x = (Foo<int>)y; x = (Foo*)y; x = (Foo)(y); x = (Foo&)y; }

// x2/p010.cpp
NAME(x) { g(); }

// x2/p011.cpp
NAME(x);

// x2/p013.cpp
int after();

// x2/p014.cpp
Foo::Foo(int a) : b_(a), c{1}, Base<T>(a), ns::Q(2) { g(); }

// x2/p015.cpp
Foo::~Foo() {}

// x2/p016.cpp
Foo::operator bool() const { return true; }

// x2/p017.cpp
bool Foo::operator==(const Foo& o) const { return true; }

// x2/p018.cpp
void* operator new(size_t n);

// x2/p019.cpp
Foo operator"" _x(const char* s);

// x2/p020.cpp
struct S { operator bool() const; S& operator=(const S&); void operator()(int); bool operator<(const S&) const; int operator[](int); explicit operator int() { return 1; } };

// x2/p021.cpp
struct S { friend class X; friend void g(); friend bool operator==(const S&, const S&) { return true; } };

// x2/p022.cpp
namespace a = b::c;

// x2/p023.cpp
namespace { int hidden; void g() {} }

// x2/p024.cpp
inline namespace v1 { int x; }

// x2/p025.cpp
using namespace std;

// x2/p026.cpp
using std::string;

// x2/p027.cpp
using Str = std::basic_string<Ch>;

// x2/p028.cpp
template <typename T, class U = Def<T>, int N = 3, Foo q = k> using P = std::pair<T, U>;

// x2/p029.cpp
template <typename T> struct X<T*> : Base<T> { T* p; };

// x2/p030.cpp
template <> struct X<int> { };

// x2/p031.cpp
template <class T> struct Y { } y;

// x2/p032.cpp
template <template <typename> class TT, typename... Ts> void f(Ts&&... ts) { g(std::forward<Ts>(ts)...); }

// x2/p033.cpp
class Foo;

// x2/p034.cpp
struct Bar;

// x2/p035.cpp
enum class E : uint8_t { A = 1, B };

// x2/p036.cpp
enum E2 : unsigned;

// x2/p037.cpp
class C final : public B, protected virtual ns::D<int> { public: C(); private: int x = 3; int y{4}; static const int z = 5; int bits : 3; };

// x2/p038.cpp
struct S { S() = default; S(const S&) = delete; virtual void f() = 0; void g() const noexcept override; auto h() -> int; void i() &&; ~S() noexcept; };

// x2/p039.cpp
struct S { int a, *b, c[3]; void f(), g(); static int s; typedef int T; using U = int; enum { K }; struct N { int m; }; };

// x3/p000.cpp
void f() { A b(false); }

// x3/p001.cpp
void f() { A b(c, false); }

// x3/p002.cpp
void f() { A b(false, c); }

// x3/p003.cpp
void f() { A b(c, d, true); }

// x3/p004.cpp
void f() { A b(c); }

// x3/p005.cpp
void f() { A b(c, d); }

// x3/p006.cpp
void f() { A b(nullptr); }

// x3/p007.cpp
void f() { A b(c, nullptr); }

// x3/p008.cpp
void f() { A b(c, sizeof(c)); }

// x3/p009.cpp
void f() { A b(sizeof(c)); }

// x3/p010.cpp
void f() { A b(std::move(y)); }

// x3/p011.cpp
void f() { A b(g(y)); }

// x3/p012.cpp
void f() { A b(g(y), h(z)); }

// x3/p013.cpp
void f() { A b(c[0]); }

// x3/p014.cpp
void f() { A b(c * d); }

// x3/p015.cpp
void f() { A b(c & d); }

// x3/p016.cpp
void f() { A b(new T); }

// x3/p017.cpp
void f() { A b(c, 1); }

// x3/p018.cpp
void f() { A b(c.d); }

// x3/p019.cpp
void f() { A b(this); }

// x3/p020.cpp
void f() { A b(c, this); }

// x3/p021.cpp
void f() { A b(c = 1); }

// x3/p022.cpp
void f() { A<B> b(c); }

// x3/p023.cpp
void f() { std::atomic<bool> b(false); }

// x3/p024.cpp
void f() { std::atomic<bool> b(c, false); }

// x3/p025.cpp
void f() { a::B b(c); }

// x3/p026.cpp
void f() { A b{c}; }

// x3/p027.cpp
void f() { A b = c(d); }

// x3/p028.cpp
void f() { A* b(c); }

// x3/p029.cpp
void f() { A b(c), d(e); }

// x3/p030.cpp
void f() { g({1, 2}); g(h{1}); x = {1, f(2)}; }

// x3/p031.cpp
void f() { return ::open(path); }

// x3/p032.cpp
void f() { x = ::ns::g(1); ::T y; }

// x4/p000.cpp
A::A(B<C> d, B<C> e) : f(d) {}

// x4/p001.cpp
A::A(B<C> d, B<C> e) {}

// x4/p002.cpp
A::A(B<C>&& d) {}

// x4/p003.cpp
A::A(std::B<C> d) {}

// x4/p004.cpp
A::A(B<C> d);

// x4/p005.cpp
struct A { A(B<C> d, B<C> e) {} };

// x4/p006.cpp
struct A { A(B<C> d); };

// x4/p007.cpp
void A::g(B<C> d, B<C> e) {}

// x4/p008.cpp
A::~A() { p->~Q(); this->~A(); x.~R(); }

// x4/p009.cpp
void f() { x = (std::size_t)(y * 1.05); x = (std::min)(a, b); x = (T)(a); x = (a::T)(b); }

// x4/p010.cpp
template std::string N<D>(const D& d);

// x4/p012.cpp
void f() { EXPECT(T::J(T::template k<int>())(), 1); }

// x4/p013.cpp
struct S { void Run(C* c) override{}; int x; };

// x4/p014.cpp
void f() { BIO* b(g(c.d(), 1)); Slice r(d->e); }

// x4/p015.cpp
void f() { auto x = static_cast<std::string*>(y); }

// x4/p016.cpp
auto f() -> std::enable_if_t<A<B>::value, C> { }

// x4/p017.cpp
void f() { absl::StatusOr<L<M>> x = y.z(); }

// x5/p000.cpp
struct S { void Run(C* c) override{}; int x; };

// x5/p001.cpp
struct S { void Run(C* c) override{} int x; };

// x5/p002.cpp
struct S { void Run(C* c) {}; int x; };

// x5/p003.cpp
struct S { void Run(C* c) override { g(); }; int x; };

// x5/p004.cpp
struct S { void Run(C* c) const {}; int x; };

// x5/p005.cpp
struct S { void Run(C* c) final {}; int x; };

// x5/p006.cpp
struct S { void Run(C* c) override {} ; int x; };

// x5/p007.cpp
struct S { ~S() override {}; int x; };

// x5/p008.cpp
struct S { S() {}; int x; };

// x5/p009.cpp
struct S { void Run(C* c) noexcept override {}; };

// x5/p010.cpp
struct S { void Run(C* c) const override { return; }; };

// x5/p011.cpp
void Run(C* c) {};

// x6/p003.cpp
void f() { void (*p)(T* c) = x; void (*q)(T* c); int (*r)(U); }

// x6/p004.cpp
void (*g)(H* req);

// x6/p005.cpp
void f() {}

// x6/p006.cpp
M* (*P)(Q* msg) = Stub;

// x6/p007.cpp
void f() {}

// x6/p008.cpp
X& X::operator=(X&&) = default;

// x6/p009.cpp
void f() {}

// x6/p010.cpp
A::A(B<C>* d) {}

// x6/p011.cpp
A::A(B<C<D>> d, E<F> g) {}

// x6/p012.cpp
A::A(const B<C> d) {}

// x6/p013.cpp
A::A(B d, E<F> g) {}

// x6/p014.cpp
A::A(B<C> d) : e(f<G>(1)) {}

// x6/p015.cpp
A::A(::B<C> d) {}

// x6/p016.cpp
A::~A() { (void)::U(a); (void)U(a); (void)b::U(a); }

// x6/p017.cpp
void f() { L l(m == nullptr ? D() : 1); L l2(m = 1); }

// x6/p018.cpp
void f() { M it(const_cast<N*>(&m), f); M i2(g<N*>(*m), f); M i3(N (&m), f); M i4(N (*m), f); }

// x6/p019.cpp
auto x = [&](const auto& d) -> std::e<!std::v<decltype(d.f())>::value> { };

// x6/p020.cpp
P<D> reg = { [](D* input) { auto b = op.key(); } };

// x6/p021.cpp
P<D> reg = { 1, [](D* input) { auto b = op.key(); } };

// x6/p022.cpp
P<D> reg{ [](D* input) { auto b = op.key(); } };
