let cachedKey: Uint8Array | null = null;

export const vault = {
  async getPrivateKey(): Promise<Uint8Array> {
    if (!cachedKey) {
      const encoded = process.env.VAULT_PRIVATE_KEY;
      if (!encoded) throw new Error("VAULT_PRIVATE_KEY not set");

      try {
        cachedKey = new Uint8Array(Buffer.from(encoded, "base64"));
        if (cachedKey.length !== 64) {
          throw new Error("Invalid key length");
        }
      } catch (e) {
        throw new Error("Invalid VAULT_PRIVATE_KEY encoding");
      }
    }

    // Return a copy, never the cached key itself
    return new Uint8Array(cachedKey);
  },

  // For testing only - clear cache
  _clearCache(): void {
    cachedKey = null;
  },
};
