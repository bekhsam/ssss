import { JupiterExecutor } from "../src/jupiter-executor";
import { vault } from "../src/vault";

describe("JupiterExecutor", () => {
  beforeEach(() => {
    vault._clearCache();
    const keyBytes = Buffer.from(Array(64).fill(42));
    process.env.VAULT_PRIVATE_KEY = keyBytes.toString("base64");
  });

  test("executeSwap returns signature and measures latency < 30ms", async () => {
    const executor = new JupiterExecutor();
    const result = await executor.executeSwap({
      mint: "Token123",
      amountSol: 0.01,
      maxSlippageBps: 1500,
    });

    expect(result.txSignature).toBeDefined();
    expect(result.latencyMs).toBeLessThan(30);
  });
});
