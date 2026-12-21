#include "fast.h"
#include <vector>

namespace acme {
namespace pricing {

/// Looks prices up.
class Client : public Base, private Cache<int> {
public:
    explicit Client(int base);
    ~Client();

    int price() const { return round(base_); }
    virtual int total(int units) = 0;
    static int created;

    template <typename T>
    T convert(T value) {
        return value;
    }

private:
    int base_;
    std::vector<int> history_;
};

int Client::discounted(int percent) const {
    return this->price() * helper::scale(percent);
}

Client::Client(int base) : base_(base) {}

template <typename T>
class Box {
    T value;
};

template <typename T>
T max_of(T a, T b) {
    return a > b ? a : b;
}

using Quotes = std::vector<Client>;
typedef int cents_t;
enum class Tier { Free, Paid };

struct Point {
    int x;
};

}  // namespace pricing
}  // namespace acme

namespace acme::billing {
void charge() {
    auto client = new acme::pricing::Client(1);
    client->price();
    std::make_unique<acme::pricing::Point>();
    acme::pricing::Box<int> box;
}
}  // namespace acme::billing

int main() {
    acme::pricing::Client client(1);
    return client.price();
}
