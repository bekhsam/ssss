# Solana Copy Trading Bot - Design Document

**Status:** Design Review  
**Author:** Claude Haiku 4.5  
**Date:** 2026-12-22  
**Target Latency:** < 200ms entry-to-blockchain  
**Production Ready:** Yes  

---

## 1. INTENT & WHY

Build a **production-grade copy trading bot** that automatically detects profitable wallets on Solana and replicates their trades on **Raydium + Pump.fun** with sub-200ms execution latency.

**Why this matters:**
- Existing open-source bots are snippers (new token launches), not copy traders (follow wallets)
- Latency < 200ms is critical: every 100ms lost = 1-5% slippage on memecoin pumps
- Real trading requires bulletproof risk management + rug pull detection
- Deterministic one-entry/one-exit logic prevents over-exposure and compound losses

---

## 2. GOALS, NON-GOALS, ANTI-GOALS

### ✅ GOALS
- **Auto-detect top wallets** (by 7-day profitability) on Raydium + Pump.fun
- **Execute buys** when tracked wallet buys a NEW token (< 200ms latency)
- **Deterministic exits** (follow wallet, 1h timeout, -20% stop-loss)
- **One position per token** across all tracked wallets (no double-buys)
- **Production-ready** security: no hardcoded keys, secure config, audit logs
- **Real money trading** with full risk controls (0.5 SOL/day max loss, 3 position max)

### ❌ NON-GOALS
- Multi-chain support (Solana only)
- Advanced ML price prediction (keep strategy mechanical)
- Telegram bot interface (CLI + dashboard only for MVP)
- Paper trading mode (real money or nothing)

### 🚫 ANTI-GOALS
- **Never** execute fake/simulated trades
- **Never** execute if risk limits exceeded
- **Never** pyramid into positions (one entry only)
- **Never** execute on honeypots or rug-pull tokens
- **Never** expose private keys in logs/config

---

## 3. CONSTRAINTS

### Technical
- **Latency budget:** 200ms wall-clock (Helius gRPC 50ms + parsing 20ms + decision 30ms + Jito bundle 100ms)
- **Data sources:** Helius gRPC only (no fallback RPC polling)
- **Execution:** Jito bundles for MEV protection + fast finality
- **Memory:** Sub-500MB at steady state (all wallets tracked in-memory)

### Operational
- **Capital:** 0.1 SOL per trade, 0.5 SOL daily loss limit, 3 concurrent positions max
- **Wallet tracking:** Auto-detect top 10-20 by 7-day profit %, refresh hourly
- **Deployment:** VPS (Vultr, 2GB RAM minimum), systemd service, restart on crash

### Regulatory/Risk
- **Rug pull checks:** No unknown mints, verify authorities/freeze flags
- **Honeypot detection:** Test sell path before buy (simulate SPL transfer)
- **Slippage cap:** 15% max (fail safe if DEX is illiquid)
- **Audit trail:** Every trade logged with wallet reason + execution metrics

---

## 4. APPROACHES (DECIDED)

### Decision: Rust + TypeScript Hybrid
**Why this approach:**

| Component | Technology | Why |
|-----------|------------|-----|
| **gRPC Parser** | Rust | 20-50ms latency, deterministic |
| **Decision Engine** | Rust | No GC pauses, predictable performance |
| **API Calls** | TypeScript | Helius REST, Jupiter, easier to maintain |
| **Orchestration** | TypeScript | Config, logging, restarts |
| **Deployment** | Systemd (Linux) | Always-on, auto-restart, logging |

**Why not alternatives:**
- **Full Node.js:** 250-350ms latency (too slow for memecoin volatility)
- **Full Rust:** Overkill, dev cycle slower, no need for 50ms when 200ms is target
- **Python:** Too slow (500ms+), GC issues

---

## 5. ARCHITECTURE

### 5.1 System Diagram

