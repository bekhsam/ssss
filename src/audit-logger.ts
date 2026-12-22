import fs from "fs";
import path from "path";

export interface TradeLog {
  timestamp: string;
  action: "BUY" | "SELL";
  token_mint: string;
  amount_sol: number;
  price_entry: number;
  price_exit: number;
  pnl_sol: number;
  source_wallet: string;
  exit_reason: string;
}

export class AuditLogger {
  private filePath: string;

  constructor(logDir: string = "./logs") {
    if (!fs.existsSync(logDir)) {
      fs.mkdirSync(logDir, { recursive: true });
    }
    const date = new Date().toISOString().split("T")[0];
    this.filePath = path.join(logDir, `audit-${date}.csv`);
    this.ensureHeaderExists();
  }

  private ensureHeaderExists(): void {
    if (!fs.existsSync(this.filePath)) {
      const header =
        "timestamp,action,token_mint,amount_sol,price_entry,price_exit,pnl_sol,source_wallet,exit_reason\n";
      fs.writeFileSync(this.filePath, header);
    }
  }

  logTrade(trade: TradeLog): void {
    const row =
      `${trade.timestamp},${trade.action},${trade.token_mint},${trade.amount_sol},` +
      `${trade.price_entry},${trade.price_exit},${trade.pnl_sol},${trade.source_wallet},${trade.exit_reason}\n`;
    fs.appendFileSync(this.filePath, row);
  }
}
