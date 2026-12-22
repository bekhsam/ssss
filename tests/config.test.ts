import { loadConfig } from "../src/config";

describe("Configuration", () => {
  test("loads all required env vars and validates types", () => {
    process.env.PRIVATE_KEY_HEX = "a".repeat(64);
    process.env.BOT_WALLET_ADDRESS = "11111111111111111111111111111111";
    process.env.HELIUS_API_KEY = "test-key";
    process.env.HELIUS_RPC_URL = "https://mainnet.helius-rpc.com";
    process.env.HELIUS_GRPC_ENDPOINT = "grpc://mainnet.helius-rpc.com:11111";

    const config = loadConfig();

    expect(config.wallet.privateKey).toBeDefined();
    expect(config.helius.apiKey).toBe("test-key");
    expect(config.trading.positionSize).toBe(0.1);
  });

  test("throws if PRIVATE_KEY_HEX is missing", () => {
    delete process.env.PRIVATE_KEY_HEX;
    expect(() => loadConfig()).toThrow("PRIVATE_KEY_HEX not set");
  });
});