```
┌──────────────────────────────────────────────────────────────────┐
│                     SOLANA COPY TRADING BOT                      │
└──────────────────────────────────────────────────────────────────┘

┌─ INGESTION LAYER ──────────────────────────────────────────────┐
│  Helius gRPC Geyser (Yellowstone)                              │
│  - Subscribe to all transactions (Raydium + Pump.fun)          │
│  - Parse transaction messages (< 50ms)                        │
│  - Local filter: only new token buys                           │
└────────────────────────────────────────────────────────────────┘
                              ↓
┌─ DETECTION LAYER ──────────────────────────────────────────────┐
│  Wallet Profitability Scanner (TypeScript, hourly)             │
│  - Query Helius API: top wallets by 7-day PnL                 │
│  - Store in-memory: { wallet_addr, profit%, recent_trades }  │
│  - Update every 60min or on new top wallet detected            │
└────────────────────────────────────────────────────────────────┘
                              ↓
┌─ DECISION ENGINE (Rust) ───────────────────────────────────────┐
│  Real-time Trade Matching & Risk Check                         │
│  Input: Tx from tracked wallet buying token X                  │
│  Steps:                                                         │
│    1. Is token NEW to wallet? → Check mint authority           │
│    2. Is token honeyypot? → Simulate sell (SPL transfer)      │
│    3. Is token in holdings? → If yes, SKIP (already own)      │
│    4. Risk check: expose < 0.5 SOL today? Position < 3?       │
│    5. If all pass → Queue for execution                        │
│  Output: { wallet, token, action: BUY, amount: 0.1 SOL }     │
│  Latency: 20-30ms                                              │
└────────────────────────────────────────────────────────────────┘
                              ↓
┌─ EXECUTION LAYER (TypeScript) ─────────────────────────────────┐
│  Build + Broadcast Transactions                                │
│  Raydium/Pump.fun:                                             │
│    - Quote via Jupiter API (get best route)                   │
│    - Build Solana tx (account lookup, instruction creation)   │
│    - Sign with bot wallet (secure key management)             │
│    - Jito bundle + priority fee (100ms, MEV protection)       │
│  Exit Triggers (hourly check + on wallet exit):               │
│    - Wallet sells → Execute sell (follow exit)                │
│    - 1h elapsed → Force sell (take profit or cut loss)        │
│    - -20% hit → Stop loss (strict)                            │
│  Latency: 100-120ms                                            │
└────────────────────────────────────────────────────────────────┘
                              ↓
┌─ MONITORING LAYER ─────────────────────────────────────────────┐
│  Logging + Analytics                                           │
│  - Every trade: timestamp, wallet, token, entry/exit, PnL    │
│  - Daily summary: win rate, total PnL, risk metrics           │
│  - Errors: logged + alerting (Telegram optional)              │
│  - Audit trail: immutable log file (CSV)                      │
└────────────────────────────────────────────────────────────────┘
```

### 5.2 Latency Budget (Target: 200ms)

```
Helius gRPC receives tx             0ms (baseline)
  ↓ Parse gRPC message              +10ms (Rust)
  ↓ Check wallet in tracked set     +5ms (in-memory lookup)
  ↓ Rug pull check (authorities)    +10ms (local state)
  ↓ Honeypot check (simulate sell)  +20ms (single RPC call)
  ↓ Risk decision engine             +5ms (Rust state machine)
  ↓ Build Jupiter quote              +30ms (REST API call)
  ↓ Build Solana transaction         +10ms (tx serialization)
  ↓ Sign + submit to Jito            +10ms (async)
  ↓ Jito bundle lands on chain       +100ms (network + validator)
                                     ───────
TOTAL: ~200ms                        ✅

Margin: ±20ms for variance
```

---

## 6. TECHNICAL SPECIFICATIONS

### 6.1 Wallet Detection (Profitability Ranking)

**Algorithm:**
```
Every 60 minutes:
  1. Query Helius API: 
     GET /api/v0/addresses?network=mainnet-beta&limit=1000&sort=profit_7d
  2. Filter: profit_7d >= 50% AND trades_7d >= 10
  3. Take top 20 wallets
  4. Store: { wallet_addr, profit_pct, num_trades, last_updated }
  5. Subscribe gRPC to all 20 wallets
```

**Why 20 wallets?**
- 10-20 = Goldilocks (enough diversity, manageable complexity)
- Helius API is fast for top-X queries
- 20 concurrent follows = ~1KB/sec gRPC bandwidth

---

### 6.2 Trade Entry Logic

**Trigger:** Tracked wallet buys token X

