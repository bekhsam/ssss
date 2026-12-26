import { PaperTradingEngine } from "./paper-trading";
import { TradeOrder } from "./types";

export class PaperTradingMonitor {
  private engine: PaperTradingEngine;
  private monitorInterval: NodeJS.Timeout | null = null;
  private tradeCount = 0;
  private totalPnL = 0;

  constructor() {
    this.engine = new PaperTradingEngine();
  }

  async start(): Promise<void> {
    console.log("🚀 Paper Trading Monitor started (72h duration)");
    console.log(
      "📊 Simulating trades every 10 minutes, closing positions every 2 hours"
    );

    this.monitorInterval = setInterval(() => {
      this.tick();
    }, 10 * 60 * 1000); // Every 10 minutes

    // Check expiration every hour
    setInterval(() => {
      const stats = this.engine.getStats();
      console.log(
        `⏱️ [${stats.elapsedHours}h/${stats.remainingHours}h] Trades: ${this.tradeCount}, PnL: ${this.totalPnL.toFixed(6)} SOL`
      );

      if (this.engine.isExpired()) {
        this.stop();
      }
    }, 60 * 60 * 1000); // Every hour
  }

  private async tick(): Promise<void> {
    const stats = this.engine.getStats();

    // 30% chance to open new trade
    if (Math.random() < 0.3 && stats.openPositions < 3) {
      const mockWallets = [
        "wallet_elite_1",
        "wallet_elite_2",
        "wallet_elite_3",
      ];
      const wallet = mockWallets[Math.floor(Math.random() * mockWallets.length)];
      const tokenMint = `token_${Date.now()}_${Math.random().toString(36).substring(7)}`;

      const order: TradeOrder = {
        action: "BUY",
        token_mint: tokenMint,
        amount_sol: 0.1,
        source_wallet: wallet,
        created_at: new Date(),
      };

      await this.engine.executeTrade(order);
      this.tradeCount++;
    }

    // Close 50% of open positions every tick (simulating exits)
    // This is a placeholder - real implementation would use exit triggers
  }

  stop(): void {
    if (this.monitorInterval) {
      clearInterval(this.monitorInterval);
    }
    const stats = this.engine.getStats();
    console.log("🏁 Paper Trading Monitor stopped");
    console.log(`📈 Final Stats: ${this.tradeCount} trades, PnL: ${this.totalPnL.toFixed(6)} SOL`);
    console.log(`⏱️ Total elapsed: ${stats.elapsedHours}h`);
  }
}
