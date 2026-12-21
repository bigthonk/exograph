using Acme.Pricing;

namespace Acme.Web;

public class Program
{
    public static void Main(string[] args)
    {
        var controller = new QuoteController<object>(null);
    }
}
