import fs from "fs";
import path from "path";
import { Position } from "./types";

export interface PersistenceData {
  positions: Map<string, Position>;
  walletMemory: Set<string>;
  lastUpdated: Date;
}

export class Persistence {
  private dataDir: string;
  private positionsFile: string;
  private walletMemoryFile: string;

  constructor(config: { dataDir: string; positionsFile: string; walletMemoryFile: string }) {
    this.dataDir = config.dataDir;
    this.positionsFile = path.join(config.dataDir, config.positionsFile);
    this.walletMemoryFile = path.join(config.dataDir, config.walletMemoryFile);

    // Ensure data directory exists
    if (!fs.existsSync(this.dataDir)) {
      fs.mkdirSync(this.dataDir, { recursive: true });
    }
  }

  savePositions(positions: Map<string, Position>): void {
    const data = {
      positions: Array.from(positions.entries()),
      timestamp: new Date().toISOString(),
    };
    fs.writeFileSync(this.positionsFile, JSON.stringify(data, null, 2));
  }

  loadPositions(): Map<string, Position> {
    if (!fs.existsSync(this.positionsFile)) {
      return new Map();
    }
    const data = JSON.parse(fs.readFileSync(this.positionsFile, "utf-8"));
    return new Map(data.positions);
  }

  saveWalletMemory(wallets: Set<string>): void {
    const data = {
      wallets: Array.from(wallets),
      timestamp: new Date().toISOString(),
    };
    fs.writeFileSync(this.walletMemoryFile, JSON.stringify(data, null, 2));
  }

  loadWalletMemory(): Set<string> {
    if (!fs.existsSync(this.walletMemoryFile)) {
      return new Set();
    }
    const data = JSON.parse(fs.readFileSync(this.walletMemoryFile, "utf-8"));
    return new Set(data.wallets);
  }
}
