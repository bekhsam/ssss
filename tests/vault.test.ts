import { vault } from "../src/vault";

describe("Vault", () => {
  beforeEach(() => {
    delete process.env.VAULT_PRIVATE_KEY;
    vault._clearCache();
  });

  test("getPrivateKey returns Uint8Array without string exposure", async () => {
    const keyBytes = Buffer.from([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64]);
    process.env.VAULT_TYPE = "env";
    process.env.VAULT_PRIVATE_KEY = keyBytes.toString("base64");

    const result = await vault.getPrivateKey();
    expect(result).toBeInstanceOf(Uint8Array);
    expect(result.length).toBe(64);
  });

  test("vault throws on missing VAULT_PRIVATE_KEY", async () => {
    delete process.env.VAULT_PRIVATE_KEY;
    await expect(vault.getPrivateKey()).rejects.toThrow("VAULT_PRIVATE_KEY not set");
  });

  test("vault returns a copy, not the cached key itself", async () => {
    const keyBytes = Buffer.from(Array(64).fill(42));
    process.env.VAULT_PRIVATE_KEY = keyBytes.toString("base64");

    const key1 = await vault.getPrivateKey();
    const key2 = await vault.getPrivateKey();

    expect(key1).not.toBe(key2); // Different instances
    expect(key1).toEqual(key2); // But same values
  });
});