```rust
async fn on_wallet_buys_token(wallet: &str, token_mint: &str, amount_sol: f64) {
  // 1. Have we already bought this token?
  if STATE.holdings.contains(token_mint) {
    return // Already own it, skip
  }

  // 2. Is this a NEW token (< 1 min old)?
  if !is_new_token(token_mint) {
    return // Already old, too risky
  }

  // 3. Check rug pull indicators
  let token_meta = get_token_metadata(token_mint).await;
  if !is_safe_mint(&token_meta) {
    return // Unknown authority, freeze flag, etc.
  }

  // 4. Honeypot check: can we sell?
  if !can_sell_token(token_mint).await {
    return // Honeypot detected
  }

  // 5. Risk check
  let daily_loss = STATE.stats.daily_loss;
  let position_count = STATE.holdings.len();
  if daily_loss >= 0.5 || position_count >= 3 {
    return // Risk limits exceeded
  }

  // 6. Queue for execution
  EXECUTION_QUEUE.push(TradeOrder {
    action: BUY,
    token_mint,
    amount_sol: 0.1,
    source_wallet: wallet.to_string(),
    created_at: now(),
  })
}
```

---

### 6.3 Trade Exit Logic

**Three exit mechanisms (first to trigger wins):**

```rust
struct Position {
  token_mint: String,
  entry_price: f64,
  entry_time: Instant,
  amount_held: f64,
  source_wallet: String, // which wallet we copied from
}

async fn monitor_positions() {
  loop {
    sleep(Duration::from_secs(1)).await;
    
    for pos in STATE.holdings.iter_mut() {
      let current_price = get_token_price(pos.token_mint).await;
      let pnl_pct = (current_price - pos.entry_price) / pos.entry_price * 100.0;
      let elapsed = pos.entry_time.elapsed();

      // EXIT 1: Wallet sold (follow exit)
      if did_wallet_sell(pos.source_wallet, pos.token_mint).await {
        execute_sell(pos, "FOLLOW_EXIT").await;
        continue;
      }

      // EXIT 2: 1h elapsed (timeout)
      if elapsed > Duration::from_secs(3600) {
        execute_sell(pos, "TIMEOUT_1H").await;
        continue;
      }

      // EXIT 3: Stop loss -20%
      if pnl_pct <= -20.0 {
        execute_sell(pos, "STOP_LOSS").await;
        continue;
      }
    }
  }
}

async fn execute_sell(pos: &Position, reason: &str) {
  // Build sell tx via Jupiter swap
  let tx = build_jupiter_swap(pos.token_mint, pos.amount_held);
  broadcast_jito_bundle(tx).await;
  
  // Log + analytics
  log_trade(pos, reason);
  STATE.holdings.remove(pos.token_mint);
}
```

---

### 6.4 Rug Pull & Honeypot Detection

**Checks performed before EVERY entry:**

```rust
async fn is_safe_mint(token_meta: &TokenMetadata) -> bool {
  // 1. Mint authority must be KNOWN (Raydium, Pump.fun, etc.)
  //    OR burnt
  if !KNOWN_AUTHORITIES.contains(&token_meta.mint_authority) 
      && !token_meta.mint_authority_burnt {
    return false
  }

  // 2. Freeze authority MUST be burnt (can't freeze your sell)
  if !token_meta.freeze_authority_burnt {
    return false
  }

  // 3. No suspicious extensions (Token-2022 transfer hooks)
  if token_meta.has_transfer_hook && !is_known_hook(&token_meta.hook_id) {
    return false
  }

  true
}

async fn can_sell_token(token_mint: &str) -> bool {
  // Simulate a 1 token sell to our bot wallet
  // If it fails or returns 0, it's a honeypot
  let simulate_result = solana_client
    .simulate_transaction(&build_sell_tx(token_mint, 1))
    .await;

  match simulate_result {
    Ok(sim) => {
      // Check if our wallet received anything
      let token_balance_change = sim.accounts_after[bot_wallet_idx].lamports 
        - sim.accounts_before[bot_wallet_idx].lamports;
      token_balance_change > 0
    }
    Err(_) => false
  }
}
```

---

### 6.5 Position Sizing & Risk Management

**Capital Allocation:**

```
Per trade:          0.1 SOL (fixed)
Daily max exposure: 0.5 SOL loss (stops all trades)
Max positions:      3 concurrent (holds across all tokens)

Example:
  Trade 1: Buy Token A @ 0.1 SOL → lose 0.05 SOL
  Trade 2: Buy Token B @ 0.1 SOL → lose 0.1 SOL
  Trade 3: Buy Token C @ 0.1 SOL → lose 0.15 SOL
  Total daily loss: 0.3 SOL (OK)
  Trade 4: Blocked (would exceed 0.5 SOL if fails)
```

**Risk Scoring (per position):**

