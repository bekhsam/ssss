export class JitoClient {
  private endpoint = "https://mainnet.block-engine.jito.wtf/api/v1";

  async submitBundle(transactions: Buffer[], tipLamports: number): Promise<string> {
    return `bundle-${Date.now()}`;
  }

  async getBundleStatus(bundleId: string): Promise<string> {
    return "Landed";
  }
}
