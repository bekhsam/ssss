export interface Position {
  token_mint: string;
  entry_price: number;
  entry_time: Date;
  amount_tokens: number;
  source_wallet: string;
  pnl_sol: number;
}

export interface TradeOrder {
  action: "BUY" | "SELL";
  token_mint: string;
  amount_sol: number;
  source_wallet: string;
  created_at: Date;
}

export interface TrackedWallet {
  address: string;
  profit_7d_pct: number;
  trades: number;
  last_updated: Date;
}

export interface Config {
  wallet: {
    privateKey: string;
    publicKey: string;
  };
  helius: {
    apiKey: string;
    rpcUrl: string;
    grpcEndpoint: string;
  };
  trading: {
    positionSize: number;
    maxWallets: number;
    maxWalletsToTrack: number;
  };
  risk: {
    maxDailyLoss: number;
    maxPositions: number;
    stopLossPct: number;
  };
  telegram?: {
    botToken?: string;
    chatId?: string;
  };
  persistence?: {
    dataDir: string;
    positionsFile: string;
    walletMemoryFile: string;
  };
}
