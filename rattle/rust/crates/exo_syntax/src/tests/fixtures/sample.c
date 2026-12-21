#include <stdio.h>
#include "fast.h"

#define MAX_UNITS 500
#define SQUARE(x) ((x) * (x))

typedef struct point {
    int x;
    int y;
} point_t;

typedef unsigned long cents_t;
typedef int (*visitor)(int);

struct node {
    struct node *next;
    point_t at;
};

union value {
    int whole;
    float part;
};

enum tier { TIER_FREE, TIER_PAID = 2 };

static int requests = 0;
extern int shared_total;

int fast_total(int cents, int units);
static inline int *last_total(void);

/* The price of a number of units. */
int fast_total(int cents, int units) {
    struct node head;
    point_t origin = make_point(1, 2);
    head.next->at.x = SQUARE(3);
    hooks->audit(cents);
    printf("%d\n", requests);
    return cents * units;
}

int *last_total(void) {
    return 0;
}

int main(int argc, char **argv) {
    return fast_total(1, 2);
}
