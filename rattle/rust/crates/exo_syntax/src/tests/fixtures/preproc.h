#ifndef PREPROC_H
#define PREPROC_H
/* doc */
#define X 1
int after_define(void);
/* lost */
#ifdef X
int in_ifdef(void);
#endif
#ifdef X
/* doc */
int f(void);
/* d2 */
#else
int g(void);
#endif
#if FOO(1) && defined(BAR)
int a;
#elif defined BAZ
int b;
#else
int c;
#endif
#define A 1 // trailing
#define B 2 /* c */
#define C(x) \
   ((x) + \
    1)
#define D
#define E(a, ...) f(a)
# define F 3
#define LONG(a, b,	\
    c) do {	\
	} while (0)
#undef F
#pragma once
#include MAC
#include "a/b.h" // c
#include <sys/x.h>
#  include <y.h>
#include"z.h"
#import "obj.h"
#include_next <n.h>
#error nope
#define MULTI 1 /* c
  more */
/* doc */
int after_multi;
#define BLANK 
#define SWALLOWED(x)  
int kept_after_blank;
#define BLANK2  
/* c */
int kept_after_comment;
#define BLANK3   

int swallowed_line;
struct s {
#define FLD 2
    int a;
#if X
    int b;
#else
    /* dc */
    int c;
#endif
};
enum e {
    A,
#ifdef Y
    B,
#endif
#ifdef NATIVE
    C = 1
#else
    C = 2
#endif
};
void h(void) {
#define IN 1
    g();
#undef IN
#if X
    g();
#else
    T v;
#endif
    switch (x) {
    case 1:
#ifndef W
    case 2:
#endif
        return;
    }
    if (a) {
        g();
    }
#if defined(Y) || defined(Z)
    else
        valid = TRUE;
#endif
    if (b) {
        g();
    }
#if defined(retry2)
    else if( retry2(err) ){
        g();
    }
#endif
}
#endif
