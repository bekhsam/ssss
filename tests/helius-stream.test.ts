import { HeliusStream } from "../src/helius-stream";

describe("HeliusStream", () => {
  test("fires callback when tracked wallet buys token", async () => {
    const callback = jest.fn();
    const stream = new HeliusStream({
      endpoint: "grpc://helius:11111",
      trackedWallets: ["wallet_elite_1"],
    });

    stream.onTransaction(callback);
    await stream.simulate({ mint: "Token123", buyer: "wallet_elite_1", amount: 1000, price: 0.0001 });

    expect(callback).toHaveBeenCalledWith(
      expect.objectContaining({
        mint: "Token123",
        buyer: "wallet_elite_1",
        action: "BUY",
      })
    );
  });
});
