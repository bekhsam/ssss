import dotenv from "dotenv";
import { Config } from "./types";

dotenv.config();

function loadConfig(): Config {
  const required = [
    "PRIVATE_KEY_HEX",
    "BOT_WALLET_ADDRESS",
    "HELIUS_API_KEY",
    "HELIUS_RPC_URL",
    "HELIUS_GRPC_ENDPOINT",
  ];

  for (const key of required) {
    if (!process.env[key]) {
      throw new Error(`${key} not set`);
    }
  }

  return {
    wallet: {
      privateKey: process.env.PRIVATE_KEY_HEX!,
      publicKey: process.env.BOT_WALLET_ADDRESS!,
    },
    helius: {
      apiKey: process.env.HELIUS_API_KEY!,
      rpcUrl: process.env.HELIUS_RPC_URL!,
      grpcEndpoint: process.env.HELIUS_GRPC_ENDPOINT!,
    },
    trading: {
      positionSize: 0.1,
      maxWallets: 5,
      maxWalletsToTrack: 5,
    },
    risk: {
      maxDailyLoss: 0.5,
      maxPositions: 3,
      stopLossPct: -20,
    },
    telegram: {
      botToken: process.env.TELEGRAM_BOT_TOKEN,
      chatId: process.env.TELEGRAM_CHAT_ID,
    },
    persistence: {
      dataDir: process.env.DATA_DIR || "./data",
      positionsFile: "positions.json",
      walletMemoryFile: "wallet-memory.json",
    },
  };
}

export { loadConfig };

let cachedConfig: Config | null = null;

export function getConfig(): Config {
  if (!cachedConfig) {
    cachedConfig = loadConfig();
  }
  return cachedConfig;
}

// Lazy-load: call getConfig() at runtime, not at module load
// This allows tests to set env vars before config is initialized
