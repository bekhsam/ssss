/**
 * Calculate initial token price based on purchase details
 * When a wallet buys a new token, we need to calculate the price from the swap
 */
export class PriceCalculator {
  /**
   * Calculate price per token at entry
   * price = amountSolSpent / tokensReceived
   */
  calculateEntryPrice(solSpent: number, tokensReceived: number): number {
    if (tokensReceived === 0) return 0;
    return solSpent / tokensReceived;
  }

  /**
   * Calculate stop loss price
   * stopLoss = entryPrice * (1 + stopLossPct / 100)
   */
  calculateStopLoss(entryPrice: number, stopLossPct: number = -20): number {
    return entryPrice * (1 + stopLossPct / 100);
  }

  /**
   * Check if current price hit stop loss
   */
  isStopLossTriggered(currentPrice: number, stopLossPrice: number): boolean {
    return currentPrice <= stopLossPrice;
  }

  /**
   * Calculate PnL in SOL
   * pnl = (currentPrice - entryPrice) * tokensHeld
   */
  calculatePnL(currentPrice: number, entryPrice: number, tokensHeld: number): number {
    return (currentPrice - entryPrice) * tokensHeld;
  }
}
