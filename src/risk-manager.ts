export interface TradeResult {
  type: "BUY" | "LOSS" | "PROFIT";
  amount: number;
  token?: string;
}

export class RiskManager {
  private dailyLoss: number = 0;
  private openPositions: Set<string> = new Set();
  private readonly MAX_DAILY_LOSS = 0.5;
  private readonly MAX_POSITIONS = 3;

  canExecuteTrade(): boolean {
    return (
      this.openPositions.size < this.MAX_POSITIONS &&
      this.dailyLoss < this.MAX_DAILY_LOSS
    );
  }

  recordTrade(trade: TradeResult): void {
    if (trade.type === "BUY" && trade.token) {
      this.openPositions.add(trade.token);
    } else if (trade.type === "LOSS") {
      this.dailyLoss += trade.amount;
    } else if (trade.type === "PROFIT") {
      this.dailyLoss = Math.max(0, this.dailyLoss - trade.amount);
    }
  }

  getDailyLoss(): number {
    return this.dailyLoss;
  }

  getOpenPositionCount(): number {
    return this.openPositions.size;
  }

  removedPosition(token: string): void {
    this.openPositions.delete(token);
  }

  resetDaily(): void {
    this.dailyLoss = 0;
  }
}