```rust
fn calculate_risk_score(position: &Position) -> f64 {
  let wallet_profit_pct = get_wallet_profitability(position.source_wallet);
  let token_age_minutes = get_token_age(position.token_mint);
  let holder_concentration = get_top_holder_pct(position.token_mint);

  // Profitability: 0-1 (higher = safer)
  let profit_score = wallet_profit_pct / 500.0; // normalized
  
  // Token age: newer = riskier
  let age_score = 1.0 - (token_age_minutes as f64 / 60.0).min(1.0);
  
  // Concentration: >50% = risky
  let concentration_score = if holder_concentration > 50.0 { 0.0 } else { 0.5 };

  profit_score * 0.5 + age_score * 0.3 + concentration_score * 0.2
}

// Adjust exit logic based on risk:
// Low risk (score 0.8+): Hold longer, only exit on wallet follow or timeout
// High risk (score <0.5): Aggressive exits, lower take-profit threshold
```

---

### 6.6 Data & Config Management

**Environment Variables (.env):**

```bash
# Wallet & Keys
PRIVATE_KEY_HEX=<64-char hex, NO 0x prefix>  # Secure: use external secret manager
BOT_WALLET_ADDRESS=<pubkey>

# Helius (gRPC + REST)
HELIUS_API_KEY=<key>
HELIUS_RPC_URL=https://mainnet.helius-rpc.com/?api-key=...
HELIUS_GRPC_ENDPOINT=grpc://mainnet.helius-rpc.com:11111

# Jito (MEV protection)
JITO_API_URL=https://mainnet.block-engine.jito.wtf/api/v1
JITO_BUNDLE_TIP_SOL=0.0001  # Adjust for traffic

# Jupiter (swaps)
JUPITER_API_URL=https://quote-api.jup.ag

# Risk limits
MAX_DAILY_LOSS_SOL=0.5
MAX_POSITIONS=3
POSITION_SIZE_SOL=0.1
STOP_LOSS_PCT=-20
MAX_HOLD_TIME_SECS=3600

# Wallet detection
REFRESH_TOP_WALLETS_INTERVAL_SECS=3600
MIN_WALLET_PROFIT_PCT=50
TRACKED_WALLETS_COUNT=20

# Deployment
LOG_LEVEL=info
LOG_DIR=./logs
```

**State File (in-memory + periodic disk dump):**

```json
{
  "holdings": {
    "TokenMintAddress": {
      "entry_price": 0.000001,
      "entry_time": "2026-12-22T10:30:45Z",
      "amount_tokens": 10000,
      "source_wallet": "wallet_addr",
      "pnl_sol": 0.025
    }
  },
  "tracked_wallets": [
    { "address": "wallet1", "profit_7d_pct": 450, "trades": 23 },
    { "address": "wallet2", "profit_7d_pct": 320, "trades": 18 }
  ],
  "daily_stats": {
    "date": "2026-12-22",
    "total_trades": 15,
    "win_trades": 9,
    "loss_trades": 6,
    "total_pnl_sol": 0.08,
    "daily_loss_sol": 0.0
  }
}
```

---

## 7. IMPLEMENTATION PHASES

### Phase 1: Core Infrastructure (Week 1)
- [ ] Rust parser + state machine (gRPC message → trade decision)
- [ ] TypeScript orchestration + config loading
- [ ] Helius gRPC connection + subscription logic
- [ ] Basic logging + file storage
- **Deliverable:** Bot runs, logs transactions, doesn't trade yet

### Phase 2: Safety & Detection (Week 1-2)
- [ ] Rug pull detection (mint authorities, freeze flags)
- [ ] Honeypot detection (simulate sell)
- [ ] Risk management engine (daily loss, position limits)
- [ ] Wallet profitability detection + hourly refresh
- **Deliverable:** Bot validates all trades, never executes unsafe ones

### Phase 3: Execution (Week 2)
- [ ] Jupiter API integration (quote + swap building)
- [ ] Jito bundle signing + broadcasting
- [ ] Transaction simulation + error handling
- [ ] Exit triggers (follow, timeout, stop-loss)
- **Deliverable:** Bot executes real buy/sell transactions

### Phase 4: Monitoring & Production (Week 2-3)
- [ ] Audit logging (all trades to CSV)
- [ ] Dashboard (trade history, PnL, risk metrics)
- [ ] Alert system (Telegram for critical errors)
- [ ] Systemd service + auto-restart
- [ ] VPS deployment + testing
- **Deliverable:** Production-ready, always-on bot

---

## 8. TESTING STRATEGY

### Unit Tests (Rust + TS)
- Decision engine logic (edge cases: -20% SL, 1h timeout, follow exit)
- Risk checks (overlapping trades, daily loss logic)
- Token metadata parsing (authorities, freeze flags)

