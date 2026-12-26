import { SimulationMode } from "../src/simulation-mode";
import { vault } from "../src/vault";

describe("Integration - Full Workflow", () => {
  beforeEach(() => {
    vault._clearCache();
    const keyBytes = Buffer.from(Array(64).fill(42));
    process.env.VAULT_PRIVATE_KEY = keyBytes.toString("base64");
  });

  test("Full workflow: track -> parse -> execute -> latency < 200ms", async () => {
    const sim = new SimulationMode();

    const result = await sim.processSimulatedTx({
      mint: "Token123",
      amount: 1000,
      price: 0.0001,
    });

    expect(result.action).toBe("BUY");
    expect(result.token_mint).toBe("Token123");
    expect(result.amount_sol).toBe(0.01);
    expect(result.latencyMs).toBeLessThan(200);
    expect(result.dryRun).toBe(true);
  });
});
