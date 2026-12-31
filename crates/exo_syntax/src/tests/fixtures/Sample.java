package com.acme.pricing;

import java.util.List;
import java.util.*;
import static com.acme.core.Money.round;
import com.acme.core.PricingClient;

/**
 * Serves quotes.
 */
@RestController
@RequestMapping("/v1/quotes")
public class QuoteController<T extends Base> extends BaseController implements Handler, java.io.Serializable {
    private static final int LIMIT = 500;
    private final PricingClient client, fallback;

    public QuoteController(PricingClient client) {
        this.client = client;
    }

    /** One quote. */
    @GetMapping("/{id}")
    public Quote get(@PathVariable String id) {
        return client.price(id);
    }

    @PostMapping(value = "/create", consumes = "application/json")
    public Quote create(@RequestBody Quote quote) {
        round(1);
        audit();
        this.audit();
        Money.round(2);
        List<Quote> all = new ArrayList<>();
        return new Quote(quote.sku()).withTier(Tier.PAID).normalise();
    }

    @RequestMapping(path = "/all", method = RequestMethod.GET)
    public List<Quote> all() {
        return restTemplate.getForObject("https://rates.example.test/v1/all", List.class);
    }

    private void audit() {}

    void log(int code) {}

    void log(String message) {}

    static class Cache {
        int size;

        void clear() {}
    }

    interface Listener {
        int PRIORITY = 1;

        void changed(int id);
    }

    enum Tier {
        FREE, PAID(2);

        Tier() {}

        Tier(int weight) {}

        int weight() {
            return 0;
        }
    }

    record Point(int x, int y) {
        int sum() {
            return x + y;
        }
    }

    @interface Audited {
        String value();
    }
}
