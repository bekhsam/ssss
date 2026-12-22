import express from "express";

export function setupDashboard(app: express.Application): void {
  app.get("/api/health", (req, res) => {
    res.json({ status: "running", timestamp: new Date() });
  });

  app.get("/api/positions", (req, res) => {
    res.json([]);
  });

  app.get("/api/stats", (req, res) => {
    res.json({
      daily_loss: 0,
      open_positions: 0,
      win_rate: 0,
    });
  });
}
