import { getConfig } from "./config";

console.log("🤖 Solana Copy Trading Bot initialized");
try {
  const config = getConfig();
  console.log(`💰 Position size: ${config.trading.positionSize} SOL`);
  console.log(`🛑 Max daily loss: ${config.risk.maxDailyLoss} SOL`);
} catch (err) {
  console.error("❌ Config error:", err);
}
