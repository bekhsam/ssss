# 🚀 DEPLOYMENT VULTR FRANKFURT + HELIUS PRO

## **Objectif: < 200ms Wall-Clock Latency**

Latency Budget:
- Helius gRPC: 50ms
- Parse transaction: 20ms
- Decision engine: 30ms
- Jito bundle: 100ms
- **Total: 200ms MAX**

---

## **1. INFRASTRUCTURE VULTR FRANKFURT**

### **Why Frankfurt?**
- ✅ Lowest latency to Solana validators (Germany)
- ✅ Direct connection to Helius EU servers
- ✅ Fast fiber to US (for Jito)

### **Server Specs (Recommended)**

| Component | Spec |
|-----------|------|
| Vhost | 4 CPU |
| RAM | 8 GB |
| Storage | 100 GB SSD |
| Network | 10 Gbps (€6.99/mo) |
| OS | Ubuntu 24.04 LTS |

**Total Cost: ~€18-25/month**

---

## **2. HELIUS SUBSCRIPTION (€49/month)**

### **Why Helius Pro?**
- ✅ Yellowstone gRPC (50ms latency target)
- ✅ Unlimited requests (vs free tier limits)
- ✅ Priority connection pool
- ✅ Direct RPC endpoint

### **Helius Pro Credentials**
```
HELIUS_API_KEY=<your-pro-key>
HELIUS_RPC_URL=https://mainnet.helius-rpc.com/?api-key=<key>
HELIUS_GRPC_ENDPOINT=grpc://mainnet.helius-rpc.com:11111
```

---

## **3. VULTR SETUP (20 MINUTES)**

### **Step 1: Create Vultr Instance**

```bash
# 1. Go to https://www.vultr.com
# 2. Cloud Compute → Deploy
# 3. Choose: Frankfurt (Germany)
# 4. OS: Ubuntu 24.04 LTS x64
# 5. Plan: 4 CPU / 8 GB RAM / 100 GB SSD
# 6. Add SSH Key (create if needed)
# 7. Deploy
```

**Wait 2 minutes for instance ready**

### **Step 2: SSH to Server**

```bash
ssh root@<vultr-ip>
```

### **Step 3: Initial Setup**

```bash
# Update system
apt-get update && apt-get upgrade -y

# Install Node.js 20 LTS
curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
apt-get install -y nodejs npm

# Install essential tools
apt-get install -y git curl wget htop tmux

# Create app directory
mkdir -p /opt/bot
cd /opt/bot

# Clone repository
git clone https://github.com/bekhsam/ssss.git
cd ssss

# Install dependencies
npm install
npm run build
```

---

## **4. ENVIRONMENT CONFIGURATION**

### **Create .env on Vultr**

```bash
nano /opt/bot/ssss/.env
```

**Content:**
```
# Wallet
PRIVATE_KEY_HEX=<your-private-key-64-chars-hex>
BOT_WALLET_ADDRESS=<your-wallet-address>

# Helius PRO
HELIUS_API_KEY=<helius-pro-key-49euros>
HELIUS_RPC_URL=https://mainnet.helius-rpc.com/?api-key=<key>
HELIUS_GRPC_ENDPOINT=grpc://mainnet.helius-rpc.com:11111

# Jito
JITO_API_URL=https://mainnet.block-engine.jito.wtf/api/v1
JITO_BUNDLE_TIP_SOL=0.0001

# Jupiter
JUPITER_API_URL=https://quote-api.jup.ag

# Risk
MAX_DAILY_LOSS_SOL=0.5
MAX_POSITIONS=3
POSITION_SIZE_SOL=0.1
STOP_LOSS_PCT=-20

# Wallets (5 max)
TRACKED_WALLETS_COUNT=5

# Telegram
TELEGRAM_BOT_TOKEN=<your-telegram-bot-token>
TELEGRAM_CHAT_ID=<your-chat-id>

# Data
DATA_DIR=/var/lib/bot/data

# Mode
PAPER_TRADING=false
LOG_LEVEL=info
```

### **Secure Permissions**

```bash
chmod 600 /opt/bot/ssss/.env
```

---

## **5. SYSTEMD SERVICE (AUTO-START)**

