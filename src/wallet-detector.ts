import { TrackedWallet, Config } from "./types";

export class WalletDetector {
  private trackedWallets: Map<string, TrackedWallet> = new Map();
  private lastRefresh: number = 0;
  private readonly REFRESH_INTERVAL = 3600000;

  async refreshIfNeeded(): Promise<TrackedWallet[]> {
    const now = Date.now();
    if (now - this.lastRefresh >= this.REFRESH_INTERVAL) {
      await this.refresh();
    }
    return Array.from(this.trackedWallets.values());
  }

  private async refresh(): Promise<void> {
    // Placeholder: would query Helius API
    this.lastRefresh = Date.now();
  }

  isTracked(wallet: string): boolean {
    return this.trackedWallets.has(wallet);
  }

  getWalletMetrics(wallet: string): TrackedWallet | undefined {
    return this.trackedWallets.get(wallet);
  }
}
