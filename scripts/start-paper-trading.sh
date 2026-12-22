#!/bin/bash
set -e

echo "🚀 Starting Paper Trading 72h Test..."
echo "📊 This will simulate trades without sending real transactions"
echo "⏱️ Duration: 72 hours"
echo ""

# Load paper trading config
export $(cat .env.paper | xargs)

# Build if needed
if [ ! -d "dist" ]; then
  echo "🔨 Building TypeScript..."
  npm run build
fi

# Create logs directory
mkdir -p logs/paper-trading

# Run paper trading
echo "▶️ Starting bot in paper trading mode..."
node dist/index.js

echo "✅ Paper trading session complete!"