### **Create Service File**

```bash
sudo nano /etc/systemd/system/solana-bot.service
```

**Content:**
```ini
[Unit]
Description=Solana Copy Trading Bot (0.1 SOL)
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory=/opt/bot/ssss
ExecStart=/usr/bin/npm start
Restart=always
RestartSec=10
StandardOutput=journal
StandardError=journal
Environment="NODE_ENV=production"
Environment="PATH=/usr/local/bin:/usr/bin"

[Install]
WantedBy=multi-user.target
```

### **Enable & Start**

```bash
sudo systemctl daemon-reload
sudo systemctl enable solana-bot
sudo systemctl start solana-bot
sudo systemctl status solana-bot
```

### **View Logs**

```bash
sudo journalctl -u solana-bot -f
```

---

## **6. LATENCY MONITORING**

### **Install Network Tools**

```bash
apt-get install -y mtr tcpdump iperf3
```

### **Test Latency**

```bash
# Test to Helius
mtr -c 100 mainnet.helius-rpc.com

# Test to Jito
mtr -c 100 mainnet.block-engine.jito.wtf

# Test to Jupiter
mtr -c 100 quote-api.jup.ag
```

**Expected Latencies from Frankfurt:**
- Helius: 20-50ms
- Jito: 60-100ms
- Jupiter: 40-80ms

---

## **7. PERFORMANCE OPTIMIZATION**

### **Kernel Tuning for Low Latency**

```bash
# Edit sysctl
sudo nano /etc/sysctl.conf
```

**Add:**
```
# TCP optimization
net.core.rmem_max = 134217728
net.core.wmem_max = 134217728
net.ipv4.tcp_rmem = 4096 87380 67108864
net.ipv4.tcp_wmem = 4096 65536 67108864
net.core.netdev_max_backlog = 5000

# Connection limits
net.core.somaxconn = 1024
net.ipv4.tcp_max_syn_backlog = 2048
```

**Apply:**
```bash
sudo sysctl -p
```

### **Network Optimization**

```bash
# Increase file descriptors
ulimit -n 65535

# Add to /etc/security/limits.conf
echo "* soft nofile 65535" | sudo tee -a /etc/security/limits.conf
echo "* hard nofile 65535" | sudo tee -a /etc/security/limits.conf
```

---

## **8. MONITORING & ALERTS**

### **Bot Metrics to Monitor**

```bash
# CPU Usage
top -b -n 1 | head -20

# Memory
free -h

# Network
nethogs -c 10

# Bot Latency (from logs)
tail -f /var/log/bot/latency.log
```

### **Set Up Telegram Alerts**

Bot will send:
- 🟢 BUY notifications (every trade)
- 🔴 SELL notifications (exit)
- 💚 PROFIT trades
- 💔 LOSS trades
- ⚠️ ERROR alerts (kill-switch triggered)

---

## **9. COST BREAKDOWN (MONTHLY)**

| Item | Cost |
|------|------|
| Vultr VPS (4CPU/8GB) | €18 |
| Vultr 10Gbps Network | €7 |
| Helius Pro Subscription | €49 |
| **Total** | **€74/month** |

**ROI:** Profitable after 1-2 trades per day

---

## **10. LAUNCH CHECKLIST**

- [ ] Vultr instance running (Frankfurt)
- [ ] SSH access verified
- [ ] Node.js 20 installed
- [ ] Repository cloned & built
- [ ] .env configured with Helius Pro key
- [ ] Private key secured (chmod 600)
- [ ] Telegram bot token added
- [ ] Systemd service created
- [ ] Service auto-start enabled
- [ ] Latency tests passed (< 200ms)
- [ ] Paper trading 72h completed
- [ ] Live 0.1 SOL test approved
- [ ] Monitoring setup (Telegram alerts)

---

## **11. LAUNCH COMMAND**

```bash
# SSH into Vultr
ssh root@<vultr-ip>

# Check status
sudo systemctl status solana-bot

# View real-time logs
sudo journalctl -u solana-bot -f
```

---

**You are PRO-READY! 🚀**

Latency: < 200ms ✅
Infrastructure: Enterprise ✅
Notifications: Real-time ✅
Cost: €74/month ✅
