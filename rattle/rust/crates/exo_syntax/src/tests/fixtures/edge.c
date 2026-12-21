/* Declarations and declarators as the reference grammar reads them. */
#include <stddef.h>
#include "edge.h"

/* doc */
typedef struct p { int x; } p_t, *pp;
/* d2 */
static struct q { int y; } v1, v2;
/* d3 */
struct r { /* fx */ int x, y; /* fz */ int z; };
/* d4 */
enum e { /* da */ A, /* db */
  B, C };
/* d5 */
int g1, g2;
// l1

// l2
int h(void);
int k(void); /* trailing */
int m(void);
/* lost: an enum alone without a name */
enum { LONE_A = 0, LONE_B };
/* kept: a declaration */
enum { KEPT_A } kept;

typedef int (*fn_t)(int a, T b);
typedef struct s s_t;
typedef enum { A1 } e_t;
typedef T arr_t[4], *ptr_t;
typedef void fv(int);
typedef void (name_t)(int);
typedef int (arr2_t)[3];
typedef unsigned long size_t;
typedef void (__cdecl *handler_t)(int);
extern int (*signal(int, void (*)(int)))(int);
int (*fp)(void) = 0;
int *(*get(void))[3];
static int (*const tbl[])(int) = { f1 };
extern "C" { int cf(void); }
extern "C" int cg(void);
int;
struct fwd;
int (var);
void g(void (cb)(int), int (x), T (y));
static const char *names[] = { "a", "b" };
static struct s tbl2[] = { { .name = "x", .fn = go }, { "y", stop } };
int (*handlers[3])(int);
char *p, **q, r[3][4], (*s)[3];
void (*signal2(int sig, void (*func)(int)))(int) { return 0; }
T *alloc(void), x1, *x2;
int f(void), g2(int a);
const T f1(void);
T const *f2(const struct s *restrict p);
static inline unsigned long f3(void) { return 0; }
unsigned f4(void);
long long unsigned f5(void);
unsigned T f6(void);
_Bool f7(void);
struct s f8(void) { }
enum e f9(void);
void f10(int n, int a[static n]);
void f11(int, ...);
void f12();
T f13(a, b) T2 a; T3 b; { return a; }
int k2(a, b) { return g(a); }
void f14(unsigned a, T, U u, const V, W *, X x[], Y (*)(Z), unsigned b c) {
    unsigned d * e;
    unsigned g, h;
}
int f15(void) __attribute__((format(printf, 1, 2)));
__attribute__((unused)) static int f16(void) { return 0; }
void f17(void) NOEX { g(); }
void f18(void) MAC(x) { g(); }
static const char *f19(const char *beg)
  WARN_UNUSED_RESULT;

struct packed { int a; } __attribute__((packed));
struct __attribute__((packed)) packed2 { int b; };
typedef struct { int c; } __attribute__((aligned(8))) u_t;
struct { int a; } anon;
enum named : int { N1 };
enum vals {
    /* da */
    VA = 1 << 2,
    // db
    VB = f(3),
    VC
};
struct outer {
    T;
    T2 a : 3, b;
    T3 (*cb)(U u);
    int fn(V);
    struct in { int z; } m;
    struct { int w; };
    union { int q; } un;
    BIT(flag);
};
__extension__ typedef long long ll_t;
X;
X Y;
FOO(x);
FOO(x) { g(); }
static FOO(x) y;
monotime (*getMonotonic)(void) = NULL;
LUALIB_API int (luaopen_base) (lua_State *L);
typedef __int32 int32_t;
typedef unsigned __int32 uint32_t;
typedef __vector unsigned long long v_u64;
GENERATE_TEST(dict)
GENERATE_TEST(table)
int main(void) {
    return run(a, b);
}
