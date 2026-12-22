#!/bin/bash
set -e

DEPLOY_DIR="/opt/solana-copy-bot"

echo "Deploying to $DEPLOY_DIR..."

sudo mkdir -p $DEPLOY_DIR
sudo chown -R $USER:$USER $DEPLOY_DIR

cp -r . $DEPLOY_DIR/

cd $DEPLOY_DIR

npm run build

sudo cp systemd/solana-copy-bot.service /etc/systemd/system/

sudo systemctl daemon-reload
sudo systemctl enable solana-copy-bot.service
sudo systemctl restart solana-copy-bot.service

echo "✅ Deployment complete"
echo "Check status: sudo systemctl status solana-copy-bot"
echo "View logs: sudo journalctl -u solana-copy-bot -f"
