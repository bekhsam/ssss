#!/bin/bash
set -e

echo "🚀 SOLANA BOT DEPLOYMENT - VULTR FRANKFURT"
echo "==========================================="
echo ""

# Check if running as root
if [ "$EUID" -ne 0 ]; then
  echo "❌ Please run as root (sudo bash deploy-vultr.sh)"
  exit 1
fi

# Step 1: Update system
echo "📦 Updating system packages..."
apt-get update
apt-get upgrade -y

# Step 2: Install Node.js 20
echo "🟢 Installing Node.js 20 LTS..."
curl -fsSL https://deb.nodesource.com/setup_20.x | bash -
apt-get install -y nodejs npm

# Step 3: Install tools
echo "🔧 Installing tools..."
apt-get install -y git curl wget htop tmux mtr tcpdump

# Step 4: Create app directory
echo "📁 Creating app directory..."
mkdir -p /opt/bot
mkdir -p /var/lib/bot/data
cd /opt/bot

# Step 5: Clone repo
echo "📥 Cloning repository..."
if [ ! -d "ssss" ]; then
  git clone https://github.com/bekhsam/ssss.git
fi
cd ssss

# Step 6: Install dependencies
echo "📚 Installing dependencies..."
npm install
npm run build

# Step 7: Create .env
echo ""
echo "⚙️ CONFIGURATION REQUIRED"
echo "========================="
echo ""
echo "Create .env file with your credentials:"
echo ""
echo "nano /opt/bot/ssss/.env"
echo ""
echo "Required vars:"
echo "  - PRIVATE_KEY_HEX"
echo "  - BOT_WALLET_ADDRESS"
echo "  - HELIUS_API_KEY (Pro €49/month)"
echo "  - TELEGRAM_BOT_TOKEN"
echo "  - TELEGRAM_CHAT_ID"
echo ""

# Step 8: Create systemd service
echo "🔧 Creating systemd service..."
cat > /etc/systemd/system/solana-bot.service << 'EOF'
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

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload

# Step 9: Kernel tuning
echo "⚡ Optimizing kernel for low latency..."
cat >> /etc/sysctl.conf << 'EOF'

# TCP optimization
net.core.rmem_max = 134217728
net.core.wmem_max = 134217728
net.ipv4.tcp_rmem = 4096 87380 67108864
net.ipv4.tcp_wmem = 4096 65536 67108864
net.core.netdev_max_backlog = 5000

# Connection limits
net.core.somaxconn = 1024
net.ipv4.tcp_max_syn_backlog = 2048
EOF

sysctl -p > /dev/null

# Step 10: Increase file descriptors
echo "📂 Increasing file descriptors..."
echo "* soft nofile 65535" >> /etc/security/limits.conf
echo "* hard nofile 65535" >> /etc/security/limits.conf

echo ""
echo "✅ DEPLOYMENT READY!"
echo ""
echo "Next steps:"
echo "1. nano /opt/bot/ssss/.env  (add your credentials)"
echo "2. systemctl enable solana-bot"
echo "3. systemctl start solana-bot"
echo "4. journalctl -u solana-bot -f  (view logs)"
echo ""
echo "Expected latency: < 200ms ⚡"
echo ""
