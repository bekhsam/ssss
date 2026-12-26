import { getConfig } from "./config";
import { PaperTradingMonitor } from "./paper-trading-monitor";

async function main() {
  console.log("🤖 Solana Copy Trading Bot initialized");
  try {
    const config = getConfig();
    console.log(`💰 Position size: ${config.trading.positionSize} SOL`);
    console.log(`🛑 Max daily loss: ${config.risk.maxDailyLoss} SOL`);

    // Start paper trading monitor
    if (process.env.PAPER_TRADING === "true") {
      console.log("📄 Starting paper trading (72h)...");
      const monitor = new PaperTradingMonitor();
      await monitor.start();

      // Graceful shutdown
      process.on("SIGINT", () => {
        console.log("\n🛑 Stopping paper trading...");
        monitor.stop();
        process.exit(0);
      });
    } else {
      console.log("💰 Real trading mode - not implemented yet");
    }
  } catch (err) {
    console.error("❌ Config error:", err);
    process.exit(1);
  }
}

main();
