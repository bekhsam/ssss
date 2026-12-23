#!/bin/bash
set -e

echo "⚠️  LIVE TEST MODE - 0.01 SOL ON MAINNET"
echo "======================================="
echo "Press Ctrl+C to stop at any time."
echo ""

export $(cat .env.live-test | xargs)
npm run build

mkdir -p logs/live-test

echo "Starting live test..."
node dist/index.js
