export interface TelegramNotification {
  type: "BUY" | "SELL" | "ERROR" | "PROFIT" | "LOSS" | "INFO";
  message: string;
  token?: string;
  amount?: number;
}

export class TelegramNotifier {
  private botToken?: string;
  private chatId?: string;
  private isEnabled: boolean;

  constructor(config?: { botToken?: string; chatId?: string }) {
    this.botToken = config?.botToken;
    this.chatId = config?.chatId;
    this.isEnabled = !!this.botToken && !!this.chatId;
  }

  async send(notification: TelegramNotification): Promise<void> {
    if (!this.isEnabled) {
      console.log(`📱 [TELEGRAM DISABLED] ${notification.type}: ${notification.message}`);
      return;
    }

    const emoji = {
      BUY: "🟢",
      SELL: "🔴",
      PROFIT: "💚",
      LOSS: "💔",
      ERROR: "⚠️",
      INFO: "ℹ️",
    }[notification.type];

    const text =
      `${emoji} ${notification.type}: ${notification.message}` +
      (notification.token ? `\n📌 Token: ${notification.token}` : "") +
      (notification.amount ? `\n💰 Amount: ${notification.amount.toFixed(6)} SOL` : "");

    try {
      const url = `https://api.telegram.org/bot${this.botToken}/sendMessage`;
      const response = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ chat_id: this.chatId, text, parse_mode: "HTML" }),
      });

      if (!response.ok) {
        console.error(`❌ Telegram send failed: ${response.statusText}`);
      }
    } catch (err) {
      console.error("❌ Telegram notification error:", err);
    }
  }
}
