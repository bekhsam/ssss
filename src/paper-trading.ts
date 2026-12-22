import { TradeOrder, Position } from "./types";
import { AuditLogger, TradeLog } from "./audit-logger";

export class PaperTradingEngine {
  private isEnabled: boolean = process.env.PAPER_TRADING === "true";
  private auditLogger: AuditLogger;
  private simulatedPositions: Map<string, Position> = new Map();
  private simulatedPrices: Map<string, number> = new Map();
  private startTime: number = Date.now();
  private readonly DURATION_MS = 72 * 60 * 60 * 1000; // 72 hours

  constructor() {
    this.auditLogger = new AuditLogger();
    console.log(
      `📄 ${this.isEnabled ? "PAPER TRADING MODE" : "REAL TRADING MODE"} activated`
    );
  }

  async executeTrade(order: TradeOrder): Promise<boolean> {
    if (!this.isEnabled) {
      return false; // Real trading would execute here
    }

    console.log(`[PAPER] Simulating ${order.action} for ${order.token_mint}`);

    // Simulate entry price
    const entryPrice = this.getSimulatedPrice(order.token_mint);
    const position: Position = {
      token_mint: order.token_mint,
      entry_price: entryPrice,
      entry_time: new Date(),
      amount_tokens: (order.amount_sol * 1e6) / entryPrice,
      source_wallet: order.source_wallet,
      pnl_sol: 0,
    };

    this.simulatedPositions.set(order.token_mint, position);

    // Log trade
    this.auditLogger.logTrade({
      timestamp: new Date().toISOString(),
      action: order.action as "BUY" | "SELL",
      token_mint: order.token_mint,
      amount_sol: order.amount_sol,
      price_entry: entryPrice,
      price_exit: 0,
      pnl_sol: 0,
      source_wallet: order.source_wallet,
      exit_reason: "ENTRY",
    });

    return true;
  }

  async closePosition(tokenMint: string, reason: string): Promise<number> {
    const position = this.simulatedPositions.get(tokenMint);
    if (!position) return 0;

    const exitPrice = this.getSimulatedPrice(tokenMint) * (0.9 + Math.random() * 0.2); // ±10%
    const pnl = (exitPrice - position.entry_price) * position.amount_tokens;

    console.log(
      `[PAPER] Closing ${tokenMint}: ${reason}, PnL: ${pnl.toFixed(6)} SOL`
    );

    // Log exit
    this.auditLogger.logTrade({
      timestamp: new Date().toISOString(),
      action: "SELL",
      token_mint: tokenMint,
      amount_sol: 0.1,
      price_entry: position.entry_price,
      price_exit: exitPrice,
      pnl_sol: pnl,
      source_wallet: position.source_wallet,
      exit_reason: reason,
    });

    this.simulatedPositions.delete(tokenMint);
    return pnl;
  }

  private getSimulatedPrice(tokenMint: string): number {
    if (!this.simulatedPrices.has(tokenMint)) {
      // Random price between 0.0001 and 0.001 SOL per token
      this.simulatedPrices.set(
        tokenMint,
        0.0001 + Math.random() * 0.0009
      );
    }
    return this.simulatedPrices.get(tokenMint)!;
  }

  getRemainingTime(): number {
    return Math.max(0, this.DURATION_MS - (Date.now() - this.startTime));
  }

  isExpired(): boolean {
    return this.getRemainingTime() === 0;
  }

  getStats() {
    return {
      paperMode: this.isEnabled,
      elapsedHours: ((Date.now() - this.startTime) / (1000 * 60 * 60)).toFixed(1),
      remainingHours: (this.getRemainingTime() / (1000 * 60 * 60)).toFixed(1),
      openPositions: this.simulatedPositions.size,
    };
  }
}