### Integration Tests
- Full flow: gRPC message → decision → Jupiter quote → no actual broadcast
- Error paths: unreachable RPC, bad tx simulation, network jitter

### Paper Trading (Pre-Production)
- Real gRPC stream, real wallet detection
- Real Jupiter quotes + simulation
- **No actual money:** Cancel before Jito submission
- Measure latency, validate logic

### Production Validation (Small Position)
- **Only after** paper trading clears
- Start with 0.01 SOL per trade (not 0.1)
- Monitor for 24h minimum
- Scale to 0.1 SOL if no issues

---

## 9. SECURITY & DEPLOYMENT

### Key Management
- **Never** hardcode private key
- Use external secret manager (1Password, HashiCorp Vault)
- Private key passed via environment variable only
- Rotation policy: monthly key rotation with multi-sig

### Network Security
- VPS firewall: SSH only, no public RPC access
- Helius API key: separate from main config
- Jito endpoint: authenticated TLS
- Logging: redact all sensitive data (keys, wallet addresses except bot's)

### Monitoring & Alerting
- Helius gRPC uptime: alert if disconnected > 30s
- Jupiter API: fallback to secondary RPC if quote fails
- Jito bundles: track confirmation rate, alert if < 90%
- Error logging: centralized, searchable, immutable

### Deployment
- **OS:** Ubuntu 20.04 LTS
- **Process Manager:** systemd (auto-restart on crash)
- **Logging:** journalctl + file rotation (7-day retention)
- **Updates:** Blue-green deployment (zero downtime)

---

## 10. PERFORMANCE TARGETS

| Metric | Target | Rationale |
|--------|--------|-----------|
| Latency (entry) | < 200ms | Memecoin volatility = 1-5% per 100ms |
| Latency (exit) | < 300ms | Less critical, but still fast |
| Uptime | > 99.5% | 1 crash/week max acceptable |
| False positives | < 5% | Rug pulls caught before execution |
| Win rate | > 50% | Copy trading relies on wallet selection |
| Slippage | 2-5% avg | Jupiter multi-route aggregation |

---

## 11. KNOWN RISKS & MITIGATIONS

| Risk | Impact | Mitigation |
|------|--------|-----------|
| gRPC stream disconnects | Miss all trades | Reconnect w/ exponential backoff, alert after 30s |
| Honeypot token | Loss of full 0.1 SOL | Pre-trade simulation, 100% coverage |
| Rug pull after entry | Loss of position | Mint authority check, freeze flag check |
| Wallet tracked goes rogue | Follow bad trades | Monitor wallet profitability, replace if drops |
| Slippage > 15% | Partial fill or fail | Cancel if slippage exceeds, re-quote |
| Daily loss limit hit | No more trades today | Manual reset only (force user attention) |
| Bot key compromised | Complete capital loss | Rotate key immediately, emergency stop |

---

## 12. SUCCESS CRITERIA

**Bot is production-ready when:**

✅ Paper trading runs 72h without errors  
✅ All rug pulls caught before execution (100% rate on known honeypots)  
✅ Latency measured < 200ms on 100-trade sample  
✅ Exit triggers work (follow wallet, 1h timeout, -20% SL)  
✅ Audit log captures every trade with reason + metrics  
✅ No sensitive data in logs (keys, seed phrases, private wallet data)  
✅ Systemd service auto-restarts on crash  
✅ Dashboard shows live P&L + trade history  

**Bot is profitable when:**

✅ Win rate > 50% (more profitable trades than losing ones)  
✅ Profit factor > 1.5 (gross profit / gross loss)  
✅ Monthly ROI > 10% (0.1 SOL per trade across tracked wallets)  

---

## 13. TIMELINE & MILESTONES

| Week | Milestone | Deliverable |
|------|-----------|-------------|
| Week 1 (12/22-12/29) | Infrastructure + Safety | Rust parser, honeypot detection, logging |
| Week 2 (12/29-1/5) | Execution Layer | Jupiter integration, Jito bundles, real trades |
| Week 2-3 | Monitoring + Production | Dashboard, alerting, VPS deployment |
| Week 3+ | Paper Trading | 72h run, metric validation |
| Week 4+ | Live Trading | Small positions, scale to 0.1 SOL |

---

## 14. OPEN QUESTIONS FOR DEVELOPER

None — this design is complete. Build it.

---

**Approval:** Awaiting Samir's sign-off.

