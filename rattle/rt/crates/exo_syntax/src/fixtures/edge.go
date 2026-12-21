// Package edge holds one hard case a line for the Go scanner.
package edge

import "os"

import (
	"context"
	// A comment between imports.
	str "strings"
	_ "embed"
)

// Limits. The doc goes to the first name only.
const (
	// Low is the floor.
	Low, High = 1, 100
	Mid       = (Low + High) / 2
)

const (
	Only = iota
)

const Single int = 3

// Counters, with a block comment.
var (
	hits, misses int /* trailing */
	table        = map[string][]Entry{"a": {{Name: "x"}, {Name: "y"}}}
	handler      func(ctx context.Context, e *Entry) (Result, error)
	ch           chan<- *Entry
	fixed        [len(prefix) + 4]byte
)

var one, two = os.Getenv("ONE"), str.ToUpper("two")

type (
	// Entry is a row.
	Entry struct {
		Name string `json:"name"`
		// Tags, two names on one line.
		Tags, Labels []string
		*Embedded
		pkg.Mixin
		Next *Entry
		Fn   func(a int, b ...Opt) (r Result, err error)
		Anon struct {
			Inner int
		}
	}

	Result = map[string]any
	Opt    func(*Entry)
)

type (
	Lone interface {
		// Close ends it.
		Close() error
	}
)

type Number interface {
	~int | ~int64 | float64
	comparable
	String() string
	Compare(other Number) (int, error)
	fmt.Stringer
}

type Tree[T Number, K comparable] struct {
	Left, Right *Tree[T, K]
	Value       T
	Index       map[K][]T
}

type Matrix [3][3]float64
type Grid [Size * 2]Cell
type Alias = pkg.Other[int, Entry]
type Fn func(Entry) Result
type Chan <-chan Entry

func (t *Tree[T, K]) Insert(v T) *Tree[T, K] {
	if t == nil {
		return &Tree[T, K]{Value: v}
	}
	return t
}

func (Entry) Plain()        {}
func (e pkg.Remote) Other() {}
func (e *(Entry)) Paren()   {}

func external(a, b int) int

func variadic(first string, rest ...Opt) (n int, err error) {
	for _, opt := range rest {
		opt(nil)
	}
	return len(rest), nil
}

func unnamed(int, pkg.Thing, *Entry, []Opt, func(Entry) Result, chan<- Cell) (Result, error) {
	return nil, nil
}

func generics[T any, S ~[]T](s S, f func(T) bool) (out S) {
	a := Map[int, string](s, f)
	b := pkg.Map[int, Entry](s)
	c := Convert[Entry](s)
	d := reflect.TypeFor[pkg.Thing]()
	e := NewSet[*pkg.Thing]()
	g := handlers[name]()
	h := handlers[name](1, 2)
	i := NewStack[func() error]()
	j := Pair[int, Entry]{1, Entry{}}
	k := cache.items[key.Kind][key.Name]
	l := grid[row][col]
	m := sizes[len(s)-1]
	n := (*Tree[T, Entry])(nil)
	o := new[a.b][c.d]
	return append(out, a, b, c, d, e, g, h, i, j, k, l, m, n, o)
}

func statements(x any, items []Entry) {
	switch v := x.(type) {
	case nil, Entry, *Entry, []Opt, pkg.Thing, map[string]Cell:
		use(v)
	case fmt.Stringer:
		v.String()
	default:
	}
	switch {
	case x == nil:
		// Not a doc: the first comment of a case.
		type first int
		// A doc.
		type second int
	}
	if e, ok := x.(Entry); ok && e.Name != "" {
		e.Plain()
	}
	for i := range items {
		items[i].Next.Plain()
	}
	if items[0] == (Entry{}) {
		return
	}
	for _, e := range []Entry{{Name: "a"}, {}} {
		go e.Plain()
		defer func(e Entry) { e.Plain() }(e)
	}
	p := &Entry{Name: "p", Next: &Entry{}, Fn: nil}
	q := struct{ A, B Cell }{}
	r := []*pkg.Thing{nil}
	s := map[Key]func(Entry){}
	t := make([]Entry, 0, len(items))
	u := new(Tree[Number, string])
	w := make(chan Cell)
	arr := [...]Cell{1, 2}
	conv := []byte("text")
	fn := func(a Entry) (Result, error) {
		// Not a doc.
		var inner Cell
		return nil, nil
	}
	a.b.c.d.e()
	a.b.c.d()
	first().second().third()
	x.(Entry).Plain()
	items[0].Plain()
	select {
	case v := <-w:
		use(v)
	case w <- Cell(1):
	}
label:
	for {
		break label
	}
	_, _, _, _, _, _, _, _, _, _ = p, q, r, s, t, u, arr, conv, fn, Low
}

func routes(mux *http.ServeMux, r *gin.Engine, client *http.Client) {
	mux.HandleFunc("/health", health)
	mux.Handle("POST /v1/items/{id}", handler)
	r.GET("/v1/users/:id", getUser)
	r.Group("/api").DELETE("/things/*rest", drop)
	HandleFunc("/bare", health)
	mux.HandleFunc("/one-argument")
	mux.HandleFunc(`/raw/{id}`, health)
	http.Get("https://api.example.test/v1/rates")
	client.Post("/v1/quotes", "application/json", nil)
	resty.New().R().Get("https://api.example.test/v2/things/" + id)
	conn.Invoke(ctx, "/acme.pricing.v1.Quotes/GetQuote", in, out)
	fmt.Println("not a url", `raw
string over lines`, 'x', '\'', "esc \" quote")
}

var literal = func() Result {
	// Not a doc.
	var captured Cell
	type local struct{ F Cell }
	return Result{}
}

var _ Number = (*Impl)(nil)

func last() { x := 0x1p-2 + 1e+3 + .5 + 'a'; _ = x /* c */ }
