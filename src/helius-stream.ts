export interface ParsedTransaction {
  mint: string;
  buyer: string;
  amount: number;
  price: number;
  action?: "BUY" | "SELL";
}

export class HeliusStream {
  private endpoint: string;
  private trackedWallets: Set<string>;
  private callback?: (tx: ParsedTransaction) => void;

  constructor(config: { endpoint: string; trackedWallets: string[] }) {
    this.endpoint = config.endpoint;
    this.trackedWallets = new Set(config.trackedWallets);
  }

  onTransaction(callback: (tx: ParsedTransaction) => void): void {
    this.callback = callback;
  }

  async simulate(tx: ParsedTransaction): Promise<void> {
    if (this.trackedWallets.has(tx.buyer) && this.callback) {
      this.callback({ ...tx, action: "BUY" });
    }
  }
}
