import { Position, TradeOrder } from "./types";

export class ExitMonitor {
  private positions: Map<string, Position> = new Map();

  async checkExitTriggers(): Promise<TradeOrder[]> {
    const exits: TradeOrder[] = [];
    for (const [tokenMint, position] of this.positions) {
      const elapsed = Date.now() - position.entry_time.getTime();
      if (elapsed > 3600000) {
        exits.push({
          action: "SELL",
          token_mint: tokenMint,
          amount_sol: 0.1,
          source_wallet: position.source_wallet,
          created_at: new Date(),
        });
      }
    }
    return exits;
  }

  addPosition(position: Position): void {
    this.positions.set(position.token_mint, position);
  }

  removePosition(tokenMint: string): void {
    this.positions.delete(tokenMint);
  }
}
