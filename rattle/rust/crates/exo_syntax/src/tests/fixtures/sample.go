// Package pricing answers price lookups.
package pricing

import (
	"fmt"
	"net/http"

	util "example.test/acme/payments/svc/internal/util"
	. "strings"
	_ "embed"
)

const DefaultCurrency = "EUR"

const (
	Free, Paid = 0, 1
	Custom     = iota
)

var requests int

// Client looks prices up.
type Client struct {
	Base        int
	name, label string
	http.Handler
	*Cache
}

// Pricer is anything with a price.
type Pricer interface {
	Price(sku string) (int, error)
	fmt.Stringer
}

type ID int

type Quotes = map[string]Client

type Pair[K comparable, V any] struct {
	Key K
	Val V
}

// Price is the price of one unit.
func (c *Client) Price(sku string) (int, error) {
	return util.Round(c.Base), nil
}

func (p Pair[K, V]) First() K {
	return p.Key
}

func Total[T any](cents int, units ...T) int {
	return cents * len(units)
}

func main() {
	c := &Client{Base: 100}
	fmt.Println(Total(c.Base, 1, 2, 3))
	c.Price("a")
	http.HandleFunc("/v1/quotes", handleQuotes)
	mux.HandleFunc("GET /v1/quotes/{id}", handleQuotes)
	r.POST("/v1/claims/:id", createClaim)
	http.Get("https://rates.example.test/v1/rates")
	go func() { audit(ToUpper("x")) }()
	var p Pricer = c
	_ = p
}

func handleQuotes(w http.ResponseWriter, r *http.Request) {}
