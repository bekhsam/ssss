import { RiskManager } from "../src/risk-manager";

describe("RiskManager", () => {
  test("blocks trade if daily loss >= 0.5 SOL", () => {
    const rm = new RiskManager();
    rm.recordTrade({ type: "LOSS", amount: 0.5 });
    expect(rm.canExecuteTrade()).toBe(false);
  });

  test("allows trade if positions < 3", () => {
    const rm = new RiskManager();
    rm.recordTrade({ type: "BUY", amount: 0.1, token: "Token1" });
    expect(rm.canExecuteTrade()).toBe(true);
  });

  test("blocks trade if positions == 3", () => {
    const rm = new RiskManager();
    for (let i = 0; i < 3; i++) {
      rm.recordTrade({ type: "BUY", amount: 0.1, token: `Token${i}` });
    }
    expect(rm.canExecuteTrade()).toBe(false);
  });

  test("getDailyLoss returns correct amount", () => {
    const rm = new RiskManager();
    rm.recordTrade({ type: "LOSS", amount: 0.1 });
    rm.recordTrade({ type: "LOSS", amount: 0.2 });
    expect(rm.getDailyLoss()).toBeCloseTo(0.3, 2);
  });

  test("profit reduces daily loss", () => {
    const rm = new RiskManager();
    rm.recordTrade({ type: "LOSS", amount: 0.3 });
    rm.recordTrade({ type: "PROFIT", amount: 0.2 });
    expect(rm.getDailyLoss()).toBeCloseTo(0.1, 2);
  });
});
