import { JitoBundler } from "../src/jito-bundler";

describe("JitoBundler", () => {
  test("submitBundle returns bundle ID with valid tip", async () => {
    const bundler = new JitoBundler();
    const bundleId = await bundler.submitBundle({
      transactions: ["mock-tx"],
      tipLamports: 100000,
    });

    expect(bundleId).toMatch(/^bundle_/);
  });

  test("submitBundle throws if tip < 50000 lamports", async () => {
    const bundler = new JitoBundler();
    await expect(
      bundler.submitBundle({
        transactions: ["mock-tx"],
        tipLamports: 10000,
      })
    ).rejects.toThrow("Tip too low");
  });
});
