# Live Test Procedure (0.01 SOL)

## Pre-Flight Checklist

- [ ] Dry-run passed 10 trades without issues
- [ ] Kill-switch tested and confirmed firing within 1s
- [ ] Latency < 200ms validated in dry-run
- [ ] Vault key loaded and tested (can sign tx)
- [ ] Daily loss limit set to 0.1 SOL (test limit)
- [ ] Position limit set to 1 (only 1 position at a time)

## Launch

```bash
bash scripts/start-live-test.sh
```

## During Test

- Watch logs for every trade
- Verify each trade:
  - Mint matches tracked wallet's purchase
  - Amount = 0.01 SOL
  - Latency < 200ms
  - PnL sign is correct (+ or -)

## After 24h

Review metrics:
- Total trades
- Win rate
- Average PnL
- Max drawdown

If results are positive (> 50% win rate), proceed to 0.1 SOL production.
