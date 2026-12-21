using System;
using System.Collections.Generic;
using static System.Math;
using Client = Acme.Core.PricingClient;

namespace Acme.Pricing
{
    /// <summary>Serves quotes.</summary>
    [ApiController]
    [Route("api/[controller]")]
    public class QuoteController<T> : ControllerBase, IHandler where T : class
    {
        private readonly PricingClient _client;
        public const int Limit = 500;
        public int Count { get; set; }
        public event EventHandler Changed;

        public QuoteController(PricingClient client)
        {
            _client = client;
        }

        [HttpGet("{id}")]
        public async Task<Quote> Get(string id)
        {
            Audit();
            _client.Price(id);
            var quote = new Quote(1);
            Math.Round(1.0);
            return quote.WithTier(Tier.Paid).Normalise();
        }

        private void Audit()
        {
            int Twice(int value) => value * 2;
            Twice(1);
        }

        class Cache
        {
            void Clear() {}
        }
    }

    public interface IHandler
    {
        void Handle(int id);
        int Priority { get; }
    }

    public struct Point
    {
        public int X;
        public int Y;
    }

    public enum Tier { Free, Paid = 2 }

    public record Money(int Cents, string Currency);

    public delegate int Visitor(int value);
}
